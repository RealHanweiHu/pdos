"""Pending-answer reads over the run records, shared by 小Pai and the domain (W22 D941).

They live in core so domain readers (my work, run decisions) do not import the agent layer
(``tests/core/test_layer_imports.py``); ``agent.session.run_store`` re-exports them.
"""

from sqlalchemy import func, select

from pdos_next.core.agent_records import AgentEvent, AgentInput, AgentRun


def current_wait_answered():
    """Correlated with AgentRun, including the gap between submission and workflow resume."""
    return (
        select(AgentInput.id)
        .where(
            AgentInput.run_id == AgentRun.id,
            AgentInput.waiting_turn_id
            == func.kernel_answer_wait_turn(AgentRun.tenant_id, AgentRun.id),
        )
        .exists()
    )


def wait_events(session, tenant_id, run_ids):
    """The current turn and its submission for one bounded page in the caller's snapshot."""
    turns = (
        select(
            AgentRun.id.label("run_id"),
            func.kernel_answer_wait_turn(AgentRun.tenant_id, AgentRun.id).label("sequence"),
        )
        .where(
            AgentRun.tenant_id == tenant_id,
            AgentRun.id.in_(run_ids),
            AgentRun.state == "waiting_input",
            AgentRun.reverted_at.is_(None),
        )
        .cte("wait_turns")
        .prefix_with("MATERIALIZED")
    )
    return session.execute(
        select(AgentEvent, AgentInput.id)
        .join(
            turns, (AgentEvent.run_id == turns.c.run_id) & (AgentEvent.sequence == turns.c.sequence)
        )
        .outerjoin(
            AgentInput,
            (AgentInput.run_id == turns.c.run_id)
            & (AgentInput.waiting_turn_id == turns.c.sequence),
        )
        .where(AgentEvent.tenant_id == tenant_id)
    ).all()
