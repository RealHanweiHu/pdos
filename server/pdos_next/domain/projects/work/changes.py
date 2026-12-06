"""A fixed owner proposal, assignee consent, then the owner's ordinary domain command."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import aliased

from pdos_next.core.service import digest
from pdos_next.core.source_current import direct_source_basis
from pdos_next.domain.categories.preproject.access import human, member
from pdos_next.errors import DomainError

from . import owner
from .change_models import WorkChange
from .change_schemas import PROPOSE
from .rules import require, semantic
from .schemas import PAYLOADS

category_lifecycle_fence = True


def pending_reference(s, tenant, project, task, revision):
    decision = aliased(WorkChange)
    return s.scalar(
        select(WorkChange.id)
        .where(
            WorkChange.tenant_id == tenant,
            WorkChange.project_id == project,
            WorkChange.operation == PROPOSE,
            WorkChange.body["tasks"].contains([{"id": str(task), "revision": revision}]),
            ~select(decision.id)
            .where(
                decision.tenant_id == tenant,
                decision.request_id == WorkChange.id,
                decision.body["decision"].astext.in_(["returned", "withdrawn"]),
            )
            .exists(),
        )
        .limit(1)
    )


def proposal(s, ctx, project, identity):
    row = s.get(WorkChange, identity)
    require(
        row is not None
        and row.tenant_id == ctx.tenant_id
        and row.project_id == project.id
        and row.operation == PROPOSE,
        "变更请求不存在或不可读。",
        "FORBIDDEN_SCOPE",
        403,
    )
    return row


def decisions(s, row):
    return list(
        s.scalars(
            select(WorkChange)
            .where(
                WorkChange.tenant_id == row.tenant_id,
                WorkChange.request_id == row.id,
            )
            .order_by(WorkChange.revision)
        )
    )


def change_payload(operation, change):
    value = PAYLOADS[operation].model_validate(change)
    require(
        value.change_request is None and value.confirmation_token is None,
        "提议中请使用原始变更内容。",
        "VALIDATION_FAILED",
        422,
    )
    require(
        operation == "work.task.assign" or value.action == "merge",
        "此确认流程适用于已开始任务的改派或合并。",
        "VALIDATION_FAILED",
        422,
    )
    return value


def fixed_tasks(s, ctx, project, operation, payload, *, lock=True):
    refs = (payload.task, *getattr(payload, "merge_from", ()))
    result = []
    for ref in sorted(refs, key=lambda ref: str(ref.id)):
        row, snapshot, _ = owner.task(
            s, ctx, project.product_id, ref.id, revision=ref.revision, lock=lock
        )
        require(row.project_id == project.id, "变更任务须属于当前项目。", "FORBIDDEN_SCOPE", 403)
        require(
            snapshot.state in {"proposed", "assigned", "accepted", "in_progress"},
            "已提交、已完成和已取消的任务保留原记录。",
        )
        owner.sources_current(s, ctx, project.product_id, row.source_basis)
        result.append(
            {
                "id": str(row.task_id),
                "revision": row.revision,
                "version_id": str(row.id),
                "body_sha256": row.body_sha256,
                "title": snapshot.title,
                "state": snapshot.state,
                "assignee_id": str(snapshot.assignee_id) if snapshot.assignee_id else None,
            }
        )
    if operation == "work.task.assign":
        for identity in {payload.assignee_id, payload.recipient_id}:
            require(
                member(s, ctx, identity, lock=lock).can_write,
                "新办理人须有当前品类写入权限。",
                "FORBIDDEN_SCOPE",
                403,
            )
    return result


def current_material(s, ctx, project, row, *, lock=True):
    require(
        row.body["owner_id"] == str(project.owner_id)
        and row.body["plan_id"]
        == (str(project.current_plan_id) if project.current_plan_id else None),
        "项目负责人或适用计划已变化，请重新提出变更。",
        "VERSION_CONFLICT",
    )
    value = change_payload(row.body["operation"], row.body["change"])
    from pdos_next.core.contracts import SourceRead
    from pdos_next.core.service import require_access

    direct_source_basis(
        s,
        ctx,
        require_access(s, ctx, project.product_id),
        value.sources,
        [SourceRead.model_validate(item) for item in row.body["reads"]],
    )
    require(
        fixed_tasks(s, ctx, project, row.body["operation"], value, lock=lock) == row.body["tasks"],
        "任务版本或范围已变化，请重新核对。",
        "VERSION_CONFLICT",
    )
    for identity in row.body["required_actors"]:
        require(
            member(s, ctx, UUID(identity), lock=lock).can_write,
            "执行人的当前办理权限已变化。",
            "FORBIDDEN_SCOPE",
            403,
        )
    return value


def state(s, row):
    history = decisions(s, row)
    if any(item.body["decision"] in {"returned", "withdrawn"} for item in history):
        return history[-1].body["decision"], history
    accepted = {str(item.actor_id) for item in history if item.body["decision"] == "accepted"}
    return ("ready" if set(row.body["required_actors"]) <= accepted else "pending"), history


def authorize(s, ctx, project, command, payload):
    ref = getattr(payload, "change_request", None)
    if ref is None:
        return False
    human(s, ctx)
    require(
        ctx.requester_id == project.owner_id,
        "执行人确认后由项目负责人应用变更。",
        "FORBIDDEN_SCOPE",
        403,
    )
    row = proposal(s, ctx, project, ref.id)
    require(ref.revision == row.revision, "变更请求版本已变化。", "VERSION_CONFLICT")
    status, _ = state(s, row)
    require(status == "ready", "尚缺受影响执行人的当前版确认。", "CONFIRMATION_REQUIRED")
    declaration = semantic(payload)
    declaration.pop("change_request", None)
    if getattr(payload, "superseded_by", None) is not None:
        parent = s.info.get(("work-merge-parent", payload.superseded_by.id))
        require(
            parent is not None
            and parent.get("change_request") == ref
            and (payload.task.id, payload.task.revision) in parent["sources"],
            "来源取消须与已确认的合并在同一事务完成。",
            "FORBIDDEN_SCOPE",
            403,
        )
    else:
        current_material(s, ctx, project, row)
        require(
            [item.model_dump(mode="json") for item in payload.sources]
            == row.body["change"]["sources"],
            "请核对提议中的原件引用。",
            "SOURCE_STALE",
        )
        require(
            command.operation == row.body["operation"]
            and declaration == row.body["change"]
            and [item.model_dump(mode="json") for item in command.source_read_set]
            == row.body["reads"],
            "应用内容或来源与执行人核对的提议不一致。",
            "VERSION_CONFLICT",
        )
    return True


@dataclass
class Validated:
    project: object
    review: dict
    request: object = None
    confirmation_id: object = None


def validate(s, ctx, command, product, payload):
    human(s, ctx)
    project = owner.project(s, ctx, product.id, payload.project_id, lock=True)
    require(command.expected_revision == product.revision, "型号范围已变化。", "VERSION_CONFLICT")
    if command.operation == PROPOSE:
        require(
            ctx.requester_id == project.owner_id,
            "由项目负责人提出改派或合并内容。",
            "FORBIDDEN_SCOPE",
            403,
        )
        value = change_payload(payload.operation, payload.change)
        require(
            value.project_id == project.id and value.sources == payload.sources,
            "提议须固定同一项目及原件来源。",
            "VALIDATION_FAILED",
            422,
        )
        direct_source_basis(s, ctx, product, payload.sources, command.source_read_set)
        tasks = fixed_tasks(s, ctx, project, payload.operation, value)
        actors = sorted(
            {item["assignee_id"] for item in tasks if item["state"] in {"accepted", "in_progress"}}
        )
        require(bool(actors), "未承接任务可直接使用现有一次确认。", "INVALID_STATE")
        for identity in actors:
            require(
                member(s, ctx, UUID(identity)).can_write,
                "须由当前可办理的执行人确认。",
                "FORBIDDEN_SCOPE",
                403,
            )
        review = {
            "declaration": semantic(payload),
            "owner_id": str(project.owner_id),
            "plan_id": str(project.current_plan_id) if project.current_plan_id else None,
            "operation": payload.operation,
            "change": semantic(value),
            "tasks": tasks,
            "required_actors": actors,
            "reads": [item.model_dump(mode="json") for item in command.source_read_set],
        }
        return Validated(project, review)
    row = proposal(s, ctx, project, payload.request.id)
    status, history = state(s, row)
    require(
        payload.request.revision == 1 and payload.expected_change_revision == 1 + len(history),
        "确认记录已变化，请刷新。",
        "VERSION_CONFLICT",
    )
    require(status in {"pending", "ready"}, "此请求已经退回或撤回。", "INVALID_STATE")
    if payload.decision == "withdrawn":
        require(ctx.requester_id == project.owner_id, "由提议负责人撤回。", "FORBIDDEN_SCOPE", 403)
        require(not applied(s, row), "变更已经应用，请提出新的变更。", "INVALID_STATE")
    else:
        require(
            str(ctx.requester_id) in row.body["required_actors"],
            "须由受影响的执行人本人确认。",
            "FORBIDDEN_SCOPE",
            403,
        )
        require(
            all(item.actor_id != ctx.actor_id for item in history),
            "本人已经办理，请读取原回执。",
            "VERSION_CONFLICT",
        )
        current_material(s, ctx, project, row)
        require(
            [item.model_dump(mode="json") for item in payload.sources]
            == row.body["change"]["sources"],
            "请核对提议中的原件引用。",
            "SOURCE_STALE",
        )
        require(
            [item.model_dump(mode="json") for item in command.source_read_set] == row.body["reads"],
            "请核对提议固定的全部来源版本。",
            "SOURCE_STALE",
        )
        direct_source_basis(s, ctx, product, payload.sources, command.source_read_set)
    return Validated(
        project,
        {
            "declaration": semantic(payload),
            "decision": payload.decision,
            "request_digest": digest(row.body),
            "request": row.body,
        },
        row,
    )


def confirmation_subject(s, ctx, command, product, payload):
    return "product", product


def preview_view(s, ctx, command, product, payload):
    return validate(s, ctx, command, product, payload).review


def apply_validated(s, ctx, command, product, payload, value):
    row = WorkChange(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=value.project.id,
        request_id=value.request.id if value.request else None,
        revision=payload.expected_change_revision + 1 if value.request else 1,
        operation=command.operation,
        actor_id=ctx.actor_id,
        body=value.review,
        command={
            **command.model_dump(mode="json", exclude={"idempotency_key"}),
            "payload": semantic(payload),
        },
        confirmation_id=value.confirmation_id,
        receipt_id=uuid4(),
    )
    row.prepared_receipt_id = row.receipt_id
    row.action_result = {
        "project_id": str(value.project.id),
        "request_id": str(row.request_id or row.id),
    }
    s.add(row)
    return row, "work_task_change", value.project.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    from pdos_next.domain.my_work.notifications import service as notifications

    root = subject if command.operation == PROPOSE else s.get(WorkChange, subject.request_id)
    people = (
        root.body["required_actors"] if command.operation == PROPOSE else [root.body["owner_id"]]
    )
    for identity in people:
        notifications.emit(
            s,
            ctx,
            UUID(identity),
            "decide",
            "task.revised",
            project_id=root.project_id,
            kind="work_task",
            subject_id=UUID(root.body["change"]["task"]["id"]),
            latest={"change_request_id": str(root.id), "change_state": subject.status},
        )


def applied(s, row):
    from .models import WorkTaskVersion

    return s.scalar(
        select(WorkTaskVersion.receipt_id)
        .where(
            WorkTaskVersion.tenant_id == row.tenant_id,
            WorkTaskVersion.project_id == row.project_id,
            WorkTaskVersion.task_id == UUID(row.body["change"]["task"]["id"]),
            WorkTaskVersion.command["envelope"]["payload"]["change_request"]["id"].astext
            == str(row.id),
            WorkTaskVersion.command["envelope"]["operation"].astext == row.body["operation"],
        )
        .limit(1)
    )


def auto_apply_ready(engine, ctx, data, result):
    """P241: when all assignees accept a task change, auto-apply it as the owner."""
    from uuid import uuid5

    from pdos_next.core.contracts import Command, SourceRead
    from pdos_next.core.database import category_transaction, tenant_session
    from pdos_next.core.models import Product
    from pdos_next.core.service import Context, execute

    request_id_raw = (result.get("result") or {}).get("request_id")
    if not request_id_raw or data.product_id is None:
        return None
    request_id = UUID(str(request_id_raw))
    with tenant_session(
        engine,
        ctx.tenant_id,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        category_id=ctx.category_id,
    ) as s:
        root = s.get(WorkChange, request_id)
        if root is None or root.tenant_id != ctx.tenant_id:
            return None
        current_status, _ = state(s, root)
        if current_status != "ready" or applied(s, root) is not None:
            return None
        owner_id = UUID(root.body["owner_id"])
        operation = root.body["operation"]
        change_body = dict(root.body["change"])
        reads = [SourceRead.model_validate(item) for item in root.body["reads"]]
        root_revision = root.revision
    owner_ctx = Context(
        tenant_id=ctx.tenant_id,
        actor_id=owner_id,
        requester_id=owner_id,
        category_id=ctx.category_id,
    )
    apply_id = uuid5(request_id, "auto-apply-change")

    def run_apply(s):
        product = s.get(Product, data.product_id)
        if product is None:
            return None
        apply_cmd = Command(
            command_id=apply_id,
            idempotency_key=str(apply_id),
            operation=operation,
            category_id=data.category_id,
            product_id=data.product_id,
            expected_revision=product.revision,
            source_read_set=reads,
            payload={
                **change_body,
                "change_request": {"id": str(request_id), "revision": root_revision},
            },
        )
        return execute(s, owner_ctx, apply_cmd)

    try:
        return category_transaction(engine, owner_ctx, run_apply)
    except DomainError:
        return None


def workspace(s, ctx, project):
    from .models import WorkTaskVersion

    proposals = list(
        s.scalars(
            select(WorkChange)
            .where(
                WorkChange.tenant_id == ctx.tenant_id,
                WorkChange.project_id == project.id,
                WorkChange.operation == PROPOSE,
            )
            .order_by(WorkChange.created_at.desc(), WorkChange.id)
        )
    )
    if not proposals:
        return []
    proposal_ids = [row.id for row in proposals]
    decisions_by_req: dict[UUID, list[WorkChange]] = {}
    for item in s.scalars(
        select(WorkChange)
        .where(
            WorkChange.tenant_id == ctx.tenant_id,
            WorkChange.request_id.in_(proposal_ids),
        )
        .order_by(WorkChange.request_id, WorkChange.revision)
    ):
        decisions_by_req.setdefault(item.request_id, []).append(item)

    req_id_col = WorkTaskVersion.command["envelope"]["payload"]["change_request"]["id"].astext
    op_col = WorkTaskVersion.command["envelope"]["operation"].astext
    applied_by_key: dict[tuple[str, str, UUID], UUID] = {}
    for req_id_str, op, task_id, receipt_id in s.execute(
        select(req_id_col, op_col, WorkTaskVersion.task_id, WorkTaskVersion.receipt_id).where(
            WorkTaskVersion.tenant_id == ctx.tenant_id,
            WorkTaskVersion.project_id == project.id,
            req_id_col.in_([str(pid) for pid in proposal_ids]),
        )
    ):
        applied_by_key.setdefault((req_id_str, op, task_id), receipt_id)

    result = []
    for row in proposals:
        history = decisions_by_req.get(row.id, [])
        if any(item.body["decision"] in {"returned", "withdrawn"} for item in history):
            status = history[-1].body["decision"]
        else:
            accepted = {
                str(item.actor_id) for item in history if item.body["decision"] == "accepted"
            }
            status = "ready" if set(row.body["required_actors"]) <= accepted else "pending"
        receipt = applied_by_key.get(
            (str(row.id), row.body["operation"], UUID(row.body["change"]["task"]["id"]))
        )
        reason = None
        if receipt:
            status = "applied"
        elif status in {"ready", "pending"}:
            try:
                current_material(s, ctx, project, row, lock=False)
            except DomainError as error:
                status, reason = "invalid", error.message
        result.append(
            {
                "id": str(row.id),
                "revision": row.revision,
                "change_revision": 1 + len(history),
                "state": status,
                "invalid_reason": reason,
                **row.body,
                "receipt_id": str(row.receipt_id),
                "applied_receipt_id": str(receipt) if receipt else None,
                "history": [
                    {
                        "actor_id": str(item.actor_id),
                        "revision": item.revision,
                        "decision": item.body["decision"],
                        "reason": item.body["declaration"]["reason"],
                        "receipt_id": str(item.receipt_id),
                    }
                    for item in history
                ],
            }
        )
    return result
