"""P251 items 7 and 9 (D821): what the project owner may do directly, and how the people
it affects answer.

- The owner edits, cancels or splits a started task directly (the service lets it pass as
  ``consented``; ``assert_work_revision`` checks the same in SQL). The executor is told
  (``task.owner_changed``) and may object once to that change; the objection lands in the
  owner's "要我决定" until they change the task again or keep the change.
- A submitted task whose recipient is deactivated or has left the project can be reviewed
  by the owner on their behalf (``review.on_behalf_of``); the owner sees such tasks in
  "要我决定".
- The owner may name one active team member to publish the weekly report; the weekly
  prompt then goes to that member instead.

Writes here are a named person's own small facts, not commands: no AI path reaches them.
"""

from uuid import UUID

from pydantic import Field, field_validator
from sqlalchemy import (
    String,
    and_,
    cast,
    exists,
    func,
    literal,
    select,
    text,
)
from sqlalchemy.orm import aliased

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.core.database import require_context
from pdos_next.core.models import Principal
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest, require_access
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.my_work.notifications import service as notifications
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.team.models import ProjectMember
from pdos_next.errors import DomainError

from .constants import DIRECT_ACTIONS
from .models import WorkTaskCurrent, WorkTaskVersion
from .relief_models import StatusDelegation, TaskObjection

OBJECTION_KIND = "task_objection"
PROXY_KIND = "task_recipient_unavailable"
STARTED = frozenset({"accepted", "in_progress"})


class ObjectionIn(StrictModel):
    task_id: UUID
    task_revision: int = Field(gt=1)
    reason: str = Field(min_length=1, max_length=500)
    request_key: UUID

    @field_validator("reason")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请写一句异议理由")
        return value.strip()


class KeepIn(StrictModel):
    reason: str = Field(min_length=1, max_length=500)
    request_key: UUID

    @field_validator("reason")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请写一句维持修改的理由")
        return value.strip()


class DelegateIn(StrictModel):
    delegate_id: UUID | None = None
    request_key: UUID


def unavailable(s, ctx, project_id, person):
    """The person is deactivated, or was on the project team and has left it."""
    return bool(
        s.scalar(
            text("SELECT public.work_recipient_unavailable(:t, :p, :person)"),
            {"t": ctx.tenant_id, "p": project_id, "person": person},
        )
    )


def delegate(s, ctx, project_id):
    value = s.scalar(
        text("SELECT public.project_status_delegate(:t, :p)"),
        {"t": ctx.tenant_id, "p": project_id},
    )
    return UUID(str(value)) if value else None


def owner_change(project, history, assignee_id):
    """The task's latest step when it is the owner's direct change of someone's started task."""
    if len(history) < 2 or assignee_id is None:
        return None
    latest, prior = history[-1], history[-2]
    action = getattr(latest, "change_action", None)
    if (
        latest.action != "revise"
        or action not in DIRECT_ACTIONS
        or latest.actor_id != project.owner_id
        or prior.state not in STARTED
        or assignee_id == project.owner_id
    ):
        return None
    return {"revision": latest.revision, "action": action, "at": latest.created_at.isoformat()}


def objections(s, ctx, project_id):
    """Objections the reader may see (owner or objector), by task, newest first."""
    rows = list(
        s.scalars(
            select(TaskObjection)
            .where(TaskObjection.tenant_id == ctx.tenant_id, TaskObjection.project_id == project_id)
            .order_by(TaskObjection.created_at.desc(), TaskObjection.id)
        )
    )
    kept = {row.objection_id: row for row in rows if row.kind == "kept"}
    result = {}
    for row in rows:
        if row.kind != "objection" or row.task_id in result:
            continue
        answer = kept.get(row.id)
        result[row.task_id] = {
            "id": str(row.id),
            "task_revision": row.task_revision,
            "objector_id": str(row.objector_id),
            "reason": row.reason,
            "at": row.created_at.isoformat(),
            "kept": None
            if answer is None
            else {"reason": answer.reason, "at": answer.created_at.isoformat()},
        }
    return result


