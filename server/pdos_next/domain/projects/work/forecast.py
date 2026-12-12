"""P258 / D858 step 2b: the plan is the tasks — dates are computed from them.

Every task that is not cancelled and has a place in the plan becomes one engine node: its own
`schedule` (step 2a) when it has one, otherwise the linked plan item it was created from (older
tasks, until step 2c makes every plan item a task with its own schedule). Predecessors are task
ids. Two deterministic engine runs: one without actual facts gives the planned dates, one with
the tasks' actual start and finish gives the forecast. The project start and working calendar
come from the current plan, otherwise from the project's creation and the tenant's factory
calendar. Nothing here writes; no model is involved (worker error paths stay LLM-free).
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from itertools import batched
from uuid import UUID

from sqlalchemy import select

from pdos_next.core.service import digest
from pdos_next.domain.projects.planning.engine import calculate_forecast
from pdos_next.domain.projects.planning.engine.dto import (
    CalendarException,
    CalendarSnapshot,
    Dependency,
    DurationEstimate,
    ForecastInput,
    NodeSnapshot,
    Reference,
    TimeRecord,
    WeekdaySchedule,
)
from pdos_next.domain.projects.planning.engine.dto import WorkInterval as EngineInterval
from pdos_next.schemas.planning import ScheduleInput
from pdos_next.schemas.planning.plan import Calendar

DEFAULT_CALENDAR = {
    "key": "default",
    "version": "weekdays-0900-1700",
    "timezone": "Asia/Shanghai",
    "working_weekdays": (0, 1, 2, 3, 4),
    "intervals": ({"start_minute": 9 * 60, "end_minute": 17 * 60},),
}


@dataclass(frozen=True)
class Node:
    task_id: UUID
    title: str
    depends_on: tuple[UUID, ...]
    minimum: int | None
    maximum: int | None
    estimate_source: str | None
    not_before: datetime | None
    stage_key: str | None
    role: str | None
    source: str  # "task" (own schedule) or "plan" (linked plan item, older tasks)
    start: datetime | None
    finish: datetime | None
    timezone: str | None
    version_id: UUID
    revision: int


def _instant(value):
    return datetime.fromisoformat(value).astimezone(UTC) if value else None


def _iso(value):
    return value.astimezone(UTC).isoformat() if value is not None else None


def _plan(s, ctx, project):
    """The current plan's fixed schedule input and its items, if the project has one."""
    from pdos_next.domain.projects.models import PlanProposal, PlanRevision, ProjectTask

    if project.current_plan_id is None:
        return None, None, {}
    plan = s.get(PlanRevision, project.current_plan_id)
    proposal = s.get(PlanProposal, plan.proposal_id) if plan else None
    if proposal is None:
        return None, None, {}
    items = {
        row.id: row
        for row in s.scalars(
            select(ProjectTask).where(
                ProjectTask.tenant_id == ctx.tenant_id, ProjectTask.project_id == project.id
            )
        )
    }
    return plan, _plan_schedule(s, ctx, proposal), items


def _plan_schedule(s, ctx, proposal):
    schedule = ScheduleInput.model_validate(
        {key: proposal.input_snapshot[key] for key in ("start", "calendar", "tasks")}
    )
    if "npi" in proposal.input_snapshot:
        from pdos_next.domain.projects.npi.planning import scheduling_calendar

        schedule, _ = scheduling_calendar(s, ctx, schedule)
    return schedule


def _calendar(s, ctx, project, schedule):
    if schedule is not None:
        return schedule.start.astimezone(UTC), schedule.calendar
    from pdos_next.domain.projects.npi.planning import scheduling_calendar

    start = project.created_at.astimezone(UTC)
    probe = ScheduleInput.model_validate(
        {
            "start": start,
            "calendar": Calendar.model_validate(DEFAULT_CALENDAR),
            "tasks": [{"key": "probe", "title": "probe", "discipline": "general"}],
        }
    )
    # Without a factory calendar this yields the default working week; real errors propagate.
    probe, _ = scheduling_calendar(s, ctx, probe)
    return start, probe.calendar


