"""Final answer sources and four lookup states come exclusively from actual read proofs."""

from copy import deepcopy
from uuid import UUID

from sqlalchemy import select

from pdos_next.agent.domain_bindings.execution import scope_for_run
from pdos_next.agent.kernel.prompts import capabilities
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.agent.subtasks.assistant_result import attach as ordinary_answer
from pdos_next.errors import DomainError

from . import assistant_ledger as ledger
from .assistant_sources import current
from .locations import span

# D541: appended when the answer's table failed only the structure check and was dropped.
TABLE_UNVERIFIED = "\n\n（系统说明：随附的表格没有通过结构核对，已去掉；这段文字未经系统核对。）"


def extraction_rows(session, scope):
    """This run's own evidence.extract rows, as the host verified and stored them."""
    rows = []
    calls = session.scalars(select(AgentToolCall).where(
        AgentToolCall.tenant_id == scope.tenant_id, AgentToolCall.run_id == scope.run_id,
        AgentToolCall.tool == "evidence.extract", AgentToolCall.state == "completed",
        AgentToolCall.execution_binding["isolation"].astext == "main",
    ).order_by(AgentToolCall.created_at, AgentToolCall.id)).all()
    for call in calls:
        result = call.result if isinstance(call.result, dict) else {}
        hashes = {
            (item.get("artifact_id"), item.get("revision")): item.get("content_hash")
            for item in result.get("coverage") or [] if isinstance(item, dict)
        }
        for row in result.get("rows") or []:
            key = (row.get("artifact_id"), row.get("revision"))
            if isinstance(row.get("quote"), str) and hashes.get(key):
                rows.append({**row, "content_hash": hashes[key]})
    return rows


def _line_bounds(body, number):
    offset = 0
    for index, fragment in enumerate(body.splitlines(keepends=True), 1):
        if index == number:
            return offset, offset + len(fragment)
        offset += len(fragment)
    return None


def bridged_evidence(rows, citations, actual):
    """Extraction rows as literal evidence of the issued citation for the same original.

    D717, P170: a skill run reads a customer original through evidence.extract, whose rows the
    host already checked against the sealed parsed text, and cites that original by the
    citation assistant.materials.read issued for it. Those rows were not evidence of the
    citation, so every such answer failed the reference check and was discarded. A row
    counts only for an issued artifact citation of the same version and content hash,
    and only where its quote is found again, at its own line, in the body read now.
    """
    evidence = []
    for cid, item in citations.items():
        source = actual.get(cid)
        if source is None or item.get("source_type") != "artifact":
            continue
        body = source.get("body")
        if not isinstance(body, str):
            continue
        for row in rows:
            if (row["artifact_id"], row["revision"], row["content_hash"]) != (
                item.get("source_id"), item.get("source_revision"), item.get("content_hash")
            ):
                continue
            quote, locator = row["quote"], row.get("locator")
            start = -1
            if isinstance(locator, str) and locator.startswith("line:"):
                try:
                    bounds = _line_bounds(body, int(locator[5:]))
                except ValueError:
                    bounds = None
                if bounds is not None:
                    start = body.find(quote, bounds[0], bounds[1])
            elif body.count(quote) == 1:
                start = body.find(quote)
            if start < 0:
                continue
            evidence.append({"citation_id": cid, "quote": quote,
                             "locator": span(source, start, start + len(quote))})
    return evidence


def readable_runs(session, runs):
    """Validate actual provenance, then batch the authority check across output origins."""
    citations, by_run = {}, {}
    # D757: one ledger pass for the whole page, with what its proofs look up read in a
    # few set queries first (ledger.prefetch), so the cost does not grow with the page;
    # an earlier round shared by several heads is proven once in this snapshot (D268).
    with ledger.page_pass(session, runs):
        for run in runs:
            try:
                values, _historical = ledger.carried(session, scope_for_run(run))
            except DomainError as error:
                if error.code not in {"FORBIDDEN_SCOPE", "SOURCE_UNAVAILABLE"}:
                    raise
                continue
            citations.update(values)
            by_run[run.id] = set(values)
    actual, missing = current(session, citations, allow_updated=set(citations))
    return {
        identity: {cid: actual[cid] for cid in ids}
        for identity, ids in by_run.items()
        if not ids.intersection(missing)
    }


# The AgentRun columns the carried-source check reads; a list loads only these (D757).
SOURCE_CHECK_COLUMNS = ledger.RUN_COLUMNS


