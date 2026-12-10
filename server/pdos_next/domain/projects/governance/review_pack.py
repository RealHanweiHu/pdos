"""P252 item 4 (D823): the stage review pack is ready before the owner asks for it.

Two parts, both deterministic and read-only (no model, nothing is written until the owner
submits):

- ``pack``: on the "阶段与门禁" page, while the current stage has no review waiting, the owner
  sees the review already assembled from the current gate: which exit checks are ready,
  which are not (they can be passed with conditions in the decision, P251 item 4), the
  release package already bound to the stage and the stage's baseline date. Submitting is
  one confirmation of ``work.stage.review.submit``; the decision stays a named T2.
- ``queries``: an item in the owner's "要我决定" once the review is due: the stage's
  milestone task is completed, or the stage's baseline date is two working days away or
  past. The full gate is computed from many domains in Python and cannot be read in the
  SQL attention list, so the milestone completion stands in for "门禁就绪"; the page shows
  the actual gate. The project owner is the stage decider, so the same item is the
  decider's advance notice.
"""

from datetime import UTC, datetime

from sqlalchemy import DateTime, Integer, String, and_, cast, exists, func, literal, or_, select

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.core.clock import now
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.models import Project, ProjectTask
from pdos_next.domain.projects.work import business_days
from pdos_next.domain.projects.work.followup import blocked, grant_join, weekday_add
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

from .models import GovernanceEvent

KIND = "stage_review_due"
WORKDAYS = 2
OPEN = frozenset({"BLOCKED", "UNKNOWN"})
REASON = (
    "本阶段的评审包已按当前门禁备好：就绪的检查、还没就绪的检查（决定时可带条件通过）和"
    "已关联的发布包。打开“阶段与门禁”核对后确认一次即可提交，决定仍由你具名作出。"
    "里程碑任务完成或阶段基线日期前 2 个工作日出现（按周一至周五估算），系统规则，未经模型。"
)


def _review_date(body, stage):
    dates = ((body.get("baseline") or {}).get("task_dates") or {}).get(stage.get("task_key") or "")
    value = (dates or {}).get("latest_finish")
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed and parsed.utcoffset() is None else parsed


def pack(s, ctx, project, body, current, result, binding, review, *, at=None):
    """The prepared review for the current stage, for its owner; None when one is waiting."""
    if current is None or project.owner_id != ctx.requester_id:
        return None
    if review and review.get("stage_id") == current["id"]:
        return None
    from pdos_next.domain.projects.work.schedule import live_task_for_plan_key

    at = at or now()
    checks = result.get("checks", ())
    gaps = [
        {"key": item["key"], "label": item["label"], "state": item["state"]}
        for item in checks
        if item["state"] in OPEN
    ]
    milestone_done = False
    task_key = binding.get("task_key") or current.get("task_key")
    if task_key:
        task_id = live_task_for_plan_key(s, ctx, project.id, task_key)
        if task_id is not None:
            milestone_done = (
                s.scalar(
                    select(WorkTaskCurrent.state).where(
                        WorkTaskCurrent.tenant_id == ctx.tenant_id,
                        WorkTaskCurrent.task_id == task_id,
                    )
                )
                == "completed"
            )
    review_date = _review_date(body, {**current, "task_key": task_key})
    date_due = review_date is not None and business_days.add_weekdays(at, WORKDAYS) >= review_date
    trigger = (
        "ready"
        if result.get("state") in {"READY", "READY_WITH_CONDITIONS"}
        else "milestone"
        if milestone_done
        else "date"
        if date_due
        else None
    )
    return {
        "stage_id": current["id"],
        "stage_name": current["name"],
        "gate_state": result.get("state"),
        "ready": sum(1 for item in checks if item["state"] not in OPEN),
        "total": len(checks),
        "gaps": gaps,
        "release_package": binding.get("release_package"),
        "review_date": review_date.isoformat() if review_date else None,
        "milestone_done": milestone_done,
        "trigger": trigger,
        "basis": business_days.BASIS,
    }