def _project(s, ctx, product_id, project_id, *, lock=False):
    require_context(s, ctx)
    human(s, ctx)
    require_access(s, ctx, product_id, write=True, lock=lock)
    row = s.scalar(
        select(Project).where(
            Project.tenant_id == ctx.tenant_id,
            Project.category_id == ctx.category_id,
            Project.product_id == product_id,
            Project.id == project_id,
        )
    )
    if row is None:
        raise DomainError("FORBIDDEN_SCOPE", "项目不存在或不在当前受众内。", 403)
    return row


def _replay(s, ctx, request_key, fingerprint, model):
    prior = s.scalar(
        select(model).where(
            model.tenant_id == ctx.tenant_id,
            model.author_id == ctx.actor_id,
            model.request_key == request_key,
        )
    )
    if prior is not None and prior.request_sha256 != fingerprint:
        raise DomainError("IDEMPOTENCY_CONFLICT", "同一请求键已用于不同内容。", 409)
    return prior


def object_to_change(s, ctx, product_id, project_id, data: ObjectionIn):
    project = _project(s, ctx, product_id, project_id)
    fingerprint = digest({"objection": data.model_dump(mode="json")})
    prior = _replay(s, ctx, data.request_key, fingerprint, TaskObjection)
    if prior is not None:
        return {"id": str(prior.id), "replayed": True}
    version = s.scalar(
        select(WorkTaskVersion)
        .join(
            WorkTaskCurrent,
            and_(
                WorkTaskCurrent.tenant_id == WorkTaskVersion.tenant_id,
                WorkTaskCurrent.version_id == WorkTaskVersion.id,
            ),
        )
        .where(
            WorkTaskVersion.tenant_id == ctx.tenant_id,
            WorkTaskVersion.project_id == project.id,
            WorkTaskVersion.task_id == data.task_id,
        )
    )
    if version is None or version.revision != data.task_revision:
        raise DomainError("VERSION_CONFLICT", "任务已有新的变化，请刷新后再看。", 409)
    previous = s.get(WorkTaskVersion, version.previous_id)
    action = ((version.command or {}).get("envelope") or {}).get("payload", {}).get("action")
    assignee = (previous.body or {}).get("assignee_id") if previous is not None else None
    if (
        version.operation != "work.task.revise"
        or action not in DIRECT_ACTIONS
        or version.actor_id != project.owner_id
        or previous.state not in STARTED
        or assignee != str(ctx.requester_id)
        or ctx.requester_id == project.owner_id
    ):
        raise DomainError(
            "FORBIDDEN_SCOPE", "只有执行人能对项目负责人直接改动自己的任务提出异议。", 403
        )
    exists_already = s.scalar(
        select(TaskObjection.id).where(
            TaskObjection.tenant_id == ctx.tenant_id,
            TaskObjection.task_id == data.task_id,
            TaskObjection.task_revision == data.task_revision,
            TaskObjection.kind == "objection",
        )
    )
    if exists_already is not None:
        raise DomainError("VERSION_CONFLICT", "这次改动你已经提过异议了。", 409)
    row = TaskObjection(
        tenant_id=ctx.tenant_id,
        category_id=project.category_id,
        product_id=project.product_id,
        project_id=project.id,
        task_id=data.task_id,
        task_revision=data.task_revision,
        kind="objection",
        owner_id=project.owner_id,
        objector_id=ctx.requester_id,
        author_id=ctx.actor_id,
        reason=data.reason,
        request_key=data.request_key,
        request_sha256=fingerprint,
    )
    s.add(row)
    s.flush([row])
    notifications.emit(
        s,
        ctx,
        project.owner_id,
        "decide",
        "task.objection",
        project_id=project.id,
        kind="work_task",
        subject_id=data.task_id,
        latest={"task_revision": data.task_revision, "objection_id": str(row.id)},
    )
    return {"id": str(row.id), "replayed": False}


