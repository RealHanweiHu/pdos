"""Generic durable confirmation candidates for preview-self-sufficient commands (D712).

Batch 1 covers every business T1 command and confirmable T0 command whose handler
previews directly from ``DomainCommands.command`` without a separate ``inputs()``
normalization step. Each event is recorded only after verifying the stored Run,
completed model response and loaded skill; any verification miss keeps the prior
behavior (no unverified candidate ever enters the candidate feed or 要我决定).

Batch 2 adds the high-frequency project work and quality triage commands whose page flow
first runs the owning module's ``inputs()`` step (complete required source reads and the
normalized payload). The candidate runs that same step as the requester before the
dry-run preview and freezes the normalized command, so the card previews exactly like the
page would; a refusal there is returned to the model like any other domain refusal.

Adopted candidates resolve by RequestKey -> Receipt in the shared projection, and
both preview and execution re-verify that a submitted candidate belongs to an active
(non-cancelled, non-reverted) Run and has not been altered apart from its token.
"""

from copy import deepcopy
from uuid import UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import func, select

from pdos_next.agent.governance import policy
from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.model_binding import ModelBinding
from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.core.contracts import PAYLOADS, Command
from pdos_next.core.models import Receipt, RequestKey
from pdos_next.core.service import digest, receipt_view, source_for
from pdos_next.errors import DomainError

from .execution import check_run_binding, scope_for_run, validate_skill_load, verify_source

KIND = "generic"

# Closed allowlist of preview-self-sufficient business write operations (D712 Batch 1)
# with server-authored display labels. Admin-only governance commands (ai.*, mcp.*,
# model.*, embedding.*), T2 named decisions, prepare_only commands (proposal.share)
# and handlers requiring an inputs() normalization step are excluded.
OPERATION_LABELS: dict[str, str] = {
    "scope_note.save": "团队备忘",
    "scope_note.retire": "停用或撤回团队备忘",
    "scope_note.observation.record": "范围观察",
    "evidence.claim.withdraw": "撤回来源事实",
    "evidence.original.withdraw": "撤回原件",
    "evidence.lifecycle.cancel": "取消原件生命周期变更",
    "evidence.lifecycle.protection.record": "登记原件保留保护",
    "evidence.lifecycle.quarantine": "隔离原件",
    "evidence.lifecycle.restore": "恢复原件",
    "evidence.lifecycle.upload.abandon": "放弃未完成上传",
    "product.definition.update": "更新型号定义",
    "product.definition.review": "评审型号定义",
    "product.variant.derive": "派生型号草稿",
    "product.variant.rebase": "型号变体变基",
    "engineering.bom.revise": "修订 BOM",
    "engineering.configuration.create": "建立工程配置",
    "engineering.interface.update": "更新接口合同",
    "build.create": "新建试制 Build",
    "build.start": "启动试制 Build",
    "build.configuration.actual.record": "登记实作配置",
    "build.output.record": "登记试制产出",
    "build.sample.allocate": "分配样件",
    "build.sample.readiness.record": "登记样件就绪",
    "npi.process.revise": "修订工艺路线",
    "npi.tooltrial.create": "登记试模记录",
    "cost.inputs.record": "登记成本输入",
    "supply.snapshot.record": "登记供料快照",
    "work.framework.draft": "起草品类研发流程模板",
    "work.stage.adopt": "采用项目阶段路径",
    "work.stage.milestone.bind": "绑定阶段里程碑任务",
    "work.stage.review.submit": "提交阶段门禁评审",
    "work.task.change.propose": "发起已开始任务变更",
    "work.task.change.decide": "回复任务变更请求",
    "work.plan.apply": "应用项目计划",
    "verification.method.prepare": "准备验证方法",
    # Batch 2 (D712): page flow runs inputs() first; see NORMALIZED_OPERATIONS.
    "work.task.accept": "承接任务",
    # D855: a start the requester states in their own work conversation. A start routed
    # from pasted progress (progress_intake loaded) stays with intake_candidates first.
    "work.task.start": "开始任务",
    "work.task.review": "验收任务成果",
    "work.task.assign": "分派任务",
    "work.task.revise": "修订任务",
    # P253 step 3: work.commitment.accept / .review are no longer offered (internal
    # commitments retired); their commands stay only for existing records.
    "quality.issue.triage": "分拣品质问题",
    # Batch 3 (D787 / D712 ratchet 45 -> 19): remaining 26 T1 commands across families.
    "field.feedback.action.record": "登记现场反馈措施",
    "field.feedback.followup.link": "关联现场反馈后续",
    "field.feedback.locate": "定位现场反馈",
    "work.risk.followup.record": "登记风险跟进",
    "quality.capa.actions.complete": "完成 CAPA 措施",
    "quality.capa.followup.link": "关联 CAPA 后续",
    "quality.capa.observation.record": "登记 CAPA 观察记录",
    "quality.capa.verification.candidate.record": "登记 CAPA 验证候选",
    "quality.issue.containment.record": "登记品质问题围堵",
    "quality.issue.merge": "合并品质问题",
    "test.results.import": "导入测试结果",
    "test.run.plan": "编制测试运行计划",
    "test.run.start": "启动测试运行",
    "verification.schedule.promise": "承诺验证排期",
    "verification.actual_method.prepare": "准备实际验证方法",
    "verification.handoff.accept": "接收验证样件交接",
    "verification.handoff.offer": "发起验证样件交接",
    "verification.handoff.return": "归还验证样件",
    "change.effectivity.record": "登记变更生效",
    "change.implementation.record": "登记变更实施",
    "change.order.prepare": "准备变更单",
    "npi.control_plan.record": "登记控制计划",
    "npi.manufacturing_baseline.record": "登记制造基线",
    "npi.pilot.create": "新建试产 Pilot",
    "npi.pilot.result.record": "登记试产结果",
    "npi.work_instruction.record": "登记作业指导书",
}
OPERATIONS = frozenset(OPERATION_LABELS)
# P253 step 3: internal commitments are retired. Their commands stay in the catalog only for
# existing records and are human-only, so they are neither offered nor owed a candidate.
RETIRED = frozenset({"work.commitment.accept", "work.commitment.review"})

