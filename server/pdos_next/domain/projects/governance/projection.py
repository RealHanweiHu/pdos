"""One live rule projection for directory and project views, including personal scope."""

from dataclasses import replace

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.core.database import require_context, tenant_session

from .models import GovernanceEvent
from .rules import health
from .service import view


def summary(s, ctx, project, *, has_events=None):
    from pdos_next.domain.projects.cockpit.rules import exit_outcomes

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
    if ctx.category_id is None:
        scoped = replace(ctx, category_id=project.category_id)
        require_context(s, ctx)
        if s.info.get("read_snapshot"):
            # Closing this savepoint restores the personal scope. The child identity
            # map is isolated, while all projects share the caller's read snapshot.
            with Session(bind=s.connection(), join_transaction_mode="create_savepoint") as reading:
                reading.execute(
                    text("SELECT set_config('pdos.category_id', :category, true)"),
                    {"category": str(project.category_id)},
                )
                reading.info.update(
                    read_snapshot=True,
                    scope=(
                        ctx.tenant_id,
                        ctx.actor_id,
                        ctx.requester_id,
                        project.category_id,
                    ),
                )
                data = view(reading, scoped, project.product_id, project.id, summary_only=True)
        else:
            with tenant_session(
                s.get_bind(),
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=project.category_id,
                read_snapshot=True,
            ) as reading:
                data = view(reading, scoped, project.product_id, project.id, summary_only=True)
    else:
        data = view(s, ctx, project.product_id, project.id, summary_only=True)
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
