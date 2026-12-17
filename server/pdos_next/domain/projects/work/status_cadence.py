"""Status-update cadence: drafting slots, publication deadlines and "项目周报缺失".

P34-6 and P65: the project owner sets a cadence; on each slot 小Pai drafts a status
update as a one-confirmation (T1) candidate for the owner, who publishes it under
their own name (P18). The cadence is the owner's active `status_update_draft`
automation rule; its schedule slots are the drafting times. The owner then has one
working day to publish (the deadline). After a deadline passes with no named status
update published since the previous deadline (or since the cadence was switched on),
the project shows "项目周报缺失" until the next update is published.

Deadlines use the weekday estimate (P41-10, D17) and say so. Nothing here writes,
drafts or publishes; it only reads the cadence timing and the latest update.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, text

from pdos_next.core.clock import now
from pdos_next.domain.automations.trigger_time import Schedule

from . import business_days
from .models import ProjectStatusUpdate
from .status_auto import PREVIEW_HOURS, TEMPLATE, last_outcome, quiet_slots

GRACE_WORKDAYS = 1
_LOOKAHEAD = timedelta(days=400)
_TICK = timedelta(microseconds=1)


def mode(template):
    """"publish" when the rule itself publishes on the slot, "draft" when a person does."""
    return "publish" if template == TEMPLATE else "draft"


def _aware(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("An aware instant is required")
    return value.astimezone(UTC)


def _previous(schedule, slot):
    """The latest slot strictly before `slot`, or None."""
    return schedule.due(slot - _TICK) if slot - _TICK >= _aware(schedule.first_at) else None


def _upcoming(schedule, at):
    bound = at + _LOOKAHEAD
    candidate = schedule.wake_before(at, bound)
    return None if candidate >= bound or candidate <= at else candidate


def _iso(value):
    return value.isoformat() if value is not None else None


def state(schedule, *, activated_at, latest_update_at, at, quiet_at=None):
    """Pure cadence state at `at`.

    A cycle counts once the cadence was on before its deadline (the timer drafts for the
    latest slot even when it fell just before activation). A cycle is published when a
    named update exists after the previous cycle's deadline, or for the first cycle
    after the cadence was switched on.
    """
    schedule = Schedule.model_validate(schedule)
    at, activated_at = _aware(at), _aware(activated_at)
    latest = _aware(latest_update_at) if latest_update_at is not None else None
    # P290: a scheduled report with nothing to say is an answered cycle, not a missing one.
    answered = max(
        (value for value in (latest, _aware(quiet_at) if quiet_at is not None else None) if value),
        default=None,
    )
    zone = schedule.original_timezone

    def deadline(slot):
        return business_days.add_weekdays(slot, GRACE_WORKDAYS, zone)

    def published(slot):
        # The first cycle starts when the cadence was switched on.
        prior = _previous(schedule, slot)
        return answered is not None and answered > (
            deadline(prior) if prior is not None else activated_at
        )

    current = schedule.due(at)
    passed = window = None
    if current is not None:
        if at >= deadline(current):
            passed = current
        else:
            window = current
            passed = _previous(schedule, current)
    if passed is not None and deadline(passed) <= activated_at:
        passed = None
    missing = passed is not None and not published(passed)
    if missing:
        status = "missing"
    elif window is not None and not published(window):
        status = "awaiting_publication"
    else:
        status = "on_track"
    upcoming = _upcoming(schedule, at)
    return {
        "status": status,
        "missing": missing,
        "missing_since": _iso(deadline(passed)) if missing else None,
        "current_slot_at": _iso(window),
        "current_deadline_at": _iso(deadline(window)) if window is not None else None,
        "next_slot_at": _iso(upcoming),
        "next_deadline_at": _iso(deadline(upcoming)) if upcoming is not None else None,
        "latest_update_at": _iso(latest),
        "grace_workdays": GRACE_WORKDAYS,
        **business_days.basis(zone),
    }


def cadence_view(s, ctx, product_id, project_id):
    """Readable to anyone who can see the project now; rule details stay with its owner."""
    from .owner import project

    row = project(s, ctx, product_id, project_id)
    cadence = s.execute(
        text("SELECT * FROM public.project_status_cadence(:t, :p)"),
        {"t": ctx.tenant_id, "p": row.id},
    ).one_or_none()
    latest = s.scalar(
        select(func.max(ProjectStatusUpdate.created_at)).where(
            ProjectStatusUpdate.tenant_id == ctx.tenant_id,
            ProjectStatusUpdate.product_id == product_id,
            ProjectStatusUpdate.project_id == row.id,
            ProjectStatusUpdate.withdrawn_at.is_(None),
        )
    )
    result = {
        "project_id": str(row.id),
        "latest_update_at": _iso(latest),
        "cadence": None,
        "as_of": now().isoformat(),
    }
    if cadence is None:
        return result
    schedule = Schedule.model_validate(cadence.schedule)
    result["cadence"] = {
        "mode": mode(cadence.template),
        "preview_hours": PREVIEW_HOURS if mode(cadence.template) == "publish" else None,
        "last_outcome": last_outcome(s, ctx.tenant_id, row.id),
        "rule_id": str(cadence.rule_id),
        "owner_id": str(cadence.owner_id),
        "first_at": _aware(schedule.first_at).isoformat(),
        "interval_seconds": schedule.interval_seconds,
        "calendar": schedule.calendar,
        "original_timezone": schedule.original_timezone,
        "activated_at": _aware(cadence.activated_at).isoformat(),
        **state(
            schedule,
            activated_at=cadence.activated_at,
            latest_update_at=latest,
            at=now(),
            quiet_at=quiet_slots(s, ctx.tenant_id, [row.id]).get(row.id),
        ),
    }
    return result


def batch_cadence_states(s, tenant_id, project_ids, latest_by_project, *, at=None):
    """Single-query batch cadence read across visible projects (zero N+1)."""
    if not project_ids:
        return {}
    instant = at or now()
    rows = s.execute(
        text(
            "SELECT p.project_id, c.rule_id, c.owner_id, c.schedule, c.activated_at, c.template "
            "FROM unnest(CAST(:pids AS uuid[])) AS p(project_id) "
            "CROSS JOIN LATERAL public.project_status_cadence(:t, p.project_id) AS c"
        ),
        {"t": UUID(str(tenant_id)), "pids": [UUID(str(pid)) for pid in project_ids]},
    ).all()
    out = {}
    quiet = (
        quiet_slots(s, UUID(str(tenant_id)), [UUID(str(pid)) for pid in project_ids])
        if any(mode(row.template) == "publish" for row in rows)
        else {}
    )
    for row in rows:
        pid = UUID(str(row.project_id))
        schedule = Schedule.model_validate(row.schedule)
        latest_raw = latest_by_project.get(pid)
        if isinstance(latest_raw, str):
            latest_dt = datetime.fromisoformat(latest_raw.replace("Z", "+00:00"))
        else:
            latest_dt = latest_raw
        out[pid] = {
            "mode": mode(row.template),
            "rule_id": str(row.rule_id),
            "owner_id": str(row.owner_id),
            "first_at": _aware(schedule.first_at).isoformat(),
            "interval_seconds": schedule.interval_seconds,
            "calendar": schedule.calendar,
            "original_timezone": schedule.original_timezone,
            "activated_at": _aware(row.activated_at).isoformat(),
            **state(
                schedule,
                activated_at=row.activated_at,
                latest_update_at=latest_dt,
                at=instant,
                quiet_at=quiet.get(pid),
            ),
        }
    return out
