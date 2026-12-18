"""Durable human candidates over actual prepared content and common receipts."""

from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError
from sqlalchemy import func, select

from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core.contracts import PAYLOADS, Command
from pdos_next.core.models import Receipt, RequestKey
from pdos_next.core.service import receipt_view, require_access, source_for
from pdos_next.domain.categories.preproject.access import fail, proposal
from pdos_next.domain.categories.preproject.models import PreparedCandidate
from pdos_next.domain.categories.preproject.provenance import CONTENT_OPERATIONS, content
from pdos_next.errors import DomainError

from .execution import check_run_binding

G0_SUBMIT = "proposal.g0.submit"
G0_KIND = "g0_submit"
STATUS_OP = "work.status_update.create"
STATUS_KIND = "status_update"
TASK_CREATE_OP = "work.task.create"
TASK_CREATE_KIND = "project_task_create"
INTAKE_KIND = "progress_intake"
GENERIC_KIND = "generic"


def record(session, scope, command, intent_key):
    """Called inside candidate preparation, never from model output or a read API."""
    if command.operation not in CONTENT_OPERATIONS:
        fail("NAMED_DECISION_REQUIRED", "named_decision_only", "此候选须到具名决定入口办理。", 403)
    run = session.scalar(select(AgentRun).where(AgentRun.id == scope.run_id).with_for_update())
    check_run_binding(run, scope)
    candidate = session.scalar(
        select(PreparedCandidate).where(
            PreparedCandidate.tenant_id == scope.tenant_id,
            PreparedCandidate.run_id == run.id,
            PreparedCandidate.operation == command.operation,
            PreparedCandidate.candidate_digest == command.payload["candidate_digest"],
        )
    )
    if candidate is None or candidate.payload != content(
        PAYLOADS[command.operation].model_validate(command.payload)
    ):
        fail("FORBIDDEN_SCOPE", "candidate_binding_invalid", "候选没有实际准备记录。", 403)
    return _record(
        session, scope, run, command, intent_key, uuid4(), candidate_id=str(candidate.id),
    )


def record_g0_submission(owner, session, scope, command, arguments, intent_key):
    from pdos_next.domain.categories.preproject.provenance import source_from_intent

    from .execution import verify_source

    run = session.scalar(select(AgentRun).where(AgentRun.id == scope.run_id).with_for_update())
    check_run_binding(run, scope)
    source = source_from_intent(session, scope, G0_SUBMIT, intent_key, catalog=owner.catalog)
    verify_source(
        session, scope, run, owner.registry.get(G0_SUBMIT), arguments, source,
        catalog=owner.catalog, registry=owner.registry, route=owner.route(session, scope),
        prepare_only=True,
    )
    row = proposal(session, owner.commands.context(scope), scope.proposal_id)
    if row.owner_id != scope.requester_id:
        fail("NAMED_DECISION_REQUIRED", "owner_only", "提案由负责人本人提交评审。", 403)
    if (row.revision != command.payload["expected_revision"]
            or row.status not in {"draft", "returned"}):
        fail("VERSION_CONFLICT", "proposal_revision_moved", "请重新读取当前可提交的提案。")
    command.expected_revision = row.revision
    return _record(
        session, scope, run, command, intent_key, uuid5(command.command_id, G0_SUBMIT),
        kind=G0_KIND,
    )


def _admitted_artifact_reads(session, run):
    from pdos_next.agent.session.models import AgentToolCall

    from .primitive_facades import FACADE_TARGETS, facade_tools_for, resolve_call_target

    admitted = {
        (str(raw["artifact_id"]), int(raw["expected_revision"]))
        for raw in [
            *run.read_sources,
            *run.versions.get("project_current_context", {}).get("source_proof", []),
        ]
        if isinstance(raw, dict) and "artifact_id" in raw and "expected_revision" in raw
    }
    target_reads = ("assistant.search", "assistant.materials.read", "evidence.search")
    queried = (*target_reads, *facade_tools_for(target_reads))
    for call in session.scalars(
        select(AgentToolCall).where(
            AgentToolCall.run_id == run.id,
            AgentToolCall.state == "completed",
            AgentToolCall.tool.in_(queried),
        )
    ):
        tool = call.tool
        if tool in FACADE_TARGETS:
            try:
                tool, _ = resolve_call_target(session, call)
            except DomainError:
                continue
        if tool not in target_reads:
            continue
        result = call.result
        for item in (result or {}).get("items", []):
            if not isinstance(item, dict):
                continue
            if tool == "evidence.search" and item.get("artifact_id") and item.get("revision"):
                admitted.add((str(item["artifact_id"]), int(item["revision"])))
            elif (
                item.get("source_type") == "artifact"
                and item.get("source_id")
                and item.get("source_revision")
            ):
                admitted.add((str(item["source_id"]), int(item["source_revision"])))
    return admitted


