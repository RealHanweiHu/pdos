"""Deterministic zero-timesheet 4-week cross-project role capacity & collision radar (D684)."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from pdos_next.core.models import Grant, ObjectAudience, Principal, now
from pdos_next.domain.projects.models import Project, ProjectTask
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

from . import roles
from .models import MemberRole, ProjectMember

WEEKLY_MINUTES_PER_MEMBER = 40 * 60


def _parse_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def aggregate_role_capacity(
    *,
    role_labels: dict[str, str],
    role_headcounts: dict[str, int],
    tasks: list[dict],
    anchor_day: date | None = None,
    weeks: int = 4,
) -> dict:
    """Pure deterministic 4-week role load & multi-project collision calculation."""
    base = anchor_day or datetime.now(UTC).date()
    # Align to Monday of anchor week so weekly buckets stay stable within a week
    monday = base - timedelta(days=base.weekday())
    buckets = [
        {
            "index": i,
            "start": (monday + timedelta(days=7 * i)).isoformat(),
            "end": (monday + timedelta(days=7 * i + 6)).isoformat(),
            "label": (
                f"{(monday + timedelta(days=7 * i)).strftime('%m/%d')}–"
                f"{(monday + timedelta(days=7 * i + 6)).strftime('%m/%d')}"
            ),
            "start_dt": datetime.combine(monday + timedelta(days=7 * i), datetime.min.time(), UTC),
            "end_dt": datetime.combine(
                monday + timedelta(days=7 * (i + 1)), datetime.min.time(), UTC
            ),
        }
        for i in range(weeks)
    ]

    referenced_roles = set(role_headcounts) | {
        item["role"] for item in tasks if item.get("role")
    }
    role_rows = []
    collision_count = 0

    for role_key in sorted(referenced_roles):
        headcount = role_headcounts.get(role_key, 0)
        weekly_cap_hours = round((headcount * WEEKLY_MINUTES_PER_MEMBER) / 60, 1)
        role_tasks = [item for item in tasks if item.get("role") == role_key]
        if not role_tasks and headcount == 0:
            continue

        week_cells = []
        role_overloaded = False
        for bucket in buckets:
            w_start, w_end = bucket["start_dt"], bucket["end_dt"]
            projects_in_week: dict[str, str] = {}
            matched_tasks = []
            allocated_minutes = 0.0

            for item in role_tasks:
                t_start = _parse_utc(item.get("earliest_start"))
                t_end = _parse_utc(item.get("latest_finish"))
                if t_start is None or t_end is None or t_end <= t_start:
                    continue
                overlap_start = max(w_start, t_start)
                overlap_end = min(w_end, t_end)
                if overlap_end <= overlap_start:
                    continue
                span_sec = max((t_end - t_start).total_seconds(), 60.0)
                overlap_ratio = (overlap_end - overlap_start).total_seconds() / span_sec
                dur = item.get("duration_max_minutes") or item.get("duration_min_minutes") or 960
                allocated_minutes += dur * overlap_ratio
                projects_in_week[item["project_id"]] = item["project_name"]
                matched_tasks.append(
                    {
                        "project_id": item["project_id"],
                        "project_name": item["project_name"],
                        "task_key": item["task_key"],
                        "task_title": item["task_title"],
                    }
                )

            planned_hours = round(allocated_minutes / 60.0, 1)
            multi_project = len(projects_in_week) >= 2
            overloaded = bool(
                matched_tasks
                and (
                    headcount == 0
                    or (weekly_cap_hours > 0 and planned_hours > weekly_cap_hours)
                    or (multi_project and len(matched_tasks) > max(headcount, 1) * 2)
                )
            )
            if overloaded:
                role_overloaded = True
                collision_count += 1
            week_cells.append(
                {
                    "week_start": bucket["start"],
                    "week_end": bucket["end"],
                    "label": bucket["label"],
                    "task_count": len(matched_tasks),
                    "project_count": len(projects_in_week),
                    "project_names": sorted(projects_in_week.values()),
                    "planned_hours": planned_hours,
                    "capacity_hours": weekly_cap_hours,
                    "multi_project_collision": multi_project,
                    "overloaded": overloaded,
                }
            )

        if any(cell["task_count"] > 0 for cell in week_cells) or headcount > 0:
            role_rows.append(
                {
                    "role": role_key,
                    "role_name": role_labels.get(role_key, role_key),
                    "headcount": headcount,
                    "weekly_capacity_hours": weekly_cap_hours,
                    "overloaded": role_overloaded,
                    "weeks": week_cells,
                }
            )

    role_rows.sort(
        key=lambda r: (
            not r["overloaded"],
            -max((w["planned_hours"] for w in r["weeks"]), default=0.0),
            r["role"],
        )
    )
    return {
        "weeks": [
            {"start": b["start"], "end": b["end"], "label": b["label"]} for b in buckets
        ],
        "roles": role_rows,
        "collision_count": collision_count,
    }


def category_role_capacity(s, ctx, *, weeks: int = 4) -> dict:
    """Read cross-project 4-week role capacity within the requester's visible category projects."""
    from pdos_next.core.category_scope import category_scope

    category_scope(s, ctx)
    role_labels = roles.names(s, ctx.tenant_id)
    active_role_keys = {
        r["key"] for r in roles.current(s, ctx.tenant_id)["roles"] if r["active"]
    }

    # Visible active projects in this category
    all_projects = s.scalars(
        select(Project).where(
            Project.tenant_id == ctx.tenant_id,
            Project.category_id == ctx.category_id,
            Project.current_plan_id.is_not(None),
        )
    ).all()
    audience_ids = set(
        s.scalars(
            select(ObjectAudience.subject_id).where(
                ObjectAudience.tenant_id == ctx.tenant_id,
                ObjectAudience.category_id == ctx.category_id,
                ObjectAudience.object_type == "projects",
                ObjectAudience.principal_id == ctx.requester_id,
            )
        )
    )
    visible_projects = {
        p.id: p
        for p in all_projects
        if p.visibility == "category"
        or p.owner_id == ctx.requester_id
        or (p.visibility == "audience" and p.id in audience_ids)
    }
    if not visible_projects:
        return aggregate_role_capacity(
            role_labels=role_labels,
            role_headcounts={},
            tasks=[],
            weeks=weeks,
        )

    # Distinct active write-granted humans staffed per role across visible projects in this category
    staff_rows = s.execute(
        select(MemberRole.role_key, ProjectMember.principal_id)
        .join(ProjectMember, ProjectMember.id == MemberRole.member_id)
        .join(
            Principal,
            (Principal.tenant_id == ProjectMember.tenant_id)
            & (Principal.id == ProjectMember.principal_id),
        )
        .join(
            Grant,
            (Grant.tenant_id == Principal.tenant_id) & (Grant.principal_id == Principal.id),
        )
        .where(
            MemberRole.tenant_id == ctx.tenant_id,
            MemberRole.project_id.in_(visible_projects.keys()),
            ProjectMember.left_at.is_(None),
            Principal.active.is_(True),
            Principal.kind == "human",
            Grant.category_id == ctx.category_id,
            Grant.can_write.is_(True),
            Grant.expires_at.is_(None) | (Grant.expires_at > now()),
            MemberRole.role_key.in_(active_role_keys),
        )
    ).all()
    by_role_people: dict[str, set] = {}
    for rk, pid in staff_rows:
        by_role_people.setdefault(rk, set()).add(pid)
    headcounts = {rk: len(pids) for rk, pids in by_role_people.items()}

    # Exclude plan tasks whose execution task is already completed or cancelled
    closed_plan_keys: set[tuple[str, str]] = set()
    closed_versions = s.scalars(
        select(WorkTaskVersion)
        .join(
            WorkTaskCurrent,
            (WorkTaskCurrent.tenant_id == WorkTaskVersion.tenant_id)
            & (WorkTaskCurrent.version_id == WorkTaskVersion.id),
        )
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id.in_(visible_projects.keys()),
            WorkTaskCurrent.state.in_(("completed", "cancelled")),
        )
    ).all()
    for ver in closed_versions:
        npi_pt = ver.source_basis.get("npi_plan_task")
        if isinstance(npi_pt, dict) and npi_pt.get("key"):
            closed_plan_keys.add((str(ver.project_id), npi_pt["key"]))

    plan_ids = [p.current_plan_id for p in visible_projects.values() if p.current_plan_id]
    plan_tasks = s.scalars(
        select(ProjectTask).where(
            ProjectTask.tenant_id == ctx.tenant_id,
            ProjectTask.plan_id.in_(plan_ids),
        )
    ).all()
    task_items = []
    for pt in plan_tasks:
        proj = visible_projects.get(pt.project_id)
        if proj is None or (str(proj.id), pt.key) in closed_plan_keys:
            continue
        role_key = pt.forecast.get("role")
        if not role_key:
            continue
        task_items.append(
            {
                "project_id": str(proj.id),
                "project_name": proj.name,
                "task_key": pt.key,
                "task_title": pt.title,
                "role": role_key,
                "earliest_start": pt.forecast.get("earliest_start"),
                "latest_finish": pt.forecast.get("latest_finish"),
                "duration_min_minutes": pt.forecast.get("duration_min_minutes"),
                "duration_max_minutes": pt.forecast.get("duration_max_minutes"),
            }
        )

    return aggregate_role_capacity(
        role_labels=role_labels,
        role_headcounts=headcounts,
        tasks=task_items,
        weeks=weeks,
    )