def hidden_runs(session, runs):
    """The runs whose answer is hidden now because a carried source is no longer readable.

    D757: the single Run read and the Session list, Session runs and history pages all
    decide with this one check, so a list never shows as ordinary a Run whose read hides
    it. A page of heads is checked in one batch.
    """
    readable = readable_runs(session, runs)
    return {run.id for run in runs if run.id not in readable}


def checked_sources(session, run):
    values = readable_runs(session, [run])
    if run.id not in values:
        raise DomainError("FORBIDDEN_SCOPE", "这次回答依赖的资料已不可读取，原内容已隐藏。", 403)
    return values[run.id]


def stored_answer(session, run, actual=None):
    """HTTP retrieval rechecks own and actually carried source ACLs in the same RR snapshot.

    ``actual`` is this run's entry from ``readable_runs`` when the caller already checked
    it in the same snapshot.
    """
    if actual is None:
        actual = checked_sources(session, run)
    value = deepcopy(run.result)
    if isinstance(value, dict):
        answer = value.get("result", {}).get("assistant")
        if isinstance(answer, dict):
            from .navigation import links

            destinations = links(session, actual)
            for source in answer.get("sources", []):
                source.pop("object_url", None)
                source.pop("object_label", None)
                source.update(destinations.get(source.get("citation_id"), {}))
                current_source = actual.get(source.get("citation_id"))
                if current_source:
                    source["read_basis_status"] = current_source["read_basis_status"]
                    source["fixed_body_available"] = current_source["fixed_body_available"]
                    review = current_source.get("knowledge_review") or (
                        current_source.get("structured") or {}
                    ).get("knowledge_review")
                    if review:
                        source["knowledge_review"] = review
        if isinstance(answer, dict) and any(row.get("updated") for row in actual.values()):
            answer["notice"] = "资料已更新；这条历史回答保留原版本，当前事实请重新查询。"
            for source in answer.get("sources", []):
                if actual.get(source.get("citation_id"), {}).get("updated"):
                    source["currentness"] = "updated"
    return value


# P238: why a search did not complete, in the reader's words.
FAILED_REASONS = {
    "MODEL_BUDGET_EXCEEDED": "本轮查找次数已达上限",
    "RATE_LIMITED": "请求过于频繁",
    "TIMEOUT": "超时",
    "DEADLINE_EXCEEDED": "超时",
    "SOURCE_UNAVAILABLE": "资料或检索服务暂时不可用",
    "FORBIDDEN_SCOPE": "无权读取这个范围",
    "VALIDATION_FAILED": "查询参数无效",
    "INVALID_PAYLOAD": "查询参数无效",
}
FAILED_LISTED = 3
QUERY_SHOWN = 40
LIMITED_NOTE = "检索时有部分可读资料尚未完成索引或安全复核"


def search_coverage(rows, query_of=None):
    """One observation per exact request. A later retry supersedes that request only.

    P238 keeps two outcomes apart. ``incomplete``: the last attempt failed or returned
    no count. ``limited``: it completed and returned a count while part of the readable
    material was not indexed or safety-checked yet.
    """
    last = {}
    attempts = []
    for row in rows:
        raw = row.result or {}
        returned = raw.get("returned")
        ran = (row.state == "completed" and not row.error_code and type(returned) is int
               and returned >= 0)
        if ran and (raw.get("coverage") or {}).get("status") == "current":
            item = {"state": "read", "returned": returned}
        elif ran and (raw.get("coverage") or {}).get("status") == "partial":
            item = {"state": "limited", "returned": returned}
        else:
            item = {"state": "incomplete"}
        last[row.input_digest] = (item, row)
        attempts.append(item)
    states = [item["state"] for item, _row in last.values()]
    if "incomplete" not in states and "limited" not in states:
        return None
    failed = []
    for item, row in last.values():
        if len(failed) == FAILED_LISTED:
            break
        if item["state"] != "incomplete":
            continue
        query = query_of(row) if query_of else None
        raw = row.result if isinstance(row.result, dict) else {}
        reason_code = raw.get("reason") if isinstance(raw.get("reason"), str) else ""
        if reason_code in FAILED_REASONS:
            reason_text = FAILED_REASONS[reason_code]
        else:
            reason_text = FAILED_REASONS.get(row.error_code or "", "没有返回结果")
        failed.append({
            "reason": reason_text,
            **({"query": query} if query else {}),
        })
    return {"attempts": attempts, "incomplete_queries": states.count("incomplete"),
            "limited_queries": states.count("limited"), "failed": failed,
            "empty_queries": sum(item["state"] == "read" and item["returned"] == 0
                                 for item, _row in last.values()),
            "matched_queries": sum(item.get("returned", 0) > 0 for item, _row in last.values())}