def _record_work_candidate(owner, session, scope, command, arguments, intent_key, *, op, kind):
    from pdos_next.core.contracts import SourceRead
    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import Context
    from pdos_next.domain.categories.preproject.provenance import source_from_intent
    from pdos_next.domain.projects.work import service as work_service

    from .execution import verify_source

    run = session.scalar(select(AgentRun).where(AgentRun.id == scope.run_id).with_for_update())
    check_run_binding(run, scope)
    if (
        run.project_id is None
        or run.product_id is None
        or str(command.payload.get("project_id")) != str(run.project_id)
    ):
        fail(
            "FORBIDDEN_SCOPE",
            "project_run_mismatch",
            "项目工作候选须属于本次运行的绑定项目。",
            403,
        )
    source = source_from_intent(session, scope, op, intent_key, catalog=owner.catalog)
    verify_source(
        session, scope, run, owner.registry.get(op), arguments, source,
        catalog=owner.catalog, registry=owner.registry, route=owner.route(session, scope),
        prepare_only=True,
    )
    admitted = _admitted_artifact_reads(session, run)
    # work_service.inputs takes SELECT FOR KEY SHARE (lock=True), which PostgreSQL forbids
    # inside a READ ONLY snapshot; run it in a rolled-back savepoint like generic_candidates.
    human_ctx = Context(
        run.tenant_id, run.requester_id, run.requester_id, category_id=run.category_id
    )
    with tenant_session(
        owner.engine,
        run.tenant_id,
        actor_id=run.requester_id,
        requester_id=run.requester_id,
        category_id=run.category_id,
    ) as human_session:
        nested = human_session.begin_nested()
        try:
            checked = work_service.inputs(human_session, human_ctx, run.product_id, command)
        finally:
            nested.rollback()
            human_session.rollback()
    required_reads = [SourceRead.model_validate(r) for r in checked["required_source_read_set"]]
    if any((str(r.artifact_id), r.expected_revision) not in admitted for r in required_reads):
        fail(
            "MISSING_REQUIRED_EVIDENCE",
            "source_read_not_bound",
            "项目工作候选引用的资料尚未绑定在本次运行中。",
        )
    command.source_read_set = required_reads
    command.payload = checked["payload"]
    return _record(
        session, scope, run, command, intent_key, uuid5(command.command_id, op),
        kind=kind,
    )


def record_status_update(owner, session, scope, command, arguments, intent_key):
    return _record_work_candidate(
        owner, session, scope, command, arguments, intent_key, op=STATUS_OP, kind=STATUS_KIND
    )


def record_task_create(owner, session, scope, command, arguments, intent_key):
    return _record_work_candidate(
        owner,
        session,
        scope,
        command,
        arguments,
        intent_key,
        op=TASK_CREATE_OP,
        kind=TASK_CREATE_KIND,
    )


def _record(session, scope, run, command, intent_key, identity, **proof):
    previous = session.scalar(
        select(AgentEvent).where(
            AgentEvent.tenant_id == scope.tenant_id,
            AgentEvent.run_id == run.id,
            AgentEvent.body["type"].astext == "domain_candidate",
            AgentEvent.body["intent_key"].astext == intent_key,
        )
    )
    frozen = command.model_dump(mode="json")
    if previous is not None:
        if previous.body["command"] != frozen:
            fail("DUPLICATE_INTENT_CONFLICT", "candidate_command_changed", "原候选命令已变化。")
        return previous.id
    session.add(
        AgentEvent(
            id=identity,
            tenant_id=scope.tenant_id,
            run_id=run.id,
            sequence=session.scalar(
                select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
                    AgentEvent.run_id == run.id,
                )
            )
            + 1,
            body={
                "type": "domain_candidate",
                "intent_key": intent_key,
                "cancel_epoch": run.cancel_epoch,
                "command": frozen,
                **proof,
            },
        )
    )
    session.flush()
    return identity


