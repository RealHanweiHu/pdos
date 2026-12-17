"""P290 / D1010: what a scheduled weekly report says, when it stays silent, and its reminders.

The project owner enables one `status_update_publish` rule for a project. At each slot the
report is written again by the P239 rules from the facts recorded at that moment and published
under the owner's name through the ordinary command (`automations/status_publish.py`). No
model runs. This module holds the parts that decide and read:

- ``decide``: publish, skip (nothing to say, or the period already has a report) or block
  (too late, or facts that could not be read), from plain values;
- ``queries``: the owner's items in “要我决定”: today's preview, a report that could not go out,
  and a published report that still lacks the owner's response to a delay or a high risk;
- ``provenance``: which reports a rule published, so no page shows them as a personal click.
"""

from datetime import timedelta

from sqlalchemy import DateTime, String, and_, cast, column, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB, UUID

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.models import Project

from .followup import QUEUE, blocked, grant_join
from .models import ProjectStatusPublication, ProjectStatusUpdate

TEMPLATE = "status_update_publish"
PREVIEW_HOURS = 7
MAX_LATE = timedelta(hours=24)
# The period before a rule's first slot, when there is no earlier slot to start from.
FIRST_PERIOD = timedelta(days=7)

OWNER_PUBLISHED = "ALREADY_PUBLISHED"
NO_PROGRESS = "NO_PROGRESS"
LATE = "TOO_LATE"
UNREADABLE = "FACTS_UNREADABLE"
REFUSED = "PUBLISH_REFUSED"
RESPONSE_MISSING = "RESPONSE_MISSING"

REASONS = {
    OWNER_PUBLISHED: "本期已经有人发布过周报，没有重复发。",
    NO_PROGRESS: "本期没有任务进展，也没有逾期、延期或高风险问题，没有发空报。",
    LATE: "到点后 24 小时内没有发成，已不再补发。请你自己发布本期周报。",
    UNREADABLE: "生成时项目阶段或问题清单读取失败，没有发。请核对后自己发布本期周报。",
    REFUSED: "发布时没有通过核对，没有发。请打开项目核对后自己发布本期周报。",
    RESPONSE_MISSING: "周报已按规则发布。项目有逾期、延期或高风险问题，请补充应对措施。",
}
# The slot makes each report its own statement: two quiet weeks with the same words never
# collapse into one receipt.
MARK = "（按项目周报规则自动发布，{slot} 一期，内容取自已登记的事实）"
RESPONSE_LINE = "逾期、延期或高风险事项：负责人尚未补充应对措施。"


def needs_response(facts):
    return bool(
        facts.get("overdue")
        or ((facts.get("node") or {}).get("delay_days") or 0) > 0
        or (facts.get("issues") or {}).get("high")
    )


def decide(*, slot_at, at, already_published, draft):
    """(state, reason) for one arrived slot. ``draft`` is ``status_draft.read``'s result."""
    if at - slot_at > MAX_LATE:
        return "blocked", LATE
    if already_published:
        return "skipped", OWNER_PUBLISHED
    if draft["unreadable"]:
        return "blocked", UNREADABLE
    if needs_response(draft["facts"]):
        return "published", RESPONSE_MISSING
    if not draft["progress"]:
        return "skipped", NO_PROGRESS
    return "published", None


def texts(draft, reason, limit, *, slot):
    """The published texts: the rule draft, marked as automatic, with the open response."""
    summary, steps = draft["fact_summary"], draft["next_steps"]
    if reason == RESPONSE_MISSING:
        steps = f"{RESPONSE_LINE}\n{steps}"
    return f"{MARK.format(slot=slot)}\n{summary}"[:limit], steps[:limit]


def period_has_report(s, ctx, project_id, since):
    """A valid report since the period began that no rule published for an earlier slot."""
    published = ProjectStatusPublication
    return (
        s.scalar(
            select(ProjectStatusUpdate.id)
            .where(*_period_reports(ctx.tenant_id, project_id, since, published))
            .limit(1)
        )
        is not None
    )