def nodes(s, ctx, project, rows, plan_items, plan_schedule):
    """One node per live task that has a place in the plan; predecessors as task ids."""
    planned_by_key = {task.key: task for task in plan_schedule.tasks} if plan_schedule else {}
    key_of = {item_id: item.key for item_id, item in plan_items.items()}
    task_of_key = {}
    for row in rows:
        ref = (row.body or {}).get("plan_task")
        if ref and UUID(ref["id"]) in key_of:
            task_of_key.setdefault(key_of[UUID(ref["id"])], row.task_id)
    result = {}
    for row in rows:
        if row.state == "cancelled":
            continue
        body = row.body or {}
        own = body.get("schedule")
        ref = body.get("plan_task")
        planned = planned_by_key.get(key_of.get(UUID(ref["id"]))) if ref else None
        if own is not None:
            depends = tuple(UUID(value) for value in own.get("depends_on", ()))
            minimum, maximum = own.get("duration_min_minutes"), own.get("duration_max_minutes")
            basis, not_before = own.get("estimate_source"), _instant(own.get("not_before"))
            stage, source = own.get("stage_key"), "task"
            role = own.get("role")
        elif planned is not None:
            depends = tuple(task_of_key[key] for key in planned.depends_on if key in task_of_key)
            minimum, maximum = planned.duration_min_minutes, planned.duration_max_minutes
            basis, not_before = planned.estimate_source, planned.not_before
            item = plan_items[UUID(ref["id"])]
            stage, source = item.forecast.get("primary_stage"), "plan"
            role = item.forecast.get("role")
        else:
            continue
        submission = body.get("submission")
        finish = (
            _instant(submission["time"]["actual_at"])
            if submission and row.state in {"submitted", "completed"}
            else None
        )
        result[row.task_id] = Node(
            task_id=row.task_id,
            title=body.get("title") or "任务",
            depends_on=depends,
            minimum=minimum,
            maximum=maximum,
            estimate_source=basis,
            not_before=not_before,
            stage_key=stage,
            role=role,
            source=source,
            start=_instant((body.get("actual_start") or {}).get("actual_at")),
            finish=finish,
            timezone=(body.get("actual_start") or {}).get("original_timezone"),
            version_id=row.id,
            revision=row.revision,
        )
    # A predecessor outside the plan (cancelled, or without a place in it) is dropped.
    return {
        key: Node(**{**vars(node), "depends_on": tuple(d for d in node.depends_on if d in result)})
        for key, node in result.items()
    }


def _calendar_snapshot(calendar, reference):
    intervals = tuple(
        EngineInterval(start_minute=item.start_minute, end_minute=item.end_minute)
        for item in sorted(calendar.intervals, key=lambda item: item.start_minute)
    )
    return CalendarSnapshot(
        calendar_id=calendar.key,
        version=calendar.version,
        timezone=calendar.timezone,
        weekly=tuple(
            WeekdaySchedule(weekday=day, intervals=intervals)
            for day in sorted(calendar.working_weekdays)
        ),
        exceptions=tuple(
            CalendarException(day=day, intervals=(), source=reference)
            for day in sorted(calendar.holidays)
        )
        + tuple(
            CalendarException(day=day, intervals=intervals, source=reference)
            for day in sorted(calendar.makeup_workdays)
        ),
    )


def _estimate(minimum, maximum, reference, measure="total"):
    return DurationEstimate(
        minimum=Decimal(minimum) if minimum is not None else None,
        maximum=Decimal(maximum) if maximum is not None else None,
        measure=measure,
        source=reference,
        confidence="unknown",
    )


def _unknown(issues=()):
    return {
        "status": "unknown",
        "start": {"earliest": None, "latest": None},
        "finish": {"earliest": None, "latest": None},
        "critical": None,
        "float_minutes": None,
        "issues": sorted(issues),
    }