def _g0_bound(event, run):
    try:
        command = Command.model_validate(event.body["command"])
        payload = PAYLOADS[G0_SUBMIT].model_validate(command.payload)
        if (command.operation == G0_SUBMIT and run.proposal_id == payload.proposal_id
                and command.expected_revision == payload.expected_revision
                and command.category_id == run.category_id and command.product_id is None
                and run.product_id is None and payload.confirmation_token is None
                and event.id == uuid5(command.command_id, G0_SUBMIT)
                and event.body["intent_key"] == command.idempotency_key):
            return command
    except (KeyError, TypeError, ValueError, ValidationError):
        pass
    return None


def _status_bound(event, run):
    try:
        command = Command.model_validate(event.body["command"])
        payload = PAYLOADS[STATUS_OP].model_validate(command.payload)
        if (
            command.operation == STATUS_OP
            and run.project_id is not None
            and run.product_id is not None
            and payload.project_id == run.project_id
            and command.category_id == run.category_id
            and command.product_id == run.product_id
            and payload.confirmation_token is None
            and event.id == uuid5(command.command_id, STATUS_OP)
            and event.body["intent_key"] == command.idempotency_key
        ):
            return command
    except (KeyError, TypeError, ValueError, ValidationError):
        pass
    return None


def _task_create_bound(event, run):
    try:
        command = Command.model_validate(event.body["command"])
        payload = PAYLOADS[TASK_CREATE_OP].model_validate(command.payload)
        if (
            command.operation == TASK_CREATE_OP
            and run.project_id is not None
            and run.product_id is not None
            and payload.project_id == run.project_id
            and command.category_id == run.category_id
            and command.product_id == run.product_id
            and event.id == uuid5(command.command_id, TASK_CREATE_OP)
            and event.body["intent_key"] == command.idempotency_key
        ):
            return command
    except (KeyError, TypeError, ValueError, ValidationError):
        pass
    return None


def g0_submission_event(session, ctx, command, payload):
    """Resolve the server-issued Agent intent; ordinary manual commands have no candidate."""
    if not command.idempotency_key.startswith("agent:"):
        return None
    event = session.get(AgentEvent, uuid5(command.command_id, G0_SUBMIT))
    if (event is None or event.tenant_id != ctx.tenant_id
            or event.body.get("type") != "domain_candidate" or event.body.get("kind") != G0_KIND):
        fail("FORBIDDEN_SCOPE", "candidate_binding_invalid", "未找到原 G0 提交候选。", 403)
    run = session.get(AgentRun, event.run_id, with_for_update=True)
    if (run is None or run.tenant_id != ctx.tenant_id or run.requester_id != ctx.requester_id
            or run.category_id != ctx.category_id):
        fail("FORBIDDEN_SCOPE", "candidate_binding_invalid", "G0 提交候选不在本人范围。", 403)
    frozen = _g0_bound(event, run)
    if (frozen is None or frozen.model_dump(exclude={"payload"})
            != command.model_dump(exclude={"payload"})
            or PAYLOADS[G0_SUBMIT].model_validate(frozen.payload)
            != payload.model_copy(update={"confirmation_token": None})):
        fail("FORBIDDEN_SCOPE", "candidate_binding_invalid", "G0 提交内容与原候选不一致。", 403)
    if (run.reverted_at or run.state == "cancelled"
            or run.cancel_epoch != event.body["cancel_epoch"]):
        fail("CANCELLED_RUN", "candidate_run_cancelled", "原 G0 提交候选已撤回或取消。")
    return event.id


def _bound(event, candidate, run):
    try:
        command = Command.model_validate(event.body["command"])
        payload = PAYLOADS[command.operation].model_validate(command.payload)
        if (
            command.operation not in CONTENT_OPERATIONS
            or command.category_id != run.category_id
            or command.product_id != run.product_id
            or candidate is None
            or candidate.run_id != run.id
            or candidate.category_id != run.category_id
            or candidate.requester_id != run.requester_id
            or candidate.operation != command.operation
            or candidate.candidate_digest != payload.candidate_digest
            or payload.prepared_by_run_id != run.id
            or candidate.payload != content(payload)
        ):
            return None
        return command
    except (KeyError, TypeError, ValueError, ValidationError):
        return None


def _snapshot_bound(event, run):
    from pdos_next.agent.subtasks.snapshot_command import OPERATION, SnapshotRegister

    try:
        command = Command.model_validate(event.body["command"])
        payload = SnapshotRegister.model_validate(command.payload)
        if (
            command.operation == OPERATION
            and event.run_id == run.id
            and command.category_id == run.category_id
            and command.product_id == run.product_id
            and payload.prepared_event_id == event.id
            and payload.confirmation_token is None
        ):
            return command
    except (ValidationError, KeyError, TypeError, ValueError):
        pass
    return None


