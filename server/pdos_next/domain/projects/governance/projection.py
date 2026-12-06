"""One live rule projection for directory and project views, including personal scope."""

from dataclasses import replace

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.core.database import require_context, tenant_session

from .models import GovernanceEvent
from .rules import health
from .service import view


def _empty_summary():
    from pdos_next.domain.projects.cockpit.rules import exit_outcomes

    return {
        "current_stage": None,
        "stages": [],
        "health": health(gate_state="UNKNOWN", overdue=0, pending=False, adopted=False),
        "gate_state": "UNKNOWN",
        "next_gate_name": None,
        "timeline": None,
        "completed": False,
        "exit_conditions": [],
        "exit_outcomes": exit_outcomes({}),
        "review_pending": False,
    }


def _project_summary(data):
    from pdos_next.domain.projects.cockpit.rules import exit_outcomes

    return {
        key: data[key] for key in ("current_stage", "stages", "health", "timeline", "completed")
    } | {
        "gate_state": data["gate"]["state"],
        "next_gate_name": data["current_stage"]["name"] + "出口" if data["current_stage"] else None,
        # The current stage's exit conditions as rule results only (state per check),
        # so cross-project comparison reads the same facts as the gate (D76, P61-3).
        "exit_conditions": [
            {"key": check["key"], "label": check["label"], "state": check["state"]}
            for check in data["gate"]["checks"]
        ],
        "exit_outcomes": exit_outcomes(data),
        "review_pending": bool(data["gate"].get("review_current")),
    }


def summaries_batch(s, ctx, projects, *, present_ids=None):
    """Project governance summaries for many projects using one savepoint per category."""
    if not projects:
        return {}
    if present_ids is None:
        present_ids = set(
            s.scalars(
                select(GovernanceEvent.project_id)
                .where(
                    GovernanceEvent.tenant_id == ctx.tenant_id,
                    GovernanceEvent.project_id.in_([p.id for p in projects]),
                )
                .distinct()
            )
        )
    results = {}
    by_category: dict = {}
    for project in projects:
        if project.id not in present_ids:
            results[project.id] = _empty_summary()
        else:
            by_category.setdefault(project.category_id, []).append(project)
    if not by_category:
        return results
    if ctx.category_id is not None:
        for group in by_category.values():
            for project in group:
                data = view(s, ctx, project.product_id, project.id, summary_only=True)
                results[project.id] = _project_summary(data)
        return results
    require_context(s, ctx)
    for category_id, group in by_category.items():
        scoped = replace(ctx, category_id=category_id)
        if s.info.get("read_snapshot"):
            # Share one savepoint and identity map across all projects in the same category.
            with Session(bind=s.connection(), join_transaction_mode="create_savepoint") as reading:
                reading.execute(
                    text("SELECT set_config('pdos.category_id', :category, true)"),
                    {"category": str(category_id)},
                )
                reading.info.update(
                    read_snapshot=True,
                    scope=(ctx.tenant_id, ctx.actor_id, ctx.requester_id, category_id),
                )
                for project in group:
                    data = view(reading, scoped, project.product_id, project.id, summary_only=True)
                    results[project.id] = _project_summary(data)
        else:
            with tenant_session(
                s.get_bind(),
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=category_id,
                read_snapshot=True,
            ) as reading:
                for project in group:
                    data = view(reading, scoped, project.product_id, project.id, summary_only=True)
                    results[project.id] = _project_summary(data)
    return results


def summary(s, ctx, project, *, has_events=None):
    present = (
        has_events
        if has_events is not None
        else bool(
            s.scalar(
                select(GovernanceEvent.id)
                .where(
                    GovernanceEvent.tenant_id == ctx.tenant_id,
                    GovernanceEvent.project_id == project.id,
                )
                .limit(1)
            )
        )
    )
    if not present:
        return _empty_summary()
    return summaries_batch(s, ctx, [project], present_ids={project.id})[project.id]