def _run(graph, start, calendar, *, with_facts, as_of, version):
    """One engine run: finished tasks (with facts) are fixed; the rest are computed."""
    reference = Reference(source_id="project-tasks", version=version)
    finished = {key: node for key, node in graph.items() if with_facts and node.finish is not None}
    rows = {
        key: {
            "status": "exact",
            "start": {"earliest": _iso(node.start), "latest": _iso(node.start)},
            "finish": {"earliest": _iso(node.finish), "latest": _iso(node.finish)},
            "critical": None,
            "float_minutes": None,
            "issues": [] if node.start else ["actual_start_unknown"],
        }
        for key, node in finished.items()
    }
    open_keys = [key for key in graph if key not in finished]
    if not open_keys:
        return rows, None
    snapshot = _calendar_snapshot(calendar, reference)
    built = []
    for key in open_keys:
        node = graph[key]
        source = Reference(source_id=f"work_task:{key}", version=str(node.revision))
        release = max(
            [
                start,
                *([node.not_before] if node.not_before else []),
                *(finished[pred].finish for pred in node.depends_on if pred in finished),
            ]
        )
        started = with_facts and node.start is not None
        built.append(
            NodeSnapshot(
                node_id=str(key),
                calendar_id=snapshot.calendar_id,
                work=_estimate(node.minimum, node.maximum, source),
                waiting=_estimate(0, 0, reference, "remaining" if started else "total"),
                allocation_basis="work_task",
                not_before=release,
                time_records=(
                    TimeRecord(
                        time_kind="Actual",
                        version=str(node.version_id),
                        original_timezone=node.timezone or calendar.timezone,
                        source=source,
                        start=node.start,
                    ),
                )
                if started
                else (),
            )
        )
    result = calculate_forecast(
        ForecastInput(
            snapshot_id="project-tasks",
            version=version,
            as_of=as_of,
            calendars=(snapshot,),
            nodes=tuple(built),
            dependencies=tuple(
                Dependency(
                    predecessor_id=str(pred), successor_id=str(key), relation="FS", source=reference
                )
                for key in open_keys
                for pred in graph[key].depends_on
                if pred not in finished
            ),
        )
    )
    for node in result.nodes:
        rows[UUID(node.node_id)] = {
            "status": node.status,
            "start": node.start.model_dump(mode="json"),
            "finish": node.finish.model_dump(mode="json"),
            "critical": node.critical,
            "float_minutes": node.float_minutes,
            "issues": sorted({issue.code for issue in node.issues}),
        }
    codes = {issue.code for issue in result.issues}
    for key in open_keys:
        rows.setdefault(key, _unknown(codes))
    return rows, result


def project_forecast(s, ctx, project, rows, *, at=None):
    """Planned dates and forecast per task, plus the project finish and critical path."""
    return _forecast(s, ctx, project, rows, _plan(s, ctx, project), at=at)


def _forecast(s, ctx, project, rows, plan_data, *, at=None):
    plan, plan_schedule, plan_items = plan_data
    graph = nodes(s, ctx, project, rows, plan_items, plan_schedule)
    if not graph:
        return {"tasks": {}, "project_finish": None, "critical_path": [], "status": "no_tasks"}
    start, calendar = _calendar(s, ctx, project, plan_schedule)
    material = {
        "start": _iso(start),
        "calendar": calendar.model_dump(mode="json"),
        "nodes": [
            {**{k: str(v) if v is not None else None for k, v in vars(node).items()}}
            for node in sorted(graph.values(), key=lambda node: str(node.task_id))
        ],
    }
    version = digest(material)[:32]
    as_of = (at or datetime.now(UTC)).astimezone(UTC)
    planned, _ = _run(graph, start, calendar, with_facts=False, as_of=start, version=version)
    forecast, engine = _run(graph, start, calendar, with_facts=True, as_of=as_of, version=version)
    tasks = {}
    for key, node in graph.items():
        tasks[key] = {
            "source": node.source,
            "depends_on": [str(value) for value in node.depends_on],
            "stage_key": node.stage_key,
            "role": node.role,
            "finished": node.finish is not None,
            "title": node.title,
            "duration_min_minutes": node.minimum,
            "duration_max_minutes": node.maximum,
            "planned_start": planned[key]["start"]["earliest"],
            "planned_finish": planned[key]["finish"]["latest"],
            "planned": planned[key],
            "forecast": forecast[key],
        }
    finishes = [row["forecast"]["finish"]["latest"] for row in tasks.values()]
    earliest = [row["forecast"]["finish"]["earliest"] for row in tasks.values()]
    return {
        "tasks": tasks,
        "start": _iso(start),
        "calendar": {
            "key": calendar.key,
            "version": calendar.version,
            "timezone": calendar.timezone,
        },
        "plan": {"id": str(plan.id), "revision": plan.revision} if plan else None,
        "project_finish": max(finishes) if finishes and all(finishes) else None,
        "finish": {
            "earliest": max(earliest) if earliest and all(earliest) else None,
            "latest": max(finishes) if finishes and all(finishes) else None,
        },
        "critical_path": [str(key) for key, row in forecast.items() if row["critical"]],
        "status": "complete" if finishes and all(finishes) else "partial",
        "float_status": engine.float_status if engine else "not_calculated",
    }