def _pending_visible(session, ctx, run, command, event):
    if run.proposal_id is not None:
        row = proposal(session, ctx, run.proposal_id)
        if command.operation == G0_SUBMIT and (
            row.owner_id != ctx.requester_id or row.revision != command.expected_revision
            or row.status not in {"draft", "returned"}
        ):
            fail("VERSION_CONFLICT", "proposal_revision_moved", "原提案不可按此候选提交。")
    for reference in command.source_read_set:
        source_for(session, ctx, run.product_id, reference.artifact_id, reference.expected_revision)
    if command.operation == "research.snapshot.register":
        from pdos_next.agent.subtasks.snapshot_command import _proof, _verify_candidate_source

        if run.state not in {"queued", "running", "waiting_input", "completed", "partial"}:
            raise DomainError("SOURCE_UNAVAILABLE", "原运行当前不能采用快照候选。")
        _verify_candidate_source(session, run, event)
        proof = _proof(
            session,
            run,
            UUID(command.payload["snapshot_id"]),
            read_call_id=UUID(event.body["read_call_id"]),
        )
        if proof.snapshot_digest != event.body["snapshot_digest"]:
            raise DomainError("SOURCE_UNAVAILABLE", "原研究快照内容已变化。")
        return {
            "title": proof.snapshot.title,
            "url": proof.snapshot.final_url,
            "visibility": proof.visibility,
            "retrieved_at": proof.snapshot.retrieved_at.isoformat(),
        }
    elif command.operation == "platform.link.create":
        from pdos_next.domain.categories.products.platforms import target

        variant = command.payload.get("variant_id")
        target(session, ctx, run.product_id, UUID(variant) if variant else None)
    elif command.operation == "product.definition.item.patch":
        from pdos_next.domain.categories.products.models import DefinitionRevision

        row = session.get(DefinitionRevision, UUID(command.payload["definition_id"]))
        if row is None or row.category_id != ctx.category_id or row.product_id != run.product_id:
            fail("NOT_FOUND", "definition_not_found", "定义不存在或不可读。", 404)
    elif command.operation == STATUS_OP:
        from .project_scope import require_project

        project = require_project(session, ctx, run.project_id, run.product_id)
        if project.owner_id != ctx.requester_id:
            fail(
                "NAMED_DECISION_REQUIRED",
                "owner_only",
                "具名项目周报由项目负责人本人发布。",
                403,
            )
        return {"title": command.payload["fact_summary"][:80]}
    elif command.operation == TASK_CREATE_OP:
        from .project_scope import require_project

        require_project(session, ctx, run.project_id, run.product_id)
        return {"title": command.payload["title"][:80]}


def read(session, ctx, run, *, after=0, page_size=50):
    """One ordinary read snapshot. Reading never previews, writes, or resumes inference."""
    require_access(session, ctx, run.product_id)
    if run.requester_id != ctx.requester_id or run.category_id != ctx.category_id:
        fail("FORBIDDEN_SCOPE", "candidate_run_mismatch", "候选不在本人当前运行范围。", 403)
    rows = list(
        session.scalars(
            select(AgentEvent)
            .where(
                AgentEvent.tenant_id == ctx.tenant_id,
                AgentEvent.run_id == run.id,
                AgentEvent.sequence > after,
                AgentEvent.body["type"].astext.in_([
                    "domain_candidate", "snapshot_candidate", "verification_candidate",
                ]),
            )
            .order_by(AgentEvent.sequence)
            .limit(page_size + 1)
        )
    )
    page = rows[:page_size]
    return {
        "run_id": str(run.id),
        "items": project_rows(session, ctx, run, page),
        "next_cursor": page[-1].sequence if len(rows) > page_size else None,
    }


