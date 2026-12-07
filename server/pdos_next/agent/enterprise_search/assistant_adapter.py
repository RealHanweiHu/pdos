"""Enterprise READ tools over the existing immutable call ledger and source authority."""

from copy import deepcopy
from functools import partial
from uuid import UUID

from sqlalchemy import select

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.core.service import Context, digest
from pdos_next.errors import DomainError

from . import assistant_fanout as fanout
from . import assistant_ledger as ledger
from .assistant_schemas import (
    AssistantSearchInput,
    CitationsInput,
    ExtractInput,
    MaterialsInput,
    PassageInput,
)
from .assistant_sources import current, human_snapshot
from .locations import span


def structured_quote(source):
    """Prefer a readable literal field; never paraphrase it into a quotation."""
    preferred = {"text", "definition", "title", "reason", "purpose", "request_content", "method"}

    def strings(value):
        if isinstance(value, dict):
            for key, field in value.items():
                if key in preferred and isinstance(field, str) and field.strip():
                    yield field[:1000]
            for field in value.values():
                yield from strings(field)
        elif isinstance(value, list):
            for field in value:
                yield from strings(field)

    return next(
        (value for value in strings(source["structured"]) if value in source["body"]),
        source["body"][:1000],
    )


class AssistantReadAdapter:
    def __init__(self, store, commands, *, graph=None, query_embedding=None, reranker=None):
        self.store, self.commands, self.graph = store, commands, graph
        self.comparison_graph = None
        self.query_embedding = query_embedding
        self.reranker = reranker

    def handlers(self):
        return {
            "assistant.search": self.search,
            "assistant.extract": self.extract,
            "assistant.citations.read": self.citations,
            "assistant.materials.read": self.materials,
            "assistant.compare": self.compare,
            "assistant.passage.read": self.passage,
        }

    def resumes(self):
        return {
            "assistant.search": self.search, "assistant.extract": self.extract,
            "assistant.citations.read": self.citations,
            "assistant.materials.read": self.materials,
            "assistant.compare": self.compare,
        }

    def restores(self):
        return {
            "assistant.search": self.restore_search, "assistant.extract": self.restore_extract,
            "assistant.citations.read": self.restore_citations,
            "assistant.materials.read": self.restore_search,
            "assistant.compare": self.restore_compare,
        }

    def materials(self, scope, arguments, *, intent_key=None):
        from .assistant_materials import read

        call_id = self._started(scope, "assistant.materials.read", arguments, intent_key)
        if not arguments.get("artifact_ids") and getattr(scope, "artifact_ids", ()):
            arguments = {
                **arguments,
                "artifact_ids": [str(a) for a in sorted(scope.artifact_ids, key=str)[:8]],
            }
        data = tool_arguments(MaterialsInput, arguments)
        with human_snapshot(self.store.engine, scope) as session:
            return read(session, scope, data, call_id)

    def compare(self, scope, arguments, *, intent_key=None):
        from .comparison_adapter import compare

        return compare(self, scope, arguments, intent_key)

    def restore_compare(self, scope, arguments, previous):
        from .comparison_adapter import restore

        return restore(self, scope, arguments, previous)

    def citations(self, scope, arguments, *, intent_key=None):
        from pdos_next.agent.session.models import AgentRun

        from .assistant_inheritance import page

        self._started(scope, "assistant.citations.read", arguments, intent_key)
        data = tool_arguments(CitationsInput, arguments)
        with human_snapshot(self.store.engine, scope) as session:
            run = session.get(AgentRun, scope.run_id)
            exclusions = run.versions.get("work_state", {}).get("exclusions", [])
            return page(session, run, data, excluded={item["id"] for item in exclusions})

    def restore_citations(self, scope, _arguments, previous):
        selected = self._selected(scope, [UUID(row["citation_id"]) for row in previous["items"]])
        _actual, missing = self._current(scope, selected, allow_updated=set(selected))
        if missing:
            raise DomainError("SOURCE_UNAVAILABLE", "原续接引用已不可读。")
        return deepcopy(previous)

    def _started(self, scope, name, arguments, intent_key):
        from pdos_next.agent.domain_bindings.primitive_facades import (
            facade_tools_for,
            resolve_call_target,
        )

        if scope.isolation != "main":
            ledger.deny("main_only")
        allowed = {name} | facade_tools_for({name})
        with self.store.transaction(scope) as (session, _run):
            call = session.scalar(
                select(AgentToolCall).where(
                    AgentToolCall.run_id == scope.run_id,
                    AgentToolCall.call_key == intent_key,
                    AgentToolCall.tool.in_(allowed),
                    AgentToolCall.state == "started",
                )
            )
            if call is None:
                ledger.deny("active_call_required")
            if call.tool == name:
                if call.input_digest != digest([name, arguments]):
                    ledger.deny("active_call_required")
            else:
                try:
                    target_name, target_args = resolve_call_target(session, call)
                except DomainError:
                    ledger.deny("active_call_required")
                if (
                    target_name != name
                    or digest([name, target_args]) != digest([name, arguments])
                ):
                    ledger.deny("active_call_required")
            return call.id

    def _selected(self, scope, identities=None):
        with self.store.transaction(scope) as (session, _run):
            return (
                ledger.issued(session, scope)
                if identities is None
                else ledger.select_issued(
                    session,
                    scope,
                    identities,
                )
            )

    def _current(self, scope, citations, *, body=False, allow_updated=frozenset()):
        with human_snapshot(self.store.engine, scope) as session:
            return current(session, citations, with_body=body, allow_updated=allow_updated)

    def _carried(self, scope):
        with self.store.transaction(scope) as (session, _run):
            return ledger.carried(session, scope)

    def search(self, scope, arguments, *, intent_key=None):
        from .assistant_scope import retrieve

        call_id = self._started(scope, "assistant.search", arguments, intent_key)
        data = tool_arguments(AssistantSearchInput, arguments)
        updates = {}
        if scope.product_id is not None:
            if data.product_id not in (None, scope.product_id):
                ledger.deny("scope_expansion")
            updates["product_id"] = scope.product_id
        if scope.project_id and data.project_id not in (None, scope.project_id):
            ledger.deny("scope_expansion")
        if scope.project_id:
            updates["project_id"] = scope.project_id
        if scope.proposal_id:
            if data.proposal_id not in (None, scope.proposal_id):
                ledger.deny("scope_expansion")
            updates["proposal_id"] = scope.proposal_id
        data = data.model_copy(update=updates)
        # P86 第 5 项 / design §6.7: the requester's own confirmed aliases expand
        # only this requester's keyword query; the model's arguments stay as sent.
        with self.store.transaction(scope) as (session, run):
            from pdos_next.agent.domain_bindings.primitive_facades import resolve_call_target
            from pdos_next.agent.memory.assemble import frozen_aliases
            from pdos_next.agent.memory.notes import alias_expansions

            extra, aliases = alias_expansions(session, run, data.query,
                                              frozen_aliases(session, run))
            prior_calls = session.scalars(
                select(AgentToolCall).where(
                    AgentToolCall.run_id == scope.run_id,
                    AgentToolCall.tool.in_(("assistant.search", "workspace.search")),
                    AgentToolCall.state.in_(("started", "completed")),
                )
            ).all()
            search_round = 0
            for prior in prior_calls:
                if prior.tool == "assistant.search":
                    search_round += 1
                else:
                    try:
                        target_name, _ = resolve_call_target(session, prior)
                    except DomainError:
                        continue
                    if target_name == "assistant.search":
                        search_round += 1
        if extra:
            data = data.model_copy(update={"query": f"{data.query} {extra}"[:2000]})
        query = (
            self.query_embedding.prepare(scope, call_id, arguments)
            if self.query_embedding else None
        )
        from . import evidence_gate

        with human_snapshot(self.store.engine, scope) as session:
            result = retrieve(
                session,
                Context(
                    scope.tenant_id,
                    scope.requester_id,
                    scope.requester_id,
                    category_id=scope.category_id,
                ),
                scope, data, searcher=query.search if query is not None else None,
            )
            if self.reranker is not None:
                result = self.reranker.apply(
                    session,
                    self.store,
                    scope,
                    data.query,
                    result,
                    source_guard=self.guard,
                )
            items = [{**item, "citation_id": ledger.citation_id(scope.run_id, call_id, item)}
                     for item in result["items"]]
        result["items"], result["returned"] = items, len(items)
        result["evidence_gate"] = evidence_gate.evaluate(result, search_round=max(1, search_round))
        if aliases:
            result["personal_alias_expansion"] = {
                "applied": aliases,
                "note": "按你本人确认的叫法补充了检索词，只影响你本人的检索。",
            }
        return result

    def restore_search(self, scope, _arguments, previous):
        actual = self._selected(scope, [UUID(row["citation_id"]) for row in previous["items"]])
        if any(actual[row["citation_id"]] != row for row in previous["items"]):
            ledger.deny("search_result_changed")
        rows, missing = self._current(scope, actual)
        if missing:
            code = (
                "SOURCE_STALE"
                if set(missing.values()) <= {"source_changed", "source_dependency_changed"}
                else "SOURCE_UNAVAILABLE"
            )
            raise DomainError(code, "原检索引用已变化或不可用，请重新查询。")
        return deepcopy(previous)

    @staticmethod
    def region(item, source):
        if source["nature"] == "structured":
            # Extraction may select any registered field in this fixed record.
            # Keep every such field reachable through bounded, reauthorized pages.
            return 0, len(source["body"])
        start = max(0, item["locator"]["char_start"] - 1000)
        end = min(len(source["body"]), item["locator"]["char_end"] + 1000)
        if not 0 <= start < end <= len(source["body"]):
            raise DomainError("SOURCE_UNAVAILABLE", "引用的固定定位不完整。")
        return start, end

    def passage(self, scope, arguments, *, historical=False):
        data = tool_arguments(PassageInput, arguments)
        if scope.isolation != "assistant_extract" or data.citation_id not in scope.citation_ids:
            ledger.deny("isolated_citation_required")
        selected = self._selected(scope, [data.citation_id])
        inherited = {
            cid for cid, item in selected.items()
            if "origin_run_id" in item or historical and item["source_type"] == "knowledge"
        }
        actual, missing = self._current(scope, selected, body=True, allow_updated=inherited)
        if missing:
            raise DomainError("SOURCE_UNAVAILABLE", "固定引用当前不可读取。")
        cid = str(data.citation_id)
        source = actual[cid]
        start, end = self.region(selected[cid], source)
        offset = start + data.cursor
        if offset >= end:
            # D861: say the range and how the cursor counts (12-06 BIZ-13 sent one past it).
            raise DomainError(
                "INVALID_PAYLOAD",
                f"段落游标超出服务器绑定范围：本段共 {end - start} 字，cursor 从 0 起按本段计；"
                "上一页 next_cursor 为空即已读完，不要再翻页。",
                422,
                detail={"reason_key": "passage_cursor_out_of_range",
                        "range_chars": end - start},
            )
        stop = min(offset + data.page_chars, end)
        return {
            "citation_id": cid,
            "source_revision": source["source_revision"],
            "content_hash": source["content_hash"],
            "read_basis_status": source["read_basis_status"],
            "text": source["body"][offset:stop],
            "locator": span(source, offset, stop),
            "range_chars": end - start,
            "next_cursor": stop - start if stop < end else None,
        }

    def extract(self, scope, arguments, *, intent_key=None):
        from pdos_next.agent.subtasks.profiles import source_read_time

        call_id = self._started(scope, "assistant.extract", arguments, intent_key)
        data = tool_arguments(ExtractInput, arguments)
        selected = self._selected(scope, data.citation_ids)
        inherited = {cid for cid, item in selected.items() if "origin_run_id" in item}
        actual, missing = self._current(scope, selected, body=True, allow_updated=inherited)
        # All rows came from one database snapshot. Recheck content and access on
        # every child Activity while reporting when that fixed view was first read.
        structured_time = next((row["as_of"] for row in actual.values()
                                if row["nature"] == "structured"), None)
        as_of = (
            source_read_time(structured_time.isoformat()) if structured_time is not None else None
        )
        rows, coverage, rejected = [], [], []
        failures = [{"citation_id": cid, "code": code} for cid, code in missing.items()]
        isolated = [cid for cid in selected
                    if cid in actual and actual[cid]["nature"] != "structured"]
        if isolated and self.graph is None:
            raise DomainError("SOURCE_UNAVAILABLE", "隔离提取执行端口尚未配置。")
        # D257: the isolated children run side by side, at most `concurrency` at once,
        # and are merged below in citation order, as the serial loop did.
        from pdos_next.agent.subtasks.profiles import before_merge, visit_all

        readers = [
            partial(
                visit_all,
                partial(
                    self.graph, scope.child("assistant_extract", citation_ids={UUID(cid)}),
                    selected[cid], actual[cid], data.question, call_id,
                ),
            )
            for cid in isolated
        ]
        results = fanout.run(readers, getattr(self.graph, "concurrency", 1))
        outcomes = dict(zip(isolated, results, strict=True))
        before_merge()
        for cid in selected:
            source = actual.get(cid)
            if source is None:
                continue
            if source["nature"] == "structured":
                values = source["structured"]
                # Domain field bounds already govern this complete registered
                # record. The host limits its model view with controlled result.read.
                rows.append(
                    {
                        "citation_id": cid,
                        "statement": "已读取固定版本的企业结构化记录。",
                        "quote": structured_quote(source),
                        "values": values,
                        "as_of": as_of,
                        "read_basis_status": source["read_basis_status"],
                        "locator": {
                            "json_pointer": "/content"
                            if source["source_type"] == "knowledge"
                            else "/facts"
                        },
                    }
                )
                coverage.append({"citation_id": cid, "complete": True, "kind": "structured"})
            else:
                outcome, error = outcomes[cid]
                if error is not None:
                    failures.append({"citation_id": cid, "code": error.code})
                    continue
                rows.extend(outcome["rows"])
                coverage.append(outcome["coverage"])
                rejected.extend(outcome["rejected"])
        return {
            "version": 1,
            "rows": rows,
            "row_count": len(rows),
            "coverage": coverage,
            "failures": failures,
            "rejected": rejected,
            "partial": bool(failures or rejected or any(not row["complete"] for row in coverage)),
        }

    def restore_extract(self, scope, arguments, previous):
        selected = self._selected(scope, ExtractInput.model_validate(arguments).citation_ids)
        inherited = {cid for cid, item in selected.items() if "origin_run_id" in item}
        actual, missing = self._current(scope, selected, body=True, allow_updated=inherited)
        if missing:
            code = (
                "SOURCE_STALE"
                if set(missing.values()) <= {"source_changed", "source_dependency_changed"}
                else "SOURCE_UNAVAILABLE"
            )
            raise DomainError(code, "原提取引用已变化或不可用，请重新查询。")
        for row in previous["rows"]:
            source = actual.get(row["citation_id"])
            if source is None or row["quote"] not in source["body"]:
                ledger.deny("evidence_changed")
            if "values" in row and row["values"] != source["structured"]:
                ledger.deny("structured_evidence_changed")
        return deepcopy(previous)

    def guard(self, scope):
        if scope.isolation in {"assistant_extract", "assistant_compare"}:
            self._selected(scope, scope.citation_ids)
        with self.store.transaction(scope) as (session, run):
            action = any(run.versions.get(key) is not None
                         for key in ("verification_action", "work_followup_action"))
            if not action:
                selected, historical = ledger.carried(session, scope)
        with human_snapshot(self.store.engine, scope) as session:
            if action:
                from pdos_next.agent.session.models import AgentRun

                from .action_sources import _discussion_footprint

                ctx = Context(scope.tenant_id, scope.requester_id, scope.requester_id,
                              category_id=scope.category_id)
                _selected, historical, selected = _discussion_footprint(
                    session, ctx, session.get(AgentRun, scope.run_id),
                )
            actual, missing = current(session, selected, allow_updated=historical)
        if missing:
            raise DomainError("SOURCE_UNAVAILABLE", "运行携带的企业引用已失效，请重新查询。")
        if action:
            from .action_taint import classify

            taint = classify(actual)
            if (taint["private"] and not scope.private_context
                or taint["customer_original"] and "customer_original" not in scope.data_categories):
                raise DomainError(
                    "CONVERSATION_HISTORY_REVOKED",
                    "旧运行未绑定完整来源分类，请从原讨论重新续接。",
                )
        categories = set(scope.data_categories)
        for source in actual.values():
            categories.add("internal")
            if source["customer_original"]:
                categories.add("customer_original")
        return frozenset(categories)

    def guard_action(self, scope, tool):
        with self.store.transaction(scope) as (_session, run):
            work_action = deepcopy(run.versions.get("work_followup_action"))
        if work_action is not None:
            if tool != "work.task.create":
                raise DomainError("FORBIDDEN_SCOPE", "本次资料跟进只准备任务创建候选。", 403)
            from pdos_next.agent.session.models import AgentRun

            from .work_followup_actions import check_action

            with human_snapshot(self.store.engine, scope) as session:
                ctx = Context(scope.tenant_id, scope.requester_id, scope.requester_id,
                              category_id=scope.category_id)
                check_action(session, ctx, session.get(AgentRun, scope.run_id), work_action)
            return
        from .verification_candidates import PREPARATION

        if tool == PREPARATION:
            with self.store.transaction(scope) as (_session, run):
                action = deepcopy(run.versions.get("verification_action"))
            if action is not None:
                from pdos_next.agent.session.models import AgentRun

                from .verification_actions import check_action

                with human_snapshot(self.store.engine, scope) as session:
                    ctx = Context(tenant_id=scope.tenant_id, actor_id=scope.requester_id,
                                  requester_id=scope.requester_id, category_id=scope.category_id)
                    check_action(session, ctx, session.get(AgentRun, scope.run_id), action)
                return
        selected, historical = self._carried(scope)
        if not selected:
            return
        with human_snapshot(self.store.engine, scope) as session:
            actual, missing = current(session, selected, allow_updated=historical)
        if missing:
            raise DomainError("SOURCE_UNAVAILABLE", "运行携带的企业依据已不可用。")
        with self.store.transaction(scope) as (_session, run):
            bound = {(row["artifact_id"], row["expected_revision"]) for row in run.read_sources}
        unbound = any(
            item["source_type"] != "artifact"
            or (item["source_id"], item["source_revision"]) not in bound
            or source["private"]
            and not scope.private_context
            or source["customer_original"]
            and "customer_original" not in scope.data_categories
            for cid, item in selected.items()
            for source in [actual[cid]]
        )
        if unbound:
            raise DomainError(
                "FORBIDDEN_SCOPE",
                "请先将所用资料与处理目标一并确认，再继续办理。",
                403,
                detail={"reason_key": "assistant_source_carry_required", "tool": tool,
                        "artifacts_only": all(item["source_type"] == "artifact"
                                              for item in selected.values())},
            )
