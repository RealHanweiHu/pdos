"""Deterministic due-fact prompts for the person who holds the fact (D689, D446, P149-4).

Zero LLM, zero writes on read:
- `task_progress_prompt`: an accepted or in-progress task has had no new progress version
  for more than one working day -> routed directly to the assignee (`assignee_id`).
- `my_commitment_due`: a personal promise (`WorkCommitmentCurrent`) is due within one
  working day or past due while its task is not yet submitted -> routed directly to the
  promisor (`promisor_id`), closing D446 alongside the owner escalation in D75.

Replying in “我的工作” goes through D687 (`progress_intake`) to become confirmable candidates.
"""

from sqlalchemy import String, and_, case, cast, func, literal, select

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.work import business_days
from pdos_next.domain.projects.work.followup import (
    QUEUE,
    WORKDAYS,
    blocked,
    grant_join,
    weekday_add,
)
from pdos_next.domain.projects.work.models import (
    BINDING,
    WorkCommitmentCurrent,
    WorkCommitmentVersion,
    WorkTaskCurrent,
    WorkTaskVersion,
)

TASK_PROMPT_KIND = "task_progress_prompt"
PROMISE_PROMPT_KIND = "my_commitment_due"


def _same(left, right, keys):
    return and_(*(getattr(left, key) == getattr(right, key) for key in keys))


def _task_prompts(ctx):
    task, current = WorkTaskVersion, WorkTaskCurrent
    zone = business_days.DEFAULT_TIMEZONE
    due = weekday_add(task.created_at, WORKDAYS, zone)
    reason = case(
        (
            task.state == "accepted",
            "你承接这项任务已超 1 个工作日尚未登记开工（按周一至周五估算，未扣节假日与停线）。"
            "确定性到期追问，未经模型；贴一句话即可转为开工或外部等待候选。",
        ),
        else_=(
            "这项进行中的任务已超 1 个工作日无新进展记录（按周一至周五估算，未扣节假日与停线）。"
            "确定性到期追问，未经模型；贴一句话或传文件即可转为提交、等待或进展候选。"
        ),
    )
    query = (
        select(
            *columns(
                key=literal(TASK_PROMPT_KIND + ":") + cast(task.task_id, String),
                kind=TASK_PROMPT_KIND,
                queue=QUEUE,
                tenant_id=task.tenant_id,
                source_id=task.task_id,
                version_id=task.id,
                revision=task.revision,
                category_id=task.category_id,
                product_id=task.product_id,
                project_id=task.project_id,
                owner_id=task.owner_id,
                visibility=task.visibility,
                recorded_at=due,
                title=task.body["title"].astext,
                reason=reason,
                state=task.state,
                responsible_id=ctx.requester_id,
                responsibility="assignee_due_prompt",
                target="project",
                due_at=due,
                details=func.jsonb_build_object(
                    "view",
                    "tasks",
                    "rule",
                    TASK_PROMPT_KIND,
                    "rule_label",
                    "进展到期追问",
                    "due_prompt",
                    True,
                    "prompt_kind",
                    "task_progress",
                    "work_task_id",
                    task.task_id,
                    "since_at",
                    task.created_at,
                    "workdays",
                    WORKDAYS,
                    "basis",
                    business_days.BASIS,
                    "basis_label",
                    business_days.BASIS_LABEL,
                    "timezone",
                    zone,
                    "model_calls",
                    False,
                ),
                **blocked(),
            )
        )
        .select_from(current)
        .join(
            task,
            and_(
                _same(task, current, (*BINDING, "task_id", "revision", "state")),
                task.id == current.version_id,
            ),
        )
        .where(
            current.tenant_id == ctx.tenant_id,
            current.state.in_(("accepted", "in_progress")),
            task.tenant_id == ctx.tenant_id,
            task.state.in_(("accepted", "in_progress")),
            task.body["assignee_id"].astext == str(ctx.requester_id),
            due <= func.transaction_timestamp(),
        )
    )
    return grant_join(query, task, ctx)