# Normalization modes before rollback-subtransaction dry-run preview (D712 / D787):
# - "payload": inputs(s, ctx, pid, command) -> {payload, required_source_read_set}
# - "reads": inputs(s, ctx, pid, command) -> {required_source_read_set}
# - "command": inputs(s, ctx, pid, command) -> {command, review}
# - "verification_request": inputs(s, ctx, pid, request_id, revision, sample_refs) -> reads
NORMALIZED_OPERATIONS: dict[str, str] = {
    "work.task.accept": "payload",
    "work.task.start": "payload",
    "work.task.review": "payload",
    "work.task.assign": "payload",
    "work.task.revise": "payload",
    "quality.issue.triage": "reads",
    "field.feedback.action.record": "payload",
    "field.feedback.followup.link": "payload",
    "field.feedback.locate": "payload",
    "work.risk.followup.record": "payload",
    "quality.capa.actions.complete": "reads",
    "quality.capa.followup.link": "reads",
    "quality.capa.verification.candidate.record": "reads",
    "quality.issue.containment.record": "reads",
    "quality.issue.merge": "reads",
    "test.results.import": "reads",
    "test.run.plan": "reads",
    "test.run.start": "reads",
    "verification.schedule.promise": "reads",
    "change.effectivity.record": "command",
    "change.implementation.record": "command",
    "change.order.prepare": "command",
    "npi.control_plan.record": "command",
    "npi.manufacturing_baseline.record": "command",
    "npi.pilot.create": "command",
    "npi.pilot.result.record": "command",
    "npi.work_instruction.record": "command",
    "verification.actual_method.prepare": "verification_request",
    "verification.handoff.accept": "verification_request",
    "verification.handoff.offer": "verification_request",
    "verification.handoff.return": "verification_request",
}