def keep_change(s, ctx, product_id, project_id, objection_id, data: KeepIn):
    project = _project(s, ctx, product_id, project_id)
    fingerprint = digest({"keep": str(objection_id), **data.model_dump(mode="json")})
    prior = _replay(s, ctx, data.request_key, fingerprint, TaskObjection)
    if prior is not None:
        return {"id": str(prior.id), "replayed": True}
    if ctx.requester_id != project.owner_id:
        raise DomainError("FORBIDDEN_SCOPE", "只有项目负责人能答复异议。", 403)
    asked = s.scalar(
        select(TaskObjection).where(
            TaskObjection.tenant_id == ctx.tenant_id,
            TaskObjection.project_id == project.id,
            TaskObjection.id == objection_id,
            TaskObjection.kind == "objection",
        )
    )
    if asked is None:
        raise DomainError("FORBIDDEN_SCOPE", "异议不存在或权限已变化。", 403)
    answered = s.scalar(
        select(TaskObjection.id).where(
            TaskObjection.tenant_id == ctx.tenant_id,
            TaskObjection.objection_id == asked.id,
        )
    )
    if answered is not None:
        raise DomainError("VERSION_CONFLICT", "这条异议已经答复过了。", 409)
    row = TaskObjection(
        tenant_id=ctx.tenant_id,
        category_id=project.category_id,
        product_id=project.product_id,
        project_id=project.id,
        task_id=asked.task_id,
        task_revision=asked.task_revision,
        kind="kept",
        objection_id=asked.id,
        owner_id=project.owner_id,
        objector_id=asked.objector_id,
        author_id=ctx.actor_id,
        reason=data.reason,
        request_key=data.request_key,
        request_sha256=fingerprint,
    )
    s.add(row)
    s.flush([row])
    notifications.settle(s, ctx, ctx.requester_id, "task.objection", "work_task", asked.task_id)
    notifications.emit(
        s,
        ctx,
        asked.objector_id,
        "follow",
        "task.change_kept",
        project_id=project.id,
        kind="work_task",
        subject_id=asked.task_id,
        latest={"task_revision": asked.task_revision, "objection_id": str(asked.id)},
    )
    return {"id": str(row.id), "replayed": False}


def set_delegate(s, ctx, product_id, project_id, data: DelegateIn):
    project = _project(s, ctx, product_id, project_id, lock=True)
    fingerprint = digest({"delegate": data.model_dump(mode="json")})
    prior = _replay(s, ctx, data.request_key, fingerprint, StatusDelegation)
    if prior is not None:
        return delegation_view(s, ctx, project)
    if ctx.requester_id != project.owner_id:
        raise DomainError("FORBIDDEN_SCOPE", "只有项目负责人能指定周报代发人。", 403)
    if data.delegate_id is not None:
        if data.delegate_id == project.owner_id:
            raise DomainError("VALIDATION_FAILED", "项目负责人本来就能发布周报。", 422)
        on_team = s.scalar(
            select(ProjectMember.id)
            .join(
                Principal,
                and_(
                    Principal.tenant_id == ProjectMember.tenant_id,
                    Principal.id == ProjectMember.principal_id,
                ),
            )
            .where(
                ProjectMember.tenant_id == ctx.tenant_id,
                ProjectMember.project_id == project.id,
                ProjectMember.principal_id == data.delegate_id,
                ProjectMember.left_at.is_(None),
                Principal.active.is_(True),
                Principal.kind == "human",
            )
        )
        if on_team is None:
            raise DomainError("VALIDATION_FAILED", "代发人须是本项目团队里的在职成员。", 422)
    latest = s.scalar(
        select(func.max(StatusDelegation.revision)).where(
            StatusDelegation.tenant_id == ctx.tenant_id,
            StatusDelegation.project_id == project.id,
        )
    )
    row = StatusDelegation(
        tenant_id=ctx.tenant_id,
        category_id=project.category_id,
        product_id=project.product_id,
        project_id=project.id,
        revision=(latest or 0) + 1,
        delegate_id=data.delegate_id,
        author_id=ctx.actor_id,
        request_key=data.request_key,
        request_sha256=fingerprint,
    )
    s.add(row)
    s.flush([row])
    if data.delegate_id is not None:
        notifications.emit(
            s,
            ctx,
            data.delegate_id,
            "assigned",
            "status.delegated",
            project_id=project.id,
            kind="project",
            subject_id=project.id,
            latest={"delegation_revision": row.revision},
        )
    return delegation_view(s, ctx, project)


