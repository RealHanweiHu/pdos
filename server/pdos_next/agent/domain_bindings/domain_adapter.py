"""Trusted domain composition: one command, one Call, one atomic business transaction."""

from dataclasses import replace
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from pdos_next.agent.kernel.bindings import DomainBinding, WriteSource, execution_key
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentRun, AgentToolCall, PublicWebSnapshot
from pdos_next.core.contracts import PAYLOADS, Command, SourceRead
from pdos_next.core.database import category_transaction, tenant_session
from pdos_next.core.models import Receipt
from pdos_next.core.service import (
    Context,
    command_digest,
    command_scope,
    execute,
    receipt_view,
    require_access,
)
from pdos_next.domain.categories.preproject.access import fail
from pdos_next.errors import DomainError

from .execution import (
    check_run_binding,
    finish_domain_call,
    prepare_domain_call,
    recover_domain_call,
)


class ExistingResult(Exception):
    """Rollback an unused new Call before returning a separately verified old Receipt."""

    def __init__(self, receipt_id):
        self.receipt_id = receipt_id


class DomainCommands:
    def __init__(self, engine, *, catalog, registry, route, artifacts=None):
        self.engine, self.catalog, self.registry, self.route = engine, catalog, registry, route
        self.artifacts = artifacts

    @staticmethod
    def context(scope, *, call_id=None):
        return Context(
            scope.tenant_id,
            scope.writer_id,
            scope.requester_id,
            category_id=scope.category_id,
            agent_run_id=scope.run_id,
            cancel_epoch=scope.cancel_epoch,
            agent_call_id=call_id,
        )

    def transaction(self, scope):
        return tenant_session(
            self.engine,
            scope.tenant_id,
            actor_id=scope.writer_id,
            requester_id=scope.requester_id,
            category_id=scope.category_id,
        )

    def read_receipt(self, session, scope, receipt):
        require_access(session, self.context(scope), scope.product_id, write=False)
        actual = session.get(Receipt, receipt.id)
        if (
            actual is None
            or actual.tenant_id != scope.tenant_id
            or actual.category_id != scope.category_id
            or actual.product_id != scope.product_id
        ):
            raise DomainError("FORBIDDEN_SCOPE", "原回执不在当前可读范围。", 403)
        return actual

    def recover(self, scope, spec, arguments, intent_key, *, source: WriteSource):
        if scope.category_id is None:
            raise DomainError("FORBIDDEN_SCOPE", "领域写入须绑定实际品类。", 403)
        if intent_key != execution_key(scope.run_id, source.model_call_id, source.response_index):
            raise DomainError("FORBIDDEN_SCOPE", "恢复引用须来自服务器实际模型账本。", 403)
        with self.transaction(scope) as session:
            # Hold current read authority before Run/Call, without checking write qualification.
            require_access(session, self.context(scope), scope.product_id, lock=True)
            call = session.scalar(
                select(AgentToolCall).where(
                    AgentToolCall.run_id == scope.run_id,
                    AgentToolCall.call_key == intent_key,
                )
            )
            if call is None or call.state != "completed":
                return None
            try:
                bound = DomainBinding.model_validate(call.execution_binding)
            except ValidationError:
                raise DomainError("SOURCE_UNAVAILABLE", "原执行没有可信绑定。") from None
            recovered = recover_domain_call(
                session,
                scope,
                spec,
                arguments,
                source,
                command_digest=bound.command_digest,
                read_receipt=self.read_receipt,
            )
            return recovered[1] if recovered else None

    def _project_artifact_positions(self, session, scope, run, payload: dict) -> dict:
        """D785/P219: Fill exact line quote_sha256 on admitted artifact SourceRefs.

        Models cannot compute UTF-8 SHA-256 digests in weights; when a domain command cites
        an artifact already admitted in this Run by line number or char offset, resolve the
        canonical ``line:N;quote_sha256:<hex>`` position from the verified Artifact row.
        """
        if not isinstance(payload, dict):
            return payload
        top = payload.get("sources")
        nested = payload.get("results")
        if not isinstance(top, list) and not isinstance(nested, list):
            return payload
        import re
        from copy import deepcopy
        from hashlib import sha256

        from pdos_next.core.service import source_for

        from .domain_candidates import _admitted_artifact_reads

        # D893: these position fills are best effort inside the command's transaction. Each
        # read runs in a savepoint so a database error cannot abort the command; only the
        # expected refusals are absorbed, anything else is a defect and is raised.
        try:
            with session.begin_nested():
                admitted = _admitted_artifact_reads(session, run)
        except SQLAlchemyError:
            return payload
        if not admitted:
            return payload
        out = deepcopy(payload)
        groups: list[list] = []
        if isinstance(out.get("sources"), list):
            groups.append(out["sources"])
        if isinstance(out.get("results"), list):
            for res in out["results"]:
                if isinstance(res, dict) and isinstance(res.get("sources"), list):
                    groups.append(res["sources"])
        ctx = self.context(scope)
        cache: dict[tuple[str, int], str | None] = {}
        for srcs in groups:
            for src in srcs:
                if not isinstance(src, dict) or src.get("kind", "artifact") != "artifact":
                    continue
                raw_id = src.get("id")
                rev = src.get("revision")
                if not raw_id or type(rev) is not int:
                    continue
                key = (str(raw_id), rev)
                if key not in admitted:
                    continue
                if key not in cache:
                    try:
                        artifact_id = UUID(str(raw_id))
                        with session.begin_nested():
                            row = source_for(session, ctx, run.product_id, artifact_id, rev)
                        cache[key] = row.content if row and row.content else None
                    except (ValueError, DomainError, SQLAlchemyError):
                        cache[key] = None
                content = cache[key]
                if not content:
                    continue
                lines = content.splitlines()
                if not lines:
                    continue
                pos = str(src.get("position") or "").strip()
                line_no: int | None = None
                m_line = re.match(r"^lines?:([1-9][0-9]*)(?:[-:;].*)?$", pos)
                m_num = re.fullmatch(r"([1-9][0-9]*)", pos)
                m_char = re.match(r"^chars?:(\d+)[:-]\d+$", pos)
                if m_line:
                    line_no = int(m_line[1])
                elif m_num:
                    line_no = int(m_num[1])
                elif m_char:
                    line_no = content[: int(m_char[1])].count("\n") + 1
                elif not pos and len(lines) == 1:
                    line_no = 1
                if line_no is not None and 1 <= line_no <= len(lines):
                    digest_hex = sha256(lines[line_no - 1].encode()).hexdigest()
                    src["position"] = f"line:{line_no};quote_sha256:{digest_hex}"
        return out

    @staticmethod
    def _project_work_task_refs(session, run, payload: dict) -> dict:
        """Map project_current_context task version UUIDs to canonical task_id in work.* refs."""
        if not isinstance(payload, dict) or run.project_id is None:
            return payload
        has_task = isinstance(payload.get("task"), dict)
        has_refs = isinstance(payload.get("task_refs"), list) and bool(payload["task_refs"])
        if not has_task and not has_refs:
            return payload
        from copy import deepcopy

        from pdos_next.domain.projects.work.models import WorkTaskVersion

        out = deepcopy(payload)
        targets: list[dict] = []
        if isinstance(out.get("task"), dict):
            targets.append(out["task"])
        if isinstance(out.get("task_refs"), list):
            targets.extend(r for r in out["task_refs"] if isinstance(r, dict))
        for ref in targets:
            raw_id = ref.get("id")
            rev = ref.get("revision")
            if not raw_id or type(rev) is not int:
                continue
            try:
                vid = UUID(str(raw_id))
            except ValueError:  # D893: only a malformed id is expected here
                continue
            row = session.get(WorkTaskVersion, vid)
            if (
                row is not None
                and row.tenant_id == run.tenant_id
                and row.category_id == run.category_id
                and row.product_id == run.product_id
                and row.project_id == run.project_id
                and row.revision == rev
            ):
                ref["id"] = str(row.task_id)
        return out

    def command(self, session, scope, operation, arguments, intent_key):
        if operation not in PAYLOADS or not isinstance(arguments, dict):
            raise DomainError("SOURCE_UNAVAILABLE", "此领域命令尚未接入。")
        run = session.get(AgentRun, scope.run_id)
        # Even candidate preparation is pinned to the stored Run; payload fields
        # and a caller-provided RunScope never establish scope by themselves.
        check_run_binding(run, scope)
        payload = dict(arguments)
        # work.plan.apply references a PlanProposal. The run's proposal_id is
        # the originating G0 proposal, whose scope remains independently bound.
        scope_fields = ("product_id",) if operation == "work.plan.apply" else (
            "product_id", "proposal_id",
        )
        for key in scope_fields:
            if key in PAYLOADS[operation].model_fields:
                actual = getattr(run, key)
                if key in payload and str(payload[key]) != str(actual):
                    fail(
                        "FORBIDDEN_SCOPE",
                        "proposal_run_mismatch" if key == "proposal_id" else "product_run_mismatch",
                        "命令对象与实际运行不一致。",
                        403,
                    )
                payload[key] = actual
        from pdos_next.agent.subtasks.ref_projections import default_ref_projections

        projections = default_ref_projections()
        if projections.projects_command(operation):
            # P190 / D785: verified Ref-First rows fill canonical fields before checks.
            payload = projections.project_arguments(session, run, operation, payload)
        if operation in {"proposal.create", "proposal.item.patch"}:
            from .spec_parameters import fill_spec_parameters

            # P198: a mapped spec item is completed from its parameter version after P190.
            payload = fill_spec_parameters(session, run, operation, payload)
        payload = self._project_artifact_positions(session, scope, run, payload)
        if operation.startswith("work."):
            payload = self._project_work_task_refs(session, run, payload)
        # Arguments the model got wrong go back to it as a tool error (D245, D479).
        normalized = tool_arguments(PAYLOADS[operation], payload)
        if operation == "evidence.claim.record" and normalized.extraction_row is not None:
            from pdos_next.agent.subtasks.extracted_claim import project_extracted_claim

            # P175: the model names a verified extraction row; the server fills the rest.
            normalized = project_extracted_claim(session, run, normalized)
        current = require_access(session, self.context(scope), run.product_id)
        reads = self._artifact_reads(run)
        pinned = {read.artifact_id: read.expected_revision for read in reads}
        from pdos_next.core.models import Principal

        from .m3_object_reads import _references
        from .proposal_context import KEY, reference_key, stored_references

        # Server-filled row sources (P190/D785) pass the same read pinning as written ones.
        refs = list(_references(payload if projections.projects_command(operation) else arguments))
        for ref in refs:
            if ref.type in {"artifact", "original"}:
                self._require_artifact_read(pinned, ref.id, ref.version)
            elif ref.type == "knowledge":
                self._require_knowledge_entry(session, run, ref)
            elif ref.type == "human":
                person = session.get(Principal, ref.id)
                if (
                    not person
                    or person.tenant_id != run.tenant_id
                    or not person.active
                    or person.kind != "human"
                    or not ref.statement
                    or not ref.statement.strip()
                ):
                    fail(
                        "VALIDATION_FAILED",
                        "human_source_invalid",
                        "source_refs 中 type='human' 须填真实可读人员 UUID 与非空 statement；"
                        "无真实人员 ID 时请设 source_refs=[]。",
                    )
        if KEY in getattr(run, "versions", {}):
            allowed = {reference_key(ref) for ref in stored_references(run)[1]} | {
                ("original", str(read.artifact_id), read.expected_revision) for read in reads
            }
            unbound = [ref for ref in refs if reference_key(ref) not in allowed]
            if unbound:
                # D845: name the refused refs (identities only), so the model can drop or
                # replace exactly those instead of guessing; 12-06 baseline BIZ-06 x2.
                named = "、".join(f"{ref.type}:{ref.id}@{ref.version}" for ref in unbound[:3])
                fail(
                    "MISSING_REQUIRED_EVIDENCE",
                    "source_read_not_bound",
                    f"草稿引用须属于本次运行已绑定的资料；不在其中的引用：{named}。"
                    "改用已绑定资料的编号与版本，或去掉这些引用。",
                )
        source = getattr(normalized, "source", None)
        if operation == "evidence.claim.record" and source is not None:
            if source.kind == "artifact":
                self._require_artifact_read(pinned, source.id, source.version)
            else:
                self._require_snapshot_read(
                    session, run, source.id, source.version, line=source.line, quote=source.quote,
                )
        else:
            source_id = getattr(normalized, "artifact_id", None)
            if source_id is not None:
                self._require_artifact_read(pinned, source_id)
        if operation == "evidence.link.create":
            evidence = normalized.evidence
            if evidence.type == "artifact":
                self._require_artifact_read(pinned, evidence.id, evidence.version)
            elif evidence.type == "snapshot":
                self._require_snapshot_read(
                    session, run, evidence.id, evidence.version, locator=evidence.locator,
                )
        return Command(
            command_id=uuid5(NAMESPACE_URL, intent_key),
            idempotency_key=intent_key,
            category_id=scope.category_id,
            product_id=scope.product_id,
            operation=operation,
            expected_revision=current.revision,
            source_read_set=reads,
            payload=normalized.model_dump(
                mode="json", exclude_unset=operation == "product.definition.item.patch"
            ),
        )

    @staticmethod
    def _artifact_reads(run):
        reads, versions = [], {}
        for raw in run.read_sources:
            try:
                parsed = SourceRead.model_validate(
                    {
                        "artifact_id": raw["artifact_id"],
                        "expected_revision": raw["expected_revision"],
                    }
                )
                product_id = raw.get("product_id")
                if product_id is not None:
                    source_product = UUID(str(product_id))
                    if run.product_id is not None and source_product != run.product_id:
                        raise ValueError("Artifact belongs to another product")
                if (
                    parsed.artifact_id in versions
                    and versions[parsed.artifact_id] != parsed.expected_revision
                ):
                    raise ValueError("Conflicting source versions")
            except (KeyError, TypeError, ValueError, ValidationError):
                fail(
                    "SOURCE_UNAVAILABLE",
                    "run_source_binding_invalid",
                    "运行读取账本缺少可信来源版本或范围。",
                )
            if parsed.artifact_id not in versions:
                reads.append(parsed)
            versions[parsed.artifact_id] = parsed.expected_revision
        return reads

    @staticmethod
    def _require_knowledge_entry(session, run, ref):
        """A knowledge ref names one entry version, checked here and not first at confirmation.

        D839: in the 12-06 baseline the model cited a knowledge item by its ``lineage_id``;
        the candidate was shown and then failed when the person confirmed it.
        """
        from pdos_next.domain.categories.preproject.category_models import (
            KnowledgeCurrent,
            KnowledgeEntry,
        )

        entry = session.get(KnowledgeEntry, ref.id)
        if entry is not None and entry.category_id == run.category_id:
            if entry.version != ref.version:
                fail(
                    "VALIDATION_FAILED",
                    "knowledge_version_mismatch",
                    f"知识引用的 version 须是该条目自己的 version（{entry.version}）。",
                )
            return
        if session.get(KnowledgeCurrent, (run.tenant_id, ref.id)) is not None:
            fail(
                "VALIDATION_FAILED",
                "knowledge_ref_is_lineage",
                "知识引用的 id 填 category_knowledge 返回条目的 id，不是 lineage_id；"
                "version 填该条目的 version。",
            )
        fail(
            "VALIDATION_FAILED",
            "knowledge_ref_unknown",
            "知识引用须是本品类 category_knowledge 实际返回的条目 id 与 version，不要自造。",
        )

    @staticmethod
    def _require_artifact_read(pinned, identity, version=None):
        if identity not in pinned or (version is not None and pinned[identity] != version):
            fail(
                "MISSING_REQUIRED_EVIDENCE",
                "source_read_not_bound",
                "运行未绑定此来源的明确版本。",
            )

    @staticmethod
    def _require_snapshot_read(
        session, run, identity, version, *, line=None, quote=None, locator=None,
    ):
        snapshot = session.get(PublicWebSnapshot, identity)
        if (
            not snapshot
            or snapshot.tenant_id != run.tenant_id
            or snapshot.category_id != run.category_id
            or version != 1
            or snapshot.status not in {"ok", "partial"}
        ):
            fail("SOURCE_UNAVAILABLE", "snapshot_unavailable", "快照不在运行实际可用的品类范围。")
        if snapshot.registered_by_run_id != run.id:
            from pdos_next.agent.subtasks.snapshot_read_ledger import validate_snapshot_read

            from .execution import scope_for_run

            candidates = session.scalars(select(AgentToolCall).where(
                AgentToolCall.run_id == run.id,
                AgentToolCall.tool == "research.read",
                AgentToolCall.state == "completed",
                AgentToolCall.execution_binding["read_kind"].astext == "registered_snapshot/v1",
                AgentToolCall.result["snapshot_id"].astext == str(identity),
            )).all()
            for call in candidates:
                try:
                    if line is not None and quote:
                        validate_snapshot_read(
                            session, scope_for_run(run), identity, version, line, quote,
                            call_id=call.id,
                        )
                    else:
                        from pdos_next.agent.subtasks.snapshot_locator import (
                            validate_snapshot_locator,
                        )

                        validate_snapshot_locator(
                            session, scope_for_run(run), identity, version, locator,
                            call_id=call.id,
                        )
                except DomainError:
                    continue
                return
            fail(
                "SOURCE_UNAVAILABLE",
                "snapshot_read_not_bound",
                "复用其他运行快照须先登记可信读取账本。",
            )
        receipt = session.get(Receipt, snapshot.receipt_id)
        if (
            not receipt
            or receipt.tenant_id != run.tenant_id
            or receipt.category_id != run.category_id
            or receipt.requester_id != run.requester_id
            or receipt.operation != "research.snapshot.register"
            or receipt.subject_type != "public_web_snapshot"
            or receipt.subject_id != snapshot.id
            or receipt.subject_revision != version
            or receipt.agent_run_id not in {None, run.id}
        ):
            fail(
                "SOURCE_UNAVAILABLE",
                "snapshot_registration_invalid",
                "快照没有属于实际运行的登记回执。",
            )

    def execute(self, scope, operation, arguments, intent_key, *, source: WriteSource):
        spec = self.registry.get(operation)
        if spec.operation_key != operation or spec.tier != "T0" or scope.isolation != "main":
            raise DomainError("NAMED_DECISION_REQUIRED", "此操作没有 AI 自动执行权。", 403)
        previous = self.recover(scope, spec, arguments, intent_key, source=source)
        if previous is not None:
            return previous
        ctx = self.context(scope)

        def write(session):
            # The actual command transaction owns its ports; another API/worker bootstrap
            # sharing this Engine cannot replace them between prepare and common execute.
            session.info["domain_command_owner"] = self
            command = self.command(session, scope, operation, arguments, intent_key)
            command_scope(session, ctx, command, lock=True)
            from pdos_next.domain.projects.npi.automatic import OPERATIONS as NPI_AUTOMATIC

            from .project_current_context import admit_npi_write, before_npi_write

            if operation in NPI_AUTOMATIC:
                before_npi_write(session, scope)
            call, previous = prepare_domain_call(
                session,
                scope,
                spec,
                arguments,
                source,
                catalog=self.catalog,
                registry=self.registry,
                route=self.route,
                command_digest=command_digest(command),
                read_receipt=self.read_receipt,
            )
            if previous is not None:
                return previous
            result = execute(session, replace(ctx, agent_call_id=call.id), command)
            receipt = session.get(Receipt, UUID(result["id"]))
            if (
                receipt.agent_run_id != scope.run_id
                or receipt.command_id != command.command_id
                or receipt.request_digest != command_digest(command)
            ):
                raise ExistingResult(receipt.id)
            result = finish_domain_call(session, scope, call.id, receipt.id)
            if operation in NPI_AUTOMATIC:
                admit_npi_write(session, scope, receipt)
            return result

        try:
            return category_transaction(self.engine, ctx, write)
        except ExistingResult as previous:
            with self.transaction(scope) as session:
                receipt = session.get(Receipt, previous.receipt_id)
                if receipt is None:
                    raise DomainError(
                        "FORBIDDEN_SCOPE", "已有结果不在当前可读范围。", 403
                    ) from None
                receipt = self.read_receipt(session, scope, receipt)
                if receipt.operation != operation:
                    raise DomainError("FORBIDDEN_SCOPE", "已有结果的操作不一致。", 403) from None
                return {**receipt_view(receipt), "existing_result": True}