def _period_reports(tenant_id, project_id, since, published):
    return (
        ProjectStatusUpdate.tenant_id == tenant_id,
        ProjectStatusUpdate.project_id == project_id,
        ProjectStatusUpdate.withdrawn_at.is_(None),
        ProjectStatusUpdate.created_at > since,
        ~select(literal(1))
        .where(
            published.tenant_id == ProjectStatusUpdate.tenant_id,
            published.status_update_id == ProjectStatusUpdate.id,
        )
        .correlate(ProjectStatusUpdate)
        .exists(),
    )


def provenance(s, ctx, project_id):
    """{status update id: how a rule published it} for one readable project."""
    return {
        row.status_update_id: {
            "automatic": {
                "rule_id": str(row.rule_id),
                "version_id": str(row.published_version_id),
                "slot_at": row.slot_at.isoformat(),
            }
        }
        for row in s.scalars(
            select(ProjectStatusPublication).where(
                ProjectStatusPublication.tenant_id == ctx.tenant_id,
                ProjectStatusPublication.project_id == project_id,
                ProjectStatusPublication.status_update_id.is_not(None),
            )
        )
    }


def quiet_slots(s, tenant_id, project_ids):
    """{project: when its latest “nothing to report” slot was recorded}: not a missing report."""
    row = ProjectStatusPublication
    return dict(
        s.execute(
            select(row.project_id, func.max(row.created_at))
            .where(
                row.tenant_id == tenant_id,
                row.project_id.in_(list(project_ids)),
                row.reason == NO_PROGRESS,
            )
            .group_by(row.project_id)
        ).all()
    )


def last_outcome(s, tenant_id, project_id):
    row = s.scalar(
        select(ProjectStatusPublication)
        .where(
            ProjectStatusPublication.tenant_id == tenant_id,
            ProjectStatusPublication.project_id == project_id,
        )
        .order_by(ProjectStatusPublication.slot_at.desc(), ProjectStatusPublication.id.desc())
        .limit(1)
    )
    if row is None:
        return None
    withdrawn = row.status_update_id is not None and s.scalar(
        select(ProjectStatusUpdate.withdrawn_at).where(
            ProjectStatusUpdate.tenant_id == tenant_id,
            ProjectStatusUpdate.id == row.status_update_id,
        )
    )
    return {
        "slot_at": row.slot_at.isoformat(),
        "state": row.state,
        "reason": row.reason,
        "withdrawn": bool(withdrawn),
        "message": "已发布，后来撤回。" if withdrawn else REASONS.get(row.reason),
        "status_update_id": str(row.status_update_id) if row.status_update_id else None,
    }


def _item(ctx, *, key, kind, title, reason, recorded_at, due_at, details):
    return (
        select(
            *columns(
                key=key,
                kind=kind,
                queue=QUEUE,
                tenant_id=Project.tenant_id,
                source_id=Project.id,
                revision=Project.revision,
                category_id=Project.category_id,
                product_id=Project.product_id,
                project_id=Project.id,
                owner_id=Project.owner_id,
                visibility=Project.visibility,
                recorded_at=recorded_at,
                title=title,
                reason=reason,
                state="due",
                responsible_id=ctx.requester_id,
                responsibility="project_owner_status",
                target="project",
                due_at=due_at,
                details=func.jsonb_build_object(
                    "view", "updates", "rule", TEMPLATE, "rule_label", "自动发周报",
                    "model_calls", False, *details,
                ),
                **blocked(),
            )
        ),
        (
            Project.tenant_id == ctx.tenant_id,
            Project.owner_id == ctx.requester_id,
            Project.status == "active",
        ),
    )