def project_rows(session, ctx, run, page, *, preloaded=None, superseding=True):
    """Share native current-state/receipt checks with readonly work-state metadata.

    ``superseding=False`` is for the superseding check itself, which asks whether one later
    card can still be decided.
    """
    require_access(session, ctx, run.product_id)
    if run.requester_id != ctx.requester_id or run.category_id != ctx.category_id:
        fail("FORBIDDEN_SCOPE", "candidate_run_mismatch", "候选不在本人当前运行范围。", 403)
    if any(event.tenant_id != run.tenant_id or event.run_id != run.id
           or event.body.get("type") not in {
               "domain_candidate", "snapshot_candidate", "verification_candidate",
           } for event in page):
        fail("FORBIDDEN_SCOPE", "candidate_run_mismatch", "候选不在本人当前运行范围。", 403)
    identities = [
        UUID(event.body["candidate_id"])
        for event in page
        if event.body["type"] == "domain_candidate"
        and event.body.get("kind")
        not in {
            "work_followup",
            G0_KIND,
            STATUS_KIND,
            TASK_CREATE_KIND,
            INTAKE_KIND,
            GENERIC_KIND,
        }
    ]
    if preloaded is not None:
        all_candidates = preloaded.get("candidates", {})
        candidates = {
            cid: row
            for cid in identities
            if (row := all_candidates.get(cid)) is not None and row.run_id == run.id
        }
    elif identities:
        candidates = {
            row.id: row
            for row in session.scalars(
                select(PreparedCandidate).where(
                    PreparedCandidate.tenant_id == ctx.tenant_id,
                    PreparedCandidate.run_id == run.id,
                    PreparedCandidate.id.in_(identities),
                )
            )
        }
    else:
        candidates = {}
    commands = {
        event.id: (
            _snapshot_bound(event, run)
            if event.body["type"] == "snapshot_candidate"
            else _g0_bound(event, run)
            if event.body.get("kind") == G0_KIND
            else _status_bound(event, run)
            if event.body.get("kind") == STATUS_KIND
            else _task_create_bound(event, run)
            if event.body.get("kind") == TASK_CREATE_KIND
            else _bound(event, candidates.get(UUID(event.body["candidate_id"])), run)
        )
        for event in page if event.body["type"] != "verification_candidate"
        and event.body.get("kind") not in {"work_followup", INTAKE_KIND, GENERIC_KIND}
    }
    generic_keys = [
        event.body.get("command", {}).get("idempotency_key")
        for event in page
        if event.body.get("kind") == GENERIC_KIND
        and isinstance(event.body.get("command"), dict)
        and isinstance(event.body["command"].get("idempotency_key"), str)
    ]
    all_keys = [*(cmd.idempotency_key for cmd in commands.values() if cmd), *generic_keys]
    if preloaded is not None:
        all_request_keys = preloaded.get("keys", {})
        all_receipts = preloaded.get("receipts", {})
        keys = {
            k: row
            for k in all_keys
            if (row := all_request_keys.get(k)) is not None
        }
        receipts = {
            key.receipt_id: row
            for key in keys.values()
            if (row := all_receipts.get(key.receipt_id)) is not None
        }
    elif all_keys:
        keys = {
            row.key: row
            for row in session.scalars(
                select(RequestKey).where(
                    RequestKey.tenant_id == ctx.tenant_id,
                    RequestKey.actor_id == ctx.actor_id,
                    RequestKey.key.in_(all_keys),
                )
            )
        }
        receipt_ids = [key.receipt_id for key in keys.values()]
        receipts = (
            {
                row.id: row
                for row in session.scalars(
                    select(Receipt).where(
                        Receipt.tenant_id == ctx.tenant_id,
                        Receipt.id.in_(receipt_ids),
                    )
                )
            }
            if receipt_ids
            else {}
        )
    else:
        keys = {}
        receipts = {}
    items = []
    for event in page:
        if event.body.get("kind") == "work_followup":
            from pdos_next.agent.enterprise_search.work_followup_candidates import item as work_item

            items.append(work_item(session, ctx, run, event))
            continue
        if event.body.get("kind") == INTAKE_KIND:
            from .intake_candidates import item as intake_item

            items.append(intake_item(session, ctx, run, event))
            continue
        if event.body.get("kind") == GENERIC_KIND:
            from .generic_candidates import item as generic_item

            items.append(generic_item(session, ctx, run, event, keys=keys, receipts=receipts))
            continue
        if event.body["type"] == "verification_candidate":
            from pdos_next.agent.enterprise_search.verification_candidate_views import (
                item as view_item,
            )

            items.append(view_item(session, ctx, run, event))
            continue
        command = commands[event.id]
        item = {
            **(
                {"kind": event.body["kind"]}
                if event.body.get("kind") in {STATUS_KIND, TASK_CREATE_KIND}
                else {}
            ),
            "event_id": str(event.id),
            "sequence": event.sequence,
            "operation": command.operation if command else None,
            "command_id": str(command.command_id) if command else None,
            "idempotency_key": command.idempotency_key if command else None,
            "state": "unavailable",
            "command": None,
            "receipt": None,
        }
        if command:
            key = keys.get(command.idempotency_key)
            receipt = receipts.get(key.receipt_id) if key else None
            if receipt is None and command.operation in {
                "proposal.create",
                "proposal.item.patch",
                "category.knowledge.add",
                "category.knowledge.withdraw",
                "category.parameter.publish",
            }:
                from pdos_next.domain.categories.preproject.material_candidate_edits import (
                    saved_receipt_id,
                )

                saved_id = saved_receipt_id(session, UUID(event.body["candidate_id"]))
                receipt = session.get(Receipt, saved_id) if saved_id else None
            if receipt and (
                receipt.requester_id == ctx.requester_id
                and receipt.category_id == run.category_id
                and receipt.product_id == run.product_id
                and receipt.operation == command.operation
                and (
                    receipt.result.get("g0_candidate_event_id") == str(event.id)
                    and str(receipt.subject_id) == command.payload["proposal_id"]
                    if command.operation == G0_SUBMIT
                    else receipt.subject_type == "project_status_update"
                    and receipt.result.get("project_id") == command.payload["project_id"]
                    if command.operation == STATUS_OP
                    else receipt.subject_type == "work_task"
                    if command.operation == TASK_CREATE_OP
                    else receipt.agent_run_id == run.id
                )
                and (
                    command.operation != "research.snapshot.register"
                    or receipt.subject_type == "public_web_snapshot"
                    and str(receipt.subject_id) == command.payload["snapshot_id"]
                )
            ):
                item.update(state="adopted", receipt=receipt_view(receipt))
                material_kind = (
                    "parameter"
                    if command.operation == "category.parameter.publish"
                    else command.payload.get("kind")
                    if command.operation == "category.knowledge.add"
                    else None
                )
                if material_kind in {"competitor", "voice", "parameter"}:
                    item["material_binding"] = {
                        "kind": material_kind,
                        "digest": command.payload["candidate_digest"],
                        "target": command.payload.get("parameter_id")
                        or (command.payload.get("supersedes") or {}).get("lineage_id")
                        or f"new:{material_kind}",
                    }
            elif key is not None:
                pass  # A hidden/changed receipt never becomes a fresh write opportunity.
            elif (
                run.reverted_at
                or run.state == "cancelled"
                or event.body["cancel_epoch"] != run.cancel_epoch
            ):
                item["state"] = "cancelled"
            else:
                try:
                    summary = _pending_visible(session, ctx, run, command, event)
                    item.update(state="pending", command=command.model_dump(mode="json"))
                    if summary is not None:
                        item["summary"] = summary
                except DomainError:
                    pass
        items.append(item)
    return _superseded(session, ctx, run, page, items, preloaded) if superseding else items