# Ratchet cap for business T0/T1 write commands that still lack a durable candidate
# path (D712 / D714 / D787). All 26 remaining T1 operations are now wired, leaving only
# the 19 token-less T0 derived computes and creates.
PENDING_CANDIDATE_LIMIT = 19


def _event_id(command_id):
    return uuid5(UUID(str(command_id)), KIND)


def _deny(reason="binding"):
    raise DomainError(
        "FORBIDDEN_SCOPE",
        "通用候选与本次运行、模型回复或已加载技能无法核对。",
        403,
        detail={"reason_key": f"generic_candidate_{reason}"},
    )


def _label(operation: str) -> str:
    return OPERATION_LABELS.get(operation, "领域候选")


def _title(operation: str, payload: dict, review: dict | None = None) -> str:
    """Server-authored short summary title derived only from verified payload/review."""
    candidates: list[object] = []
    if operation == "scope_note.save":
        body = payload.get("body")
        if isinstance(body, dict):
            candidates.append(body.get("statement"))
    elif operation == "scope_note.observation.record":
        candidates.append(payload.get("statement"))
    elif operation == "npi.tooltrial.create":
        trial = payload.get("trial")
        if isinstance(trial, dict):
            candidates.append(trial.get("purpose"))
    for key in ("title", "name", "statement", "reason"):
        candidates.append(payload.get(key))
    if isinstance(review, dict):
        for key in ("title", "name", "statement", "effect"):
            candidates.append(review.get(key))
    for value in candidates:
        if isinstance(value, str):
            text = " ".join(value.split()).strip()
            if text:
                return text[:100]
    return _label(operation)


def _source(session, scope, run, operation, intent_key, *, catalog):
    """Resolve the completed model call and loaded skill for this intent, or None."""
    try:
        prefix, rid, label, identity, index = intent_key.split(":")
        identity, index = UUID(identity), int(index)
        if (
            prefix != "agent"
            or rid != str(run.id)
            or label != "model"
            or index < 0
            or intent_key != execution_key(run.id, identity, index)
        ):
            return None
        call = session.get(AgentToolCall, identity)
        if call is None or call.tenant_id != run.tenant_id or call.run_id != run.id:
            return None
        binding = ModelBinding.model_validate(call.execution_binding)
    except (ValueError, AttributeError, TypeError, ValidationError):
        return None
    for skill_binding in binding.loaded_skills:
        try:
            skill = catalog.load(
                skill_binding.key,
                scope,
                lambda _, value: policy.skill_enabled(session, scope, value),
            )
        except DomainError:
            continue
        if operation in skill.visible_operations(skill_binding.tool_groups):
            return WriteSource(skill=skill_binding, model_call_id=identity, response_index=index)
    return None


def _model_digest(session, run, source: WriteSource, operation: str, arguments):
    call = session.get(AgentToolCall, source.model_call_id)
    if (
        call is None
        or call.tenant_id != run.tenant_id
        or call.run_id != run.id
        or call.tool != "model"
        or call.state != "completed"
        or call.error_code is not None
    ):
        _deny("model_call")
    binding = ModelBinding.model_validate(call.execution_binding)
    if (
        binding.isolation != "main"
        or binding.cancel_epoch != run.cancel_epoch
        or source.skill not in binding.loaded_skills
    ):
        _deny("model_binding")
    try:
        actual = call.result["calls"][source.response_index]
    except (KeyError, TypeError, IndexError):
        _deny("model_output")
    if actual.get("name") != operation or digest(actual.get("arguments")) != digest(arguments):
        _deny("model_output")
    return digest(call.execution_binding)