def current_forecast(s, ctx, project):
    """`project_forecast` over the project's current task versions (D859 part 1 readers)."""
    from .owner import current_task_query

    rows = list(s.scalars(current_task_query(ctx.tenant_id, project.id)))
    if not rows:
        return {"tasks": {}, "project_finish": None, "critical_path": [], "status": "no_tasks"}
    return project_forecast(s, ctx, project, rows)


def current_forecasts(s, ctx, projects):
    """Yield forecasts for visible projects, loading inputs in bounded batches under RLS."""
    from pdos_next.domain.projects.models import PlanProposal, PlanRevision, ProjectTask

    from .owner import current_tasks_query

    for group in batched(projects, 32):
        versions = defaultdict(list)
        for row in s.scalars(current_tasks_query(ctx.tenant_id, [p.id for p in group])):
            versions[row.project_id].append(row)
        plan_ids = [p.current_plan_id for p in group if p.current_plan_id and p.id in versions]
        plans, items = {}, defaultdict(dict)
        if plan_ids:
            for plan, proposal in s.execute(
                select(PlanRevision, PlanProposal)
                .join(PlanProposal, PlanRevision.proposal_id == PlanProposal.id)
                .where(PlanRevision.tenant_id == ctx.tenant_id, PlanRevision.id.in_(plan_ids))
            ):
                plans[plan.id] = plan, proposal
            # Legacy tasks can still refer to items from earlier revisions of their project.
            for item in s.scalars(
                select(ProjectTask).where(
                    ProjectTask.tenant_id == ctx.tenant_id,
                    ProjectTask.project_id.in_([p.id for p in group if p.current_plan_id in plans]),
                )
            ):
                items[item.project_id][item.id] = item
        for project in group:
            if project.id not in versions:
                continue
            pair = plans.get(project.current_plan_id)
            data = (
                (pair[0], _plan_schedule(s, ctx, pair[1]), items[project.id])
                if pair else (None, None, {})
            )
            yield project, _forecast(s, ctx, project, versions[project.id], data)


def dates_by_plan_key(s, ctx, project):
    """P258 / D858 step 2d: each plan item's dates, read from the task it became.

    Keyed by the plan item key the gate milestones still bind to; shaped like the plan
    forecast's task rows (earliest/latest start and finish) so their readers stay the same."""
    from pdos_next.domain.projects.models import ProjectTask

    from .owner import current_task_query

    rows = [row for row in s.scalars(current_task_query(ctx.tenant_id, project.id))]
    if not rows:
        return {}
    computed = project_forecast(s, ctx, project, rows)
    calendar = computed.get("calendar")
    items = dict(
        s.execute(
            select(ProjectTask.id, ProjectTask.key).where(
                ProjectTask.tenant_id == ctx.tenant_id, ProjectTask.project_id == project.id
            )
        ).all()
    )
    result = {}
    for row in rows:
        ref = (row.body or {}).get("plan_task")
        value = computed["tasks"].get(row.task_id)
        if not ref or value is None or row.state == "cancelled":
            continue
        key = items.get(UUID(ref["id"]))
        if key is None or key in result:
            continue

        def shape(window, key=key, task_id=row.task_id):
            return {
                "key": key,
                "task_id": str(task_id),
                "earliest_start": window["start"]["earliest"],
                "latest_start": window["start"]["latest"],
                "earliest_finish": window["finish"]["earliest"],
                "latest_finish": window["finish"]["latest"],
                "critical": window.get("critical"),
            }

        result[key] = {
            "planned": shape(value["planned"]),
            "forecast": shape(value["forecast"]),
            "calendar": calendar,
        }
    return result