def queries(ctx, queue=None):
    """This caller's own projects whose current stage review is due; empty outside `decide`."""
    if queue is not None and queue != "decide":
        return ()
    event = GovernanceEvent
    latest = (
        select(func.max(event.revision))
        .where(event.tenant_id == Project.tenant_id, event.project_id == Project.id)
        .correlate(Project)
        .scalar_subquery()
    )
    body = event.body
    position = cast(body["position"].astext, Integer)
    # The current stage is body.stages[position]; jsonb's -> takes an integer index.
    current = body.op("->")("stages").op("->")(position)
    # The stage's milestone is bound in body.bindings[stage id] (milestone.bind or framework).
    task_key = body.op("->")("bindings").op("->")(current.op("->>")("id")).op("->>")("task_key")
    stage_name = current.op("->>")("name")
    review_date = cast(
        body.op("->")("baseline")
        .op("->")("task_dates")
        .op("->")(task_key)
        .op("->>")("latest_finish"),
        DateTime(timezone=True),
    )
    milestone_done = exists(
        select(literal(1))
        .select_from(WorkTaskCurrent)
        .join(
            WorkTaskVersion,
            and_(
                WorkTaskVersion.tenant_id == WorkTaskCurrent.tenant_id,
                WorkTaskVersion.id == WorkTaskCurrent.version_id,
            ),
        )
        .join(
            ProjectTask,
            and_(
                ProjectTask.tenant_id == WorkTaskVersion.tenant_id,
                ProjectTask.project_id == Project.id,
                cast(ProjectTask.id, String) == WorkTaskVersion.body["plan_task"]["id"].astext,
            ),
        )
        .where(
            WorkTaskCurrent.tenant_id == Project.tenant_id,
            WorkTaskCurrent.project_id == Project.id,
            WorkTaskCurrent.state == "completed",
            ProjectTask.key == task_key,
        )
    )
    due_by_date = and_(
        review_date.is_not(None),
        weekday_add(func.transaction_timestamp(), WORKDAYS, business_days.DEFAULT_TIMEZONE)
        >= review_date,
    )
    query = (
        select(
            *columns(
                key=literal(KIND + ":")
                + cast(Project.id, String)
                + literal(":")
                + current.op("->>")("id"),
                kind=KIND,
                queue="decide",
                tenant_id=Project.tenant_id,
                source_id=Project.id,
                revision=event.revision,
                category_id=Project.category_id,
                product_id=Project.product_id,
                project_id=Project.id,
                owner_id=Project.owner_id,
                visibility=Project.visibility,
                recorded_at=func.coalesce(review_date, event.created_at),
                title=func.coalesce(stage_name, literal("当前阶段")) + literal("评审包已备好"),
                reason=REASON,
                state="due",
                responsible_id=ctx.requester_id,
                responsibility="project_owner_stage_review",
                target="project",
                due_at=review_date,
                details=func.jsonb_build_object(
                    "view",
                    "gates",
                    "rule",
                    KIND,
                    "stage_id",
                    current.op("->>")("id"),
                    "milestone_done",
                    milestone_done,
                    "workdays",
                    WORKDAYS,
                    "basis",
                    business_days.BASIS,
                    "model_calls",
                    False,
                ),
                **blocked(),
            )
        )
        .join(
            event,
            and_(
                event.tenant_id == Project.tenant_id,
                event.project_id == Project.id,
                event.revision == latest,
            ),
        )
        .where(
            Project.tenant_id == ctx.tenant_id,
            Project.owner_id == ctx.requester_id,
            Project.status == "active",
            func.jsonb_typeof(body["stages"]) == "array",
            position < func.jsonb_array_length(body["stages"]),
            or_(body["review"].is_(None), func.jsonb_typeof(body["review"]) == "null"),
            or_(milestone_done, due_by_date),
        )
    )
    return (grant_join(query, Project, ctx),)
