"""Deterministic due-fact prompts for the person who holds the fact (D689, D446, P149-4).

Zero LLM, zero writes on read:
- `task_progress_prompt`: an accepted or in-progress task has had no new progress version
  for more than one working day -> routed directly to the assignee (`assignee_id`).
- (P253 step 3) the former `my_commitment_due` is gone with internal commitments: a task's
  own due date reaches its assignee as `my_task_due` (`projects.work.due_dates`).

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
    WorkTaskCurrent,
    WorkTaskVersion,
)

TASK_PROMPT_KIND = "task_progress_prompt"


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


def queries(ctx, queue=None):
    """Deterministic due prompts for the actor holding the fact, in `decide`."""
    if queue is not None and queue != QUEUE:
        return ()
    from pdos_next.domain.delivery.certificates.attention import due

    return (_task_prompts(ctx), due(ctx))