def search_query(session, scope, run, call):
    """Show only query words proven by this run's own main-graph model and read ledgers."""
    from pdos_next.agent.domain_bindings.primitive_facades import unwrap_facade_request

    from .assistant_depth import bound_read_arguments

    try:
        arguments = bound_read_arguments(session, scope, run, call)
        tool, params = unwrap_facade_request(call.tool, arguments)
    except DomainError:
        return None
    query = params.get("query") if tool == "assistant.search" else None
    if not isinstance(query, str) or not query.strip():
        return None
    words = " ".join(query.split())
    return words if len(words) <= QUERY_SHOWN else words[:QUERY_SHOWN] + "…"


def recalled_memory(run, tool_results):
    """D733, P181: memory this Run actually received, by the server's usage list.

    Personal notes and team scope notes that went into the envelope, or anything
    ``memory.search`` (including via ``workspace.search``) returned. The recent-work
    catalog alone does not count: it holds only a line of each goal, no answer.
    """
    usage = ((getattr(run, "versions", None) or {}).get("memory_usage") or {})
    if usage.get("notes") or usage.get("scope_notes"):
        return True
    for item in tool_results:
        val = item.get("value")
        if not isinstance(val, dict):
            continue
        is_mem = item.get("tool") == "memory.search" or (
            item.get("tool") == "workspace.search"
            and ("notes" in val or "scope_notes" in val)
        )
        if is_mem and any(val.get(key) for key in ("items", "notes", "scope_notes")):
            return True
    return False


def _failed_notice(coverage):
    count = coverage["incomplete_queries"]
    listed = coverage.get("failed", [])[:FAILED_LISTED]
    named = [f"「{item['query']}」{item['reason']}" for item in listed if item.get("query")]
    if named:
        detail = "：" + "；".join(named) + ("；其余略" if count > len(named) else "")
    else:
        reasons = list(dict.fromkeys(item["reason"] for item in listed))
        detail = "（" + "、".join(reasons) + "）" if reasons else ""
    return f"有 {count} 项查询未能完成{detail}。这部分结果尚不能确认，可以让我重查。"


def apply_search_coverage(result, coverage, scope_text, *, keep_answer, matched=True):
    """Write what the lookup could not confirm, and mark the Run partial only when that
    can change the answer (P238).

    A query that did not complete always does. Material that was not all searchable
    does only when nothing was found: with records found the answer stands and the
    notice says the result may not be complete.
    """
    assistant = result["result"]["assistant"]
    assistant["coverage"]["search"] = coverage
    failed = coverage["incomplete_queries"]
    limited = coverage.get("limited_queries", 0)
    empty = coverage["empty_queries"]
    if not failed and limited and matched and assistant.get("lookup") != "no_match":
        note = LIMITED_NOTE + "，结果可能不全；需要完整结果时可稍后让我重查。"
        assistant["notice"] = " ".join(x for x in (assistant.get("notice"), note) if x)
        return
    parts = []
    if empty:
        parts.append(f"在{scope_text}中，有 {empty} 项已完成的查询没有找到匹配记录。")
    if failed:
        parts.append(_failed_notice(coverage))
    if limited and failed:
        parts.append(LIMITED_NOTE + "，结果可能不全。")
    elif limited:
        lead = "另外，" if empty else f"在{scope_text}中没有找到匹配记录，但"
        parts.append(lead + LIMITED_NOTE + "，所以不能确认没有；可稍后让我重查。")
    notice = "".join(parts)
    if not keep_answer:
        assistant["lookup"] = "incomplete"
        assistant["unknowns"] = []
        result["summary"] = notice
    assistant["notice"] = " ".join(dict.fromkeys(x for x in (
        assistant.get("notice") if keep_answer and assistant.get("lookup") != "no_match" else None,
        notice,
    ) if x))
    if assistant.get("lookup") == "no_match":
        assistant["lookup"] = "incomplete"
    result["status"] = "partial"


def _attempted_search(session, run_id):
    from pdos_next.agent.domain_bindings.primitive_facades import (
        facade_tools_for,
        resolve_call_target,
    )

    for call in session.scalars(select(AgentToolCall).where(
        AgentToolCall.run_id == run_id,
        AgentToolCall.tool.in_(ledger.TOOLS | facade_tools_for(ledger.TOOLS)),
    )):
        try:
            if resolve_call_target(session, call)[0] in ledger.TOOLS:
                return True
        except DomainError:
            continue
    return False