def _normalized(session, ctx, module, command: Command) -> Command:
    """Normalize the command via its owning module's inputs() step before dry-run preview."""
    mode = NORMALIZED_OPERATIONS.get(command.operation)
    if mode is None:
        return command
    from pdos_next.core.contracts import SourceRead

    if mode == "verification_request":
        payload = PAYLOADS[command.operation].model_validate(command.payload)
        if hasattr(payload, "samples"):
            sample_refs = tuple(payload.samples)
        elif hasattr(payload, "assessments"):
            sample_refs = tuple(dict.fromkeys(item.sample for item in payload.assessments))
        else:
            cov = (*getattr(payload, "coverage", ()), *getattr(payload, "returned_coverage", ()))
            sample_refs = tuple(
                dict.fromkeys(item.sample for item in cov if hasattr(item, "sample"))
            )
        checked = module.inputs(
            session,
            ctx,
            command.product_id,
            payload.request_id,
            payload.expected_request_revision,
            sample_refs,
        )
        return command.model_copy(
            update={
                "source_read_set": [
                    SourceRead.model_validate(read)
                    for read in checked["required_source_read_set"]
                ]
            }
        )
    checked = module.inputs(session, ctx, command.product_id, command)
    if mode == "command":
        return Command.model_validate(checked["command"])
    update = {
        "source_read_set": [
            SourceRead.model_validate(read) for read in checked["required_source_read_set"]
        ]
    }
    if mode == "payload":
        update["payload"] = checked["payload"]
    return command.model_copy(update=update)


def dry_run_repair_error(operation: str, error: Exception) -> DomainError:
    """D787: Convert a rolled-back dry-run refusal into a structured repair_hint error."""
    from pdos_next.agent.kernel.tool_failures import BY_CATEGORY

    if isinstance(error, ValidationError):
        fields = [
            {
                "path": ".".join(str(part) for part in item["loc"])[:160],
                "type": item["type"],
            }
            for item in error.errors(include_input=False, include_url=False)[:8]
        ]
        hint = {
            "stage": "dry_run_preview",
            "operation": operation,
            "error_code": "VALIDATION_FAILED",
            "action": "fix_arguments",
            "fields": fields,
        }
        return DomainError(
            "VALIDATION_FAILED",
            "候选预检未通过，请按字段提示修正参数后重试。",
            422,
            detail={"fields": fields, "repair_hint": hint},
        )
    if isinstance(error, DomainError):
        detail = dict(error.detail or {})
        if "repair_hint" not in detail:
            detail["repair_hint"] = {
                "stage": "dry_run_preview",
                "operation": operation,
                "error_code": error.code,
                "reason": error.reason,
                "action": BY_CATEGORY.get(error.code, "stop"),
                **(
                    {"fields": detail["fields"]}
                    if isinstance(detail.get("fields"), list)
                    else {}
                ),
            }
        return DomainError(
            error.code,
            error.message,
            error.status,
            detail=detail,
            recovery=error.recovery,
        )
    return DomainError(
        "VALIDATION_FAILED",
        "候选预检未通过，请核对当前对象与参数后重试。",
        422,
        detail={
            "repair_hint": {
                "stage": "dry_run_preview",
                "operation": operation,
                "error_code": "VALIDATION_FAILED",
                "action": "fix_arguments",
            }
        },
    )


def _thread_actor(session, ctx, run, command):
    """P64 / D394: the named actor of a shared-thread card prepared for somebody else."""
    from pdos_next.domain.projects.discussions.thread_candidates import named_actor

    return named_actor(session, ctx, run, command)


def _normalized_as(engine, run, actor, module, command: Command) -> Command:
    """The page's own inputs() step as the person the card is for, rolled back.

    Read-only; the caller still proves every normalized source as the requester, so
    nothing the requester cannot read is frozen into the requester's candidate.
    """
    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import Context

    ctx = Context(run.tenant_id, actor, actor, category_id=run.category_id)
    with tenant_session(
        engine, run.tenant_id, actor_id=actor, requester_id=actor, category_id=run.category_id
    ) as session:
        nested = session.begin_nested()
        try:
            return _normalized(session, ctx, module, command)
        finally:
            nested.rollback()
            session.rollback()


def _shared_thread(session, ctx, run):
    from pdos_next.domain.projects.discussions.thread_candidates import shared_request

    return shared_request(session, ctx, run) is not None