def delegation_view(s, ctx, project):
    current = delegate(s, ctx, project.id)
    return {
        "delegate_id": str(current) if current else None,
        "can_publish": ctx.requester_id in {project.owner_id, current},
    }


def objection_queries(ctx, queue=None):
    """Open objections to the reader's own direct changes, in "要我决定"."""
    if queue is not None and queue != "decide":
        return ()
    asked, answer = TaskObjection, aliased(TaskObjection)
    later = aliased(WorkTaskVersion)
    query = select(
        *columns(
            key=literal(OBJECTION_KIND + ":") + cast(asked.id, String),
            kind=OBJECTION_KIND,
            queue="decide",
            tenant_id=asked.tenant_id,
            source_id=asked.task_id,
            revision=asked.task_revision,
            category_id=asked.category_id,
            product_id=asked.product_id,
            project_id=asked.project_id,
            recorded_at=asked.created_at,
            title=literal("执行人对你的任务调整有异议：") + asked.reason,
            reason=literal(
                "你直接调整了已开始的任务，执行人提出了异议。打开任务看理由："
                "再改一次任务，或者写一句理由维持原修改。"
            ),
            state="open",
            responsible_id=ctx.requester_id,
            responsibility="project_owner_objection",
            target="project",
            details=func.jsonb_build_object(
                "task_id",
                asked.task_id,
                "objection_id",
                asked.id,
                "objector_id",
                asked.objector_id,
                "view",
                "tasks",
            ),
        )
    ).where(
        asked.tenant_id == ctx.tenant_id,
        asked.kind == "objection",
        asked.owner_id == ctx.requester_id,
        ~exists(
            select(literal(1)).where(
                answer.tenant_id == asked.tenant_id, answer.objection_id == asked.id
            )
        ),
        ~exists(
            select(literal(1)).where(
                later.tenant_id == asked.tenant_id,
                later.task_id == asked.task_id,
                later.revision > asked.task_revision,
                later.actor_id == asked.owner_id,
            )
        ),
    )
    return (query,)


def proxy_queries(ctx, queue=None):
    """Submitted tasks of the reader's projects whose recipient can no longer review."""
    if queue is not None and queue != "decide":
        return ()
    version, current = WorkTaskVersion, WorkTaskCurrent
    recipient = version.body["recipient_id"].astext
    query = (
        select(
            *columns(
                key=literal(PROXY_KIND + ":") + cast(version.task_id, String),
                kind=PROXY_KIND,
                queue="decide",
                tenant_id=version.tenant_id,
                source_id=version.task_id,
                version_id=version.id,
                revision=version.revision,
                category_id=version.category_id,
                product_id=version.product_id,
                project_id=version.project_id,
                owner_id=version.owner_id,
                visibility=version.visibility,
                recorded_at=version.created_at,
                title=literal("成果等验收，验收人已不可办理：") + version.body["title"].astext,
                reason=literal(
                    "这项任务的验收人已停用或已离开项目。你可以代为验收，记录会写明代谁验收；"
                    "也可以改派验收人。"
                ),
                state="submitted",
                responsible_id=ctx.requester_id,
                responsibility="project_owner_proxy_review",
                target="project",
                details=func.jsonb_build_object(
                    "task_id", version.task_id, "recipient_id", recipient, "view", "tasks"
                ),
            )
        )
        .join(
            current,
            and_(current.tenant_id == version.tenant_id, current.version_id == version.id),
        )
        .where(
            version.tenant_id == ctx.tenant_id,
            version.owner_id == ctx.requester_id,
            version.state == "submitted",
            recipient != cast(version.owner_id, String),
            func.public.work_recipient_unavailable(
                version.tenant_id, version.project_id, cast(recipient, version.owner_id.type)
            ),
        )
    )
    return (query,)


def queries(ctx, queue=None):
    """Attention adapter: open objections and reviews waiting on an unavailable recipient."""
    return (*objection_queries(ctx, queue), *proxy_queries(ctx, queue))