def check_confirmed(session, ctx, command):
    """The command bus's one question on preview and execute: does a confirmed card still hold?

    P149 / D712: an intake or generic candidate must still match its run. P290: a card a later
    run prepared again can no longer be confirmed.
    """
    from . import generic_candidates, intake_candidates, superseding

    intake_candidates.check_command(session, ctx, command)
    generic_candidates.check_command(session, ctx, command)
    superseding.check_command(session, ctx, command)


def _superseded(session, ctx, run, page, items, preloaded):
    """P290 item 4: a card a later run prepared again is closed here, with where to look.

    A caller that reads many runs passes every (event, run) of its window as
    ``preloaded["window"]``; one query then answers for all of them.
    """
    from . import superseding

    waiting = {item["event_id"] for item in items if item.get("state") == "pending"}
    open_events = [event for event in page if str(event.id) in waiting]
    if preloaded is not None and "window" in preloaded:
        if "newest" not in preloaded:
            preloaded["newest"] = superseding.newest(session, ctx, preloaded["window"])
        found = preloaded["newest"]
    else:
        found = superseding.newest(session, ctx, [(event, run) for event in open_events])
    if not found:
        return items
    later = {
        str(event.id): newer
        for event in open_events
        if (newer := superseding.replaced_by(found, event, run)) is not None
    }
    return [
        {
            **item,
            "state": superseding.STATE,
            "command": None,
            "superseded_by_run": str(later[item["event_id"]].id),
        }
        if item["event_id"] in later
        else item
        for item in items
    ]