def _preview(ctx):
    """From seven hours before the slot: what will go out today, while it can still be changed."""
    cadence = (
        func.public.project_status_cadence(Project.tenant_id, Project.id)
        .table_valued(
            column("rule_id", UUID(as_uuid=True)),
            column("version_id", UUID(as_uuid=True)),
            column("owner_id", UUID(as_uuid=True)),
            column("schedule", JSONB),
            column("activated_at", DateTime(timezone=True)),
            column("template", String),
            name="cadence",
        )
        .lateral()
    )
    slots = (
        func.public.status_publication_slots(cadence.c.schedule, func.transaction_timestamp())
        .table_valued(
            column("previous_at", DateTime(timezone=True)),
            column("next_at", DateTime(timezone=True)),
            name="slots",
        )
        .lateral()
    )
    start = slots.c.next_at - timedelta(hours=PREVIEW_HOURS)
    period = func.coalesce(slots.c.previous_at, slots.c.next_at - FIRST_PERIOD)
    query, owned = _item(
        ctx,
        key=literal("status_update_scheduled:") + cast(Project.id, String),
        kind="status_update_scheduled",
        title="今天自动发布项目周报",
        reason=(
            "到点会按当时登记的事实生成并以你的名义发布。现在可以看内容；想自己写，就在到点前发布，"
            "到点不会重复发；不想再自动发，可停用规则。"
        ),
        recorded_at=start,
        due_at=slots.c.next_at,
        details=("publish_at", slots.c.next_at, "rule_id", cadence.c.rule_id),
    )
    reported = (
        select(literal(1))
        .where(*_period_reports(Project.tenant_id, Project.id, period, ProjectStatusPublication))
        .correlate(Project, slots)
        .exists()
    )
    query = (
        query.select_from(Project)
        .join(cadence, literal(True))
        .join(slots, literal(True))
        .where(
            *owned,
            cadence.c.template == TEMPLATE,
            start <= func.transaction_timestamp(),
            ~reported,
        )
    )
    return grant_join(query, Project, ctx)


def _outcome(ctx, *, kind, title, match, since):
    """The latest slot's result, until the owner publishes a report of their own."""
    row, newer = ProjectStatusPublication, ProjectStatusPublication.__table__.alias("later_slot")
    query, owned = _item(
        ctx,
        key=literal(f"{kind}:") + cast(Project.id, String),
        kind=kind,
        title=title,
        reason=func.jsonb_extract_path_text(literal(REASONS, JSONB), row.reason),
        recorded_at=row.created_at,
        due_at=row.slot_at,
        details=("slot_at", row.slot_at, "outcome", row.reason, "rule_id", row.rule_id),
    )
    query = (
        query.select_from(Project)
        .join(row, and_(row.tenant_id == Project.tenant_id, row.project_id == Project.id))
        .where(
            *owned,
            match,
            ~select(literal(1))
            .where(
                newer.c.tenant_id == row.tenant_id,
                newer.c.project_id == row.project_id,
                newer.c.slot_at > row.slot_at,
            )
            .correlate(row)
            .exists(),
            ~select(literal(1))
            .where(
                ProjectStatusUpdate.tenant_id == row.tenant_id,
                ProjectStatusUpdate.project_id == row.project_id,
                ProjectStatusUpdate.withdrawn_at.is_(None),
                ProjectStatusUpdate.created_at > since,
                ProjectStatusUpdate.id.is_distinct_from(row.status_update_id),
            )
            .correlate(row)
            .exists(),
        )
    )
    return grant_join(query, Project, ctx)


def queries(ctx, queue=None):
    if queue is not None and queue != QUEUE:
        return ()
    row = ProjectStatusPublication
    active = (
        select(literal(1))
        .where(
            ProjectStatusUpdate.tenant_id == row.tenant_id,
            ProjectStatusUpdate.id == row.status_update_id,
            ProjectStatusUpdate.withdrawn_at.is_(None),
        )
        .correlate(row)
        .exists()
    )
    return (
        _preview(ctx),
        _outcome(
            ctx,
            kind="status_update_blocked",
            title="本期项目周报没有自动发出",
            match=row.state == "blocked",
            since=row.slot_at,
        ),
        _outcome(
            ctx,
            kind="status_update_response",
            title="为自动发布的周报补充应对措施",
            match=and_(row.reason == RESPONSE_MISSING, active),
            since=row.created_at,
        ),
    )