def _dry_run(owner, run, command: Command):
    """Run the domain handler's own preview checks as the requester in a rolled-back UOW.

    Returns ``(command, review)``: the command is the normalized one for Batch 2 operations.
    """
    engine = getattr(owner, "engine", None)
    if engine is None:
        return command, None
    from pdos_next.core.command_handlers import (
        PHASED_MATERIAL_OPERATIONS,
        T1_OPERATIONS,
        handler,
        reviewed_view,
    )
    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import (
        MINIMAL_CURRENT_OPERATIONS,
        Context,
        command_scope,
        prove_sources,
    )

    ctx = Context(
        run.tenant_id, run.requester_id, run.requester_id, category_id=run.category_id
    )
    with tenant_session(
        engine,
        run.tenant_id,
        actor_id=run.requester_id,
        requester_id=run.requester_id,
        category_id=run.category_id,
    ) as session:
        nested = session.begin_nested()
        try:
            module = handler(command.operation)
            if module is None:
                raise DomainError("SOURCE_UNAVAILABLE", "该操作尚未接入预览。")
            if command.operation not in T1_OPERATIONS and not (
                hasattr(module, "supports_confirmation") and module.supports_confirmation(command)
            ):
                raise DomainError("FORBIDDEN_SCOPE", "该操作未开放人工确认预览。", 403)
            try:
                command = _normalized(session, ctx, module, command)
            except DomainError as error:
                actor = _thread_actor(session, ctx, run, command) if error.status == 403 else None
                if actor is None:
                    raise
                # Release what the refused inputs() step locked before the actor's
                # read-only pass opens its own transaction on the same rows.
                nested.rollback()
                nested = session.begin_nested()
                command = _normalized_as(engine, run, actor, module, command)
            payload = PAYLOADS[command.operation].model_validate(command.payload)
            product = command_scope(session, ctx, command)
            prove_sources(session, ctx, product.id, command.source_read_set)
            # Same review branches as core.service.preview_command.
            if (
                command.operation in MINIMAL_CURRENT_OPERATIONS
                or command.operation in PHASED_MATERIAL_OPERATIONS
            ):
                phase = module.prepare_preview(session, ctx, command, product, payload)
                return command, module.preview_prepared(
                    session, ctx, command, product, payload, phase
                )
            try:
                module.validate(session, ctx, command, product, payload)
                return command, reviewed_view(module, session, ctx, command, product, payload)
            except DomainError as error:
                # P64 / D394: in a shared thread 小Pai may prepare a card for somebody
                # else (the assignee accepts, the recipient reviews). Only the named-actor
                # refusal is let through, after normalization and source proof as the
                # requester; the confirmer's own preview checks everything again.
                if not (error.status == 403 and _shared_thread(session, ctx, run)):
                    raise
                return command, None
        except (ValidationError, DomainError) as error:
            raise dry_run_repair_error(command.operation, error) from None
        finally:
            nested.rollback()
            session.rollback()