def _requested_citations(business):
    """Both supported selector locations share one validation and size limit."""
    requested, invalid = [], False
    proposed = business.get("assistant")
    nested = proposed.get("citation_ids", []) if isinstance(proposed, dict) else []
    for raw_ids in (business.get("citation_ids", []), nested):
        if not isinstance(raw_ids, list) or len(raw_ids) > 20:
            invalid = True
            continue
        for raw in raw_ids:
            try:
                requested.append(str(UUID(str(raw))))
            except ValueError:
                invalid = True
    requested = list(dict.fromkeys(requested))
    return (requested, invalid) if len(requested) <= 20 else ([], True)


def attach(adapter, scope, output, tool_results):
    requested, invalid = _requested_citations(output.get("result") or {})
    with adapter.store.transaction(scope) as (session, run):
        from pdos_next.agent.domain_bindings.primitive_facades import resolve_call_target

        identities = (getattr(run, "versions", None) or {}).get("prompt_identities", {})
        main_version = identities.get("main", {}).get("version")
        caps = capabilities(main_version)
        grounded = caps.grounded_reply
        recalled = recalled_memory(run, tool_results)
        coverage = None
        if grounded:
            raw_attempts = session.scalars(select(AgentToolCall).where(
                AgentToolCall.tenant_id == scope.tenant_id, AgentToolCall.run_id == run.id,
                AgentToolCall.tool.in_({"assistant.search", "workspace.search"}),
                AgentToolCall.execution_binding["isolation"].astext == "main",
            ).order_by(AgentToolCall.created_at, AgentToolCall.id)).all()
            attempts = []
            for attempt in raw_attempts:
                if attempt.tool == "assistant.search":
                    attempts.append(attempt)
                else:
                    try:
                        if resolve_call_target(session, attempt)[0] == "assistant.search":
                            attempts.append(attempt)
                    except DomainError:
                        pass
            coverage = search_coverage(
                attempts, lambda call: search_query(session, scope, run, call)
            )
        calls = ledger.completed(session, scope)
        citations = ledger.issued(session, scope)
        extracted_rows = extraction_rows(session, scope)
        if not calls and not requested and not invalid and not _attempted_search(session, run.id):
            return ordinary_answer(output, tool_results)
    result = deepcopy(output)
    body = result.setdefault("result", {})
    proposed = body.pop("assistant", {})
    proposed = proposed if isinstance(proposed, dict) else {}
    body.pop("citation_ids", None)
    inherited = {cid for cid, item in citations.items() if "origin_run_id" in item}
    actual, missing = adapter._current(scope, citations, body=True, allow_updated=inherited)
    from .assistant_sources import human_snapshot
    from .navigation import links

    with human_snapshot(adapter.store.engine, scope) as session:
        destinations = links(session, actual)
    evidence = []
    checked_reads = []
    partial = bool(missing)
    for call, _arguments in calls:
        if call.tool in ledger.ROOT_TOOLS | {"assistant.citations.read"}:
            # P238: under a grounded reply, a search whose material was not all
            # searchable is judged with the other queries below, not here.
            if not (grounded and call.tool == "assistant.search"):
                partial |= call.result.get("coverage", {}).get("status") == "partial"
            continue
        if call.tool == "assistant.compare":
            continue  # Its batches are assembled together below.
        partial |= bool(call.result.get("partial"))
        for row in call.result.get("rows", []):
            cid = row.get("citation_id")
            source = actual.get(cid)
            if source is None or row.get("quote") not in source["body"]:
                continue
            if "values" in row and row["values"] != source["structured"]:
                continue
            evidence.append(row)
        if (
            call.tool == "assistant.extract"
            and not call.result.get("rejected")
            and not call.result.get("failures")
        ):
            for cov in call.result.get("coverage") or []:
                if not isinstance(cov, dict):
                    continue
                cid = cov.get("citation_id")
                if (
                    cid in actual
                    and cov.get("kind") == "untrusted"
                    and cov.get("complete") is True
                    and type(cov.get("read_chars")) is int
                    and cov["read_chars"] > 0
                ):
                    checked_reads.append(cid)
    evidence.extend(bridged_evidence(extracted_rows, citations, actual))
    from .comparison_result import assemble

    comparison, compared_evidence, compared_unknowns = assemble(calls, citations, actual)
    evidence.extend(compared_evidence)
    if comparison is not None:
        partial |= not comparison["complete"]
    from .task_result import assemble as assemble_task

    task_result, task_evidence, task_unknowns = assemble_task(
        proposed.get("task_result"), evidence, actual
    )
    evidence.extend(task_evidence)
    # Cell references are selectors, not independent authority. assemble_task
    # returns them only after matching the actual extraction and current source.
    requested = list(dict.fromkeys([*requested, *(row["citation_id"] for row in task_evidence)]))
    partial |= bool(task_unknowns)
    # D606 / P12: when assistant.extract completely read a current source via
    # assistant.passage.read (read_chars > 0, zero rejections/failures) and honestly
    # returned zero rows because the asked-for fact is absent, keep that verified read
    # citable without ever admitting unread search hits.
    evidenced_ids = {row["citation_id"] for row in evidence}
    checked_evidence = [
        {
            "citation_id": cid,
            "quote": "",
            "locator": citations[cid].get("locator") or {"char_start": 0, "char_end": 0},
        }
        for cid in dict.fromkeys(checked_reads)
        if cid not in evidenced_ids and cid in actual
    ]
    display_evidence = [*evidence, *checked_evidence]
    valid_ids = {row["citation_id"] for row in display_evidence}
    # D741, P186: a search hit this Run was given, still current, whose text the model
    # never read has no quote to show. It is simply not cited, the same as an answer
    # that lists no IDs. Only IDs never issued here, or no longer current, reject the prose.
    unread = {cid for cid in requested if cid in actual and cid not in valid_ids}
    invalid |= bool(set(requested) - valid_ids - unread)
    if (
        caps.text_first_reply
        and not requested
        and not invalid
        and not proposed
        and display_evidence
    ):
        # P203: a native text-first answer does not call pdos_agent_output solely to echo
        # citation IDs; attach every citation backed by verified reads or extracted evidence.
        cited = list(dict.fromkeys(row["citation_id"] for row in display_evidence))
    else:
        cited = [identity for identity in requested if identity in valid_ids]
    sources = []
    seen = set()
    for row in display_evidence:
        cid = row["citation_id"]
        if cid not in cited or (cid, row["quote"]) in seen:
            continue
        seen.add((cid, row["quote"]))
        source, item = actual[cid], citations[cid]
        sources.append(
            {
                "citation_id": cid,
                **{
                    key: item[key]
                    for key in (
                        "source_type",
                        "source_id",
                        "source_revision",
                        "content_hash",
                        "category_id",
                        "product_id",
                        "project_id",
                        "proposal_id",
                        "nature",
                    )
                },
                **({"knowledge_review": source["knowledge_review"]}
                   if source.get("knowledge_review") else {}),
                "title": source["title"],
                "object_id": item.get("object_id", item["source_id"]),
                **destinations.get(cid, {}),
                "quote": row["quote"],
                "locator": row["locator"],
                "currentness": "history"
                if not source["is_current"] or cid in inherited and source["updated"]
                else "current",
                "read_basis_status": source["read_basis_status"],
                "fixed_body_available": source["fixed_body_available"],
                **({"relation": item["relation"]} if item.get("relation") else {}),
                **(
                    {"group": item["group"], "group_label": item["group_label"]}
                    if item.get("group") in {"current", "same_category"}
                    else {}
                ),
                "url": (
                    f"/api/v1/categories/{scope.category_id}"
                    if scope.category_id
                    else "/api/v1/personal"
                )
                + f"/agent-runs/{scope.run_id}/assistant-sources/{cid}"
                + (f"?change_id={row['change_id']}" if row.get("change_id") else ""),
            }
        )
    found = len({(row["source_type"], row["source_id"]) for row in actual.values()})
    successful_searches = [call for call, _args in calls if call.tool in ledger.ROOT_TOOLS]
    extracted = any(call.tool == "assistant.extract" for call, _args in calls)
    extracted |= comparison is not None
    scope_text = (
        "当前项目的可读资料"
        if scope.project_id
        else "当前提案的可读资料"
        if scope.proposal_id
        else "当前型号的可读资料"
        if scope.product_id
        else "当前品类的可读资料"
        if scope.category_id
        else "本人当前可读的公司资料"
    )
    grouped_searches = [call.result for call in successful_searches if call.result.get("groups")]
    if any(
        item.get("scope_policy", {}).get("fallback_performed") for item in grouped_searches
    ) or any(citations[cid].get("group") == "same_category" for cid in cited):
        scope_text += "及同品类其他项目的可读资料"
    lookup = "cited" if cited else "uncited" if found else "no_match"
    notice = (
        None
        if cited
        else (f"找到 {found} 条相关记录" if found else f"在{scope_text}中没有找到相关记录")
    )
    if not successful_searches and not extracted and found == 0:
        partial, notice = True, "部分公司资料当前未检索到，已先按当前可读范围作答。"
    elif missing:
        notice = "部分资料当前无法复核，请重新查询。"
    elif any(actual[cid]["read_basis_status"] == "needs_recheck" for cid in cited):
        notice = "部分引用的登记依据已变化，历史记录保留，当前适用性待重核。"
    elif any(not actual[cid]["is_current"] for cid in cited):
        notice = "引用保留原历史版本；当前事实请重新查询。"
    unknowns = proposed.get("unknowns", [])
    unknowns = (
        [value[:500] for value in unknowns[:10] if isinstance(value, str)]
        if isinstance(unknowns, list)
        else []
    )
    unknowns.extend(compared_unknowns)
    unknowns.extend(task_unknowns)
    assistant = {
        "version": 1,
        "kind": "enterprise" if cited else "general",
        "lookup": lookup,
        "citation_ids": cited,
        "sources": sources,
        "notice": notice,
        "scope_label": scope_text,
        "matched_count": found,
        "as_of": successful_searches[-1].result["as_of"]
        if successful_searches
        else max(
            (actual[row["citation_id"]]["as_of"].isoformat() for row in display_evidence),
            default=None,
        ),
        "coverage": {
            "returned": len(sources),
            "unavailable": [{"citation_id": cid, "code": code} for cid, code in missing.items()],
        },
        "unknowns": unknowns,
    }
    if grouped_searches:
        # Counts describe only the latest actual grouped read, never model claims.
        latest = grouped_searches[-1]
        assistant["search_groups"] = [
            {
                **group,
                "returned": sum(
                    item["citation_id"] in actual
                    for item in latest["items"]
                    if item["group"] == group["id"]
                ),
                "truncated": group["truncated"] if not missing else False,
            }
            for group in latest["groups"]
        ]
        assistant["scope_policy"] = latest["scope_policy"]
    if comparison is not None:
        assistant["comparison"] = comparison
        if not comparison["complete"]:
            result["summary"] = "本次只完成部分资料比较，未核对的变化或解析缺口仍待处理。"
        elif comparison["stats"]["changes"] == 0:
            result["summary"] = "按已记录的解析内容对齐比较，未发现段落或单元格值差异。"
    if task_result is not None:
        assistant["task_result"] = task_result
    if task_unknowns:
        kept = result.get("summary") if task_result is None else None
        # D541: a table that only failed the structure check is dropped, but the model's
        # own summary stays, marked as unverified (P122 does the same for the main graph).
        # A table whose cells failed the reference check still replaces the summary.
        result["summary"] = (
            kept.rstrip() + TABLE_UNVERIFIED
            if isinstance(kept, str) and kept.strip()
            else "部分任务结果未通过引用或登记字段核对，未核对的内容已标为待确认。"
        )
    if missing or invalid:
        # Unconstrained prose could contain a revoked quote even if the model did
        # not cite it. Keep verified source rows, discard the dependent prose.
        result["summary"] = "部分引用已变化、不可用或尚未核对，请重新查询后继续。"
        assistant.pop("comparison", None)
        assistant.pop("task_result", None)
        assistant["unknowns"] = ["部分引用未通过当前复核，请重新查询。"]
        body = {}
        partial = True
    body["assistant"] = assistant
    result["result"] = body
    if coverage and not (missing or invalid):
        # A separate deliverable, a readable prior conversation, or the notes and
        # records memory gave this Run (D733, P181) can still answer the question when
        # one enterprise query fails. Preserve that answer; the notice still says the
        # lookup is incomplete.
        history = any(
            item.get("tool") in {"conversation.history", "workspace.inspect"}
            and isinstance(item.get("value"), dict)
            and item["value"].get("turns")
            for item in tool_results
        )
        deliverable = bool(extracted_rows) or any(
            item.get("tier") in {"T0", "T1"} for item in tool_results
        )
        independent = bool(
            cited or found or comparison or task_result or history or recalled or deliverable
        )
        apply_search_coverage(
            result, coverage, scope_text, keep_answer=independent, matched=bool(cited or found)
        )
    if partial:
        result["status"] = "partial"
        result["unfinished"] = [*result.get("unfinished", []), "企业资料的引用或覆盖尚未完整核对。"]
    return result
