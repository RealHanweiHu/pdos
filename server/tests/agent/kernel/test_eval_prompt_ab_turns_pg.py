"""The two-turn helpers of the prompt A/B, against real rows; no model, no provider."""

from datetime import datetime, timedelta
from inspect import signature

from sqlalchemy import text
from sqlalchemy.orm import Session

from pdos_next.agent.session.conversation import memory
from pdos_next.agent.session.models import AgentRun
from pdos_next.agent.session.process_view import record_state
from pdos_next.core.database import tenant_session
from tests.agent.kernel import test_eval_prompt_ab_real_pg as harness
from tests.agent.kernel.test_run_continuation import finish, start


def parsed(moment):
    return datetime.strptime(moment, "%Y-%m-%dT%H:%M:%SZ")


def test_aging_a_finished_turn_moves_the_time_the_next_turn_is_told(setup):
    first, _ = start(setup)
    finish(setup, first)
    with Session(setup.admin) as session, session.begin():
        record_state(session, session.get(AgentRun, first))
    recorded = harness.finished_at(setup, first)
    with Session(setup.admin) as session:
        created = session.get(AgentRun, first).created_at
        episodes = session.execute(text(
            "SELECT created_at FROM memory_episodes WHERE run_id = :run"), {"run": first}).all()
    harness.age(setup, first, 9)
    aged = harness.finished_at(setup, first)
    assert parsed(recorded) - parsed(aged) == timedelta(days=9)
    # Everything the Run recorded moves with it, the memory episode included.
    with Session(setup.admin) as session:
        assert created - session.get(AgentRun, first).created_at == timedelta(days=9)
        later = session.execute(text(
            "SELECT created_at FROM memory_episodes WHERE run_id = :run"), {"run": first}).all()
    assert [before[0] - after[0] for before, after in zip(episodes, later, strict=True)] == [
        timedelta(days=9)] * len(episodes)
    current, _ = start(setup, goal="合成后续：上次是哪天查的？", continue_from_run_id=str(first))
    assert harness.finished_at(setup, current) is None  # Still queued: no final state yet.
    if "dated" not in signature(memory).parameters:
        return  # A checkout without dated history (D594) has nothing more to compare.
    # The product reads the same event: the continued turn is told the aged time.
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                        requester_id=setup.human, category_id=setup.category) as session:
        value = memory(session, session.get(AgentRun, current), readers={}, dated=True)
    assert value["turns"][0]["completed_at"] == aged
    assert parsed(value["as_of"]) - parsed(aged) >= timedelta(days=9)