def record(owner, session, scope, spec, command: Command, arguments, intent_key: str):
    """Persist a durable generic candidate event when run/model/skill checks pass.

    Returns the deterministic event UUID, or None when the operation is outside Batch 1
    or when the caller has no verified model-call provenance (D712: keep prior behavior).
    """
    if (
        spec.name not in OPERATIONS
        or spec.prepare_only
        or spec.tier not in {"T0", "T1"}
        or scope.isolation != "main"
    ):
        return None
    if command.payload.get("confirmation_token") or command.payload.get("approval_token"):
        _deny("preconfirmed")
    run = session.scalar(select(AgentRun).where(AgentRun.id == scope.run_id).with_for_update())
    if run is None:
        return None
    check_run_binding(run, scope)
    source = _source(session, scope, run, spec.name, intent_key, catalog=owner.catalog)
    if source is None:
        return None
    try:
        verify_source(
            session,
            scope,
            run,
            spec,
            arguments,
            source,
            catalog=owner.catalog,
            registry=owner.registry,
            route=owner.route(session, scope),
            prepare_only=True,
        )
        binding_digest = _model_digest(session, run, source, spec.name, arguments)
    except DomainError:
        # D712: if run/model/skill binding cannot be proved, never record an unverified
        # candidate event; leave the tool result without an event_id.
        return None
    if command.category_id != run.category_id or command.product_id != run.product_id:
        _deny("scope")
    if "project_id" in command.payload and command.payload["project_id"] is not None:
        if run.project_id is None or str(command.payload["project_id"]) != str(run.project_id):
            _deny("project_scope")
    normalized, review = _dry_run(owner, run, command)
    if normalized is not command:
        # Batch 2: freeze (and return to the model) the command exactly as the page sends it.
        command.source_read_set = normalized.source_read_set
        command.payload = normalized.payload
    event_id = _event_id(command.command_id)
    frozen = command.model_dump(mode="json")
    previous = session.get(AgentEvent, event_id)
    if previous is not None:
        if (
            previous.tenant_id != run.tenant_id
            or previous.run_id != run.id
            or previous.body.get("type") != "domain_candidate"
            or previous.body.get("kind") != KIND
            or previous.body.get("command") != frozen
        ):
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "原候选命令内容已变化。")
        return previous.id
    label = _label(spec.name)
    title = _title(spec.name, command.payload, review)
    body = {
        "type": "domain_candidate",
        "kind": KIND,
        "version": 1,
        "intent_key": intent_key,
        "cancel_epoch": run.cancel_epoch,
        "command": frozen,
        "arguments": deepcopy(arguments),
        "source": source.model_dump(mode="json"),
        "model_binding_digest": binding_digest,
        "label": label,
        "title": title,
    }
    session.add(
        AgentEvent(
            id=event_id,
            tenant_id=run.tenant_id,
            run_id=run.id,
            sequence=session.scalar(
                select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
                    AgentEvent.run_id == run.id,
                )
            )
            + 1,
            body={**body, "digest": digest(body)},
        )
    )
    session.flush()
    return event_id


def read_bound(session, run, event):
    """Recheck a stored generic candidate event against its run, model output and skill load."""
    body = event.body
    if (
        event.tenant_id != run.tenant_id
        or event.run_id != run.id
        or body.get("type") != "domain_candidate"
        or body.get("kind") != KIND
        or body.get("version") != 1
        or body.get("cancel_epoch") != run.cancel_epoch
        or body.get("digest") != digest({k: v for k, v in body.items() if k != "digest"})
    ):
        _deny("event")
    command = Command.model_validate(body["command"])
    source = WriteSource.model_validate(body["source"])
    validate_skill_load(session, scope_for_run(run), source.skill)
    if (
        command.operation not in OPERATIONS
        or command.category_id != run.category_id
        or command.product_id != run.product_id
        or event.id != _event_id(command.command_id)
        or body["intent_key"]
        != execution_key(run.id, source.model_call_id, source.response_index)
        or command.idempotency_key != body["intent_key"]
        or body["model_binding_digest"]
        != _model_digest(session, run, source, command.operation, body["arguments"])
    ):
        _deny("event")
    if "project_id" in command.payload and command.payload["project_id"] is not None:
        if run.project_id is None or str(command.payload["project_id"]) != str(run.project_id):
            _deny("project_scope")
    payload = PAYLOADS[command.operation].model_validate(command.payload)
    if getattr(payload, "confirmation_token", None) or getattr(payload, "approval_token", None):
        _deny("preconfirmed")
    return command