def _promise_prompts(ctx):
    promise, pointer = WorkCommitmentVersion, WorkCommitmentCurrent
    task, current = WorkTaskVersion, WorkTaskCurrent
    now = func.transaction_timestamp()
    soon = weekday_add(now, WORKDAYS, promise.original_timezone)
    reason = case(
        (
            promise.promised_at <= now,
            "你作出的这项交付承诺已过承诺时点，成果尚未提交（按周一至周五估算，未扣节假日与停线）。"
            "确定性到期追问，未经模型；贴一句话即可转为提交、等待或改期说明候选。",
        ),
        else_=(
            "你作出的这项交付承诺将在 1 个工作日内到期，成果尚未提交"
            "（按周一至周五估算，未扣节假日与停线）。"
            "确定性到期追问，未经模型；贴一句话即可转为提交或阻塞等待候选。"
        ),
    )
    query = (
        select(
            *columns(
                key=literal(PROMISE_PROMPT_KIND + ":") + cast(promise.series_id, String),
                kind=PROMISE_PROMPT_KIND,
                queue=QUEUE,
                tenant_id=promise.tenant_id,
                source_id=promise.series_id,
                version_id=promise.id,
                revision=promise.revision,
                category_id=promise.category_id,
                product_id=promise.product_id,
                project_id=promise.project_id,
                owner_id=promise.owner_id,
                visibility=promise.visibility,
                recorded_at=promise.promised_at,
                title=task.body["title"].astext,
                reason=reason,
                state=task.state,
                responsible_id=ctx.requester_id,
                responsibility="promisor_due_prompt",
                target="project",
                due_at=promise.promised_at,
                details=func.jsonb_build_object(
                    "view",
                    "tasks",
                    "rule",
                    PROMISE_PROMPT_KIND,
                    "rule_label",
                    "本人承诺到期追问",
                    "due_prompt",
                    True,
                    "prompt_kind",
                    "commitment_due",
                    "phase",
                    case((promise.promised_at <= now, "overdue"), else_="due_soon"),
                    "promisor_id",
                    promise.promisor_id,
                    "recipient_id",
                    promise.recipient_id,
                    "work_task_id",
                    promise.task_id,
                    "workdays",
                    WORKDAYS,
                    "basis",
                    business_days.BASIS,
                    "basis_label",
                    business_days.BASIS_LABEL,
                    "timezone",
                    promise.original_timezone,
                    "model_calls",
                    False,
                ),
                **blocked(),
            )
        )
        .select_from(pointer)
        .join(
            promise,
            and_(
                _same(
                    promise,
                    pointer,
                    (*BINDING, "task_id", "promisor_id", "recipient_id", "series_id", "revision"),
                ),
                promise.id == pointer.version_id,
            ),
        )
        .join(current, _same(current, promise, (*BINDING, "task_id")))
        .join(
            task,
            and_(
                _same(task, current, (*BINDING, "task_id", "revision", "state")),
                task.id == current.version_id,
            ),
        )
        .where(
            pointer.tenant_id == ctx.tenant_id,
            pointer.promisor_id == ctx.requester_id,
            promise.tenant_id == ctx.tenant_id,
            promise.promisor_id == ctx.requester_id,
            promise.promised_at.is_not(None),
            promise.promised_at <= soon,
            current.state.in_(("accepted", "in_progress")),
            task.state.in_(("accepted", "in_progress")),
            task.body["assignee_id"].astext == cast(promise.promisor_id, String),
        )
    )
    return grant_join(query, promise, ctx)


def queries(ctx, queue=None):
    """Deterministic due prompts for the actor holding the fact, in `decide`."""
    if queue is not None and queue != QUEUE:
        return ()
    return (_task_prompts(ctx), _promise_prompts(ctx))
