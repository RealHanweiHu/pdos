"""项目任务进度：按计划应完成与实际完成的累计对比（概览页与小Pai 同源，D911）。

One reader serves the overview page and `project.status.read`, so the counts the chart shows
and the counts 小Pai answers with are the same numbers (registered in `domain/figures.py`).

Scope: the tasks of the current stage when the stage has any, otherwise all live tasks.
- planned line: a task counts from its planned finish (the deterministic engine's plan run,
  `work/forecast.project_forecast`); tasks without planned dates are only in the total.
- done line: a task counts once it is completed, from its submitted finish time.
- behind: how many tasks the plan expects done by now minus how many are done (never below 0).
"""

from datetime import UTC, datetime, timedelta

RULE = "task-progress-v1"
MAX_POINTS = 26


def _at(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)


def _done_at(row):
    submission = (row.body or {}).get("submission") or {}
    actual = (submission.get("time") or {}).get("actual_at")
    return _at(actual) or _at(getattr(row, "created_at", None))


def _monday(value):
    day = value.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return day - timedelta(days=day.weekday())


def progress(s, ctx, project, stage=None, *, at):
    from pdos_next.domain.projects.work.forecast import project_forecast
    from pdos_next.domain.projects.work.owner import current_task_query

    at = _at(at)
    rows = list(s.scalars(current_task_query(ctx.tenant_id, project.id)))
    live = [row for row in rows if row.state != "cancelled"]
    # No tasks yet is a real reading (all zeros), so page and 小Pai still report the same counts.
    computed = project_forecast(s, ctx, project, rows, at=at)["tasks"] if live else {}
    stage_key = (stage or {}).get("key")
    in_stage = [
        row for row in live
        if stage_key and (computed.get(row.task_id) or {}).get("stage_key") == stage_key
    ]
    scope_rows = in_stage or live
    scope = (
        {"kind": "stage", "key": stage_key, "name": stage.get("name")}
        if in_stage
        else {"kind": "project", "key": None, "name": None}
    )
    planned = [
        finish for finish in (
            _at((computed.get(row.task_id) or {}).get("planned_finish")) for row in scope_rows
        ) if finish
    ]
    done = [_done_at(row) for row in scope_rows if row.state == "completed"]
    done_dated = [value for value in done if value]
    total, done_count = len(scope_rows), len(done)
    planned_by_now = sum(1 for value in planned if value <= at)
    result = {
        "available": True,
        "rule": RULE,
        "scope": scope,
        "as_of": at.isoformat(),
        "total": total,
        "done": done_count,
        "planned_by_now": planned_by_now,
        "behind": max(planned_by_now - done_count, 0),
        "without_plan_dates": total - len(planned),
        "points": [],
    }
    if not planned:
        return result
    start = _monday(min([*planned, *done_dated]))
    end = max([*planned, at])
    weeks = max(1, -(-(end - start).days // 7))
    step = max(1, -(-weeks // (MAX_POINTS - 1)))
    point, points = start, []
    while True:
        points.append({
            "at": point.date().isoformat(),
            "planned": sum(1 for value in planned if value <= point),
            "done": sum(1 for value in done_dated if value <= point) if point <= at else None,
        })
        if point >= end:
            break
        point = min(point + timedelta(days=7 * step), end)
    # The last actual point is now, so the line ends where the counts above are read.
    if start <= at <= end and not any(item["at"] == at.date().isoformat() for item in points):
        points.append({
            "at": at.date().isoformat(),
            "planned": planned_by_now,
            "done": len(done_dated),
            "now": True,
        })
        points.sort(key=lambda item: item["at"])
    result["points"] = points
    return result