def item(session, ctx, run, event, *, keys=None, receipts=None):
    """Project one generic candidate event: pending, adopted, cancelled or unavailable."""
    label = event.body.get("label") or _label(event.body.get("command", {}).get("operation", ""))
    title = event.body.get("title") or label
    result = {
        "event_id": str(event.id),
        "sequence": event.sequence,
        "kind": KIND,
        "operation": event.body.get("command", {}).get("operation"),
        "command_id": None,
        "idempotency_key": None,
        "state": "unavailable",
        "command": None,
        "receipt": None,
        "summary": {"title": title, "label": label},
    }
    if (
        run.reverted_at
        or run.state == "cancelled"
        or event.body.get("cancel_epoch") != run.cancel_epoch
    ):
        return {**result, "state": "cancelled"}
    try:
        check_run_binding(run, scope_for_run(run), for_write=False)
        command = read_bound(session, run, event)
    except (DomainError, KeyError, TypeError, ValueError, ValidationError):
        return result
    if keys is not None:
        key = keys.get(command.idempotency_key)
    else:
        key = session.scalar(
            select(RequestKey).where(
                RequestKey.tenant_id == ctx.tenant_id,
                RequestKey.actor_id == ctx.actor_id,
                RequestKey.key == command.idempotency_key,
            )
        )
    receipt = (
        (
            receipts.get(key.receipt_id)
            if receipts is not None
            else session.get(Receipt, key.receipt_id)
        )
        if key
        else None
    )
    if key is not None:
        if (
            receipt is None
            or receipt.command_id != command.command_id
            or receipt.requester_id != ctx.requester_id
            or receipt.category_id != run.category_id
            or receipt.product_id != run.product_id
            or receipt.operation != command.operation
        ):
            return result
        result.update(
            operation=command.operation,
            command_id=str(command.command_id),
            idempotency_key=command.idempotency_key,
            state="adopted",
            receipt=receipt_view(receipt),
        )
        return result
    other = _confirmed_by_other(session, ctx, run, command)
    if other is not None:
        result.update(
            operation=command.operation,
            command_id=str(command.command_id),
            idempotency_key=command.idempotency_key,
            state="adopted",
            receipt=receipt_view(other),
            confirmed_by=str(other.requester_id),
        )
        return result
    try:
        for reference in command.source_read_set:
            source_for(
                session, ctx, run.product_id, reference.artifact_id, reference.expected_revision
            )
    except DomainError:
        return result
    result.update(
        operation=command.operation,
        command_id=str(command.command_id),
        idempotency_key=command.idempotency_key,
        state="pending",
        command=command.model_dump(mode="json"),
    )
    return result


def _confirmed_by_other(session, ctx, run, command):
    """P64: another thread member's receipt of this exact frozen command (read under RLS)."""
    receipt = session.scalar(
        select(Receipt)
        .where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.command_id == command.command_id,
            Receipt.operation == command.operation,
            Receipt.requester_id != run.requester_id,
        )
        .order_by(Receipt.created_at)
        .limit(1)
    )
    if (
        receipt is None
        or receipt.category_id != run.category_id
        or receipt.product_id != run.product_id
    ):
        return None
    return receipt


def check_command(session, ctx, command: Command):
    """Common preview/execute guard: a submitted generic candidate must still hold."""
    if (
        ctx.agent_run_id
        or command.operation not in OPERATIONS
        or not command.idempotency_key.startswith("agent:")
    ):
        return
    event = session.get(AgentEvent, _event_id(command.command_id))
    if (
        event is None
        or event.tenant_id != ctx.tenant_id
        or event.body.get("type") != "domain_candidate"
        or event.body.get("kind") != KIND
    ):
        return
    run = session.get(AgentRun, event.run_id, with_for_update=True)
    if run is None or run.tenant_id != ctx.tenant_id or run.category_id != ctx.category_id:
        _deny("requester")
    if run.requester_id != ctx.requester_id:
        # P64 / D394: a candidate prepared in a shared thread may be confirmed by another
        # human there who still reads the thread and every source the run read; the
        # command below is then checked as the confirmer's own. Personal runs stay own.
        from pdos_next.domain.projects.discussions.thread_candidates import (
            may_confirm_for_requester,
        )

        if not may_confirm_for_requester(session, ctx, run):
            _deny("requester")
    if (
        run.reverted_at
        or run.state == "cancelled"
        or event.body.get("cancel_epoch") != run.cancel_epoch
    ):
        raise DomainError("CANCELLED_RUN", "原候选所在的运行已取消或撤回。")
    frozen = read_bound(session, run, event)

    def comparable(value: Command):
        data = value.model_dump(mode="json")
        data["payload"] = {
            k: v
            for k, v in data["payload"].items()
            if k not in {"confirmation_token", "approval_token"}
        }
        return data

    if comparable(frozen) != comparable(command):
        _deny("command_changed")
