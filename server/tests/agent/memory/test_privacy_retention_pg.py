from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.database import tenant_session
from tests.agent.memory.support import finish, start
from tests.agent.memory.test_memory_m3_pg import corrected, decide, items, route
from tests.agent.memory.test_memory_session_controls_pg import delete


def purge(setup):
    with tenant_session(setup.dispatch, setup.tenant) as s:
        return tuple(
            s.execute(
                text("SELECT * FROM memory_purge_private_data(:t,100)"), {"t": setup.tenant}
            ).one()
        )


def test_purge_requires_own_deleted_session_and_preserves_referenced_body(setup):
    disposable, info = start(setup, goal="仅此会话的原话")
    answer = finish(setup, disposable)
    referenced = corrected(setup, "not_useful")
    assert purge(setup) == (0, 0)
    with Session(setup.admin) as s:
        sid = s.get(AgentRun, referenced).session_id
    delete(setup, str(sid))
    delete(setup, info["session_id"])
    with pytest.raises(DBAPIError):
        with tenant_session(setup.engine, setup.tenant, actor_id=setup.human) as s:
            s.execute(text("SELECT memory_purge_private_data(:t,100)"), {"t": setup.tenant})
    from temporalio.testing import ActivityEnvironment

    from pdos_next.agent.memory.retention import RetentionActivity

    daily = RetentionActivity(setup.dispatch)
    assert ActivityEnvironment().run(daily.purge, {"tenant_id": str(setup.tenant)}) == {
        "runs": 1,
        "vectors": 0,
    }
    assert purge(setup) == (0, 0)
    with Session(setup.admin) as s:
        assert s.get(AgentRun, disposable).goal == "[已清除]"
        assert s.get(AgentRun, disposable).result is None
        assert s.get(AgentRun, referenced).result["summary"] == answer["summary"]
    response = setup.client.get(
        f"/v1/categories/{setup.category}/agent-runs/{disposable}", headers=setup.headers
    )
    assert response.status_code == 200, response.text
    assert "仅此会话的原话" not in response.text and answer["summary"] not in response.text


def test_processed_correction_keeps_reference_and_pending_card_is_removed(setup):
    run = corrected(setup, "not_useful")
    (parent,) = items(setup)["raised"]
    pending = route(setup, parent["item_id"], route="team", kind="convention", text="团队原文")
    adopted = route(setup, parent["item_id"], route="personal", kind="convention", text="本人原文")
    decision = decide(setup, adopted["item_id"], "adopted")
    with Session(setup.admin) as s:
        sid = s.get(AgentRun, run).session_id
    delete(setup, str(sid))
    with Session(setup.admin) as s:
        from pdos_next.agent.memory.m3_models import MemoryReviewItem

        assert s.get(MemoryReviewItem, UUID(pending["item_id"])) is None
        assert s.get(MemoryReviewItem, UUID(adopted["item_id"])).text == "[已清除]"
    assert decision["result"]["note_id"]


def test_old_vectors_need_age_and_a_complete_successor_and_leave_call_receipts(setup):
    from pdos_next.agent.enterprise_search.embedding_models import EmbeddingProfile
    from tests.agent.memory.test_memory_vectors_pg import (
        embed,
        finished,
        pending,
        profile,
        second_profile,
    )

    finished(setup, "合成读数一")
    finished(setup, "合成读数二")
    provider, ports, old = profile(setup, ["internal", "owner_session"])
    with Session(setup.admin) as session:
        old_profile = session.get(EmbeddingProfile, old).profile_id
    embed(setup, provider, ports, pending(setup))
    new, _ = second_profile(setup, ports, budget_revision=1)
    retired, _ = second_profile(
        setup,
        ports,
        budget_revision=2,
        model="synthetic-embed",
        enabled=False,
        profile_id=old_profile,
        revision=1,
    )
    new_rows = [r for r in pending(setup) if r["profile_version_id"] == new]
    embed(setup, provider, ports, new_rows[:1])

    def age(days):
        # Move only the synthetic immutable retirement timestamp to the requested test boundary.
        with Session(setup.admin) as session, session.begin():
            session.execute(text("SET LOCAL session_replication_role=replica"))
            session.execute(
                text(
                    "UPDATE enterprise_embedding_profiles SET created_at="
                    "now()-:days*interval '1 day' WHERE id=:id AND tenant_id=:t"
                ),
                {"id": retired, "t": setup.tenant, "days": days},
            )

    age(31)
    assert purge(setup) == (0, 0)
    embed(setup, provider, ports, new_rows[1:])
    age(29)
    assert purge(setup) == (0, 0)

    def receipts():
        with Session(setup.admin) as session:
            return set(
                session.scalars(
                    text("SELECT id FROM memory_embedding_calls WHERE tenant_id=:t"),
                    {"t": setup.tenant},
                )
            )

    before = receipts()
    age(30)
    assert purge(setup) == (0, 2)
    assert before and receipts() == before
    assert purge(setup) == (0, 0)


def test_purge_clears_model_copy_and_midrun_inputs_but_keeps_accounting(setup):
    from uuid import uuid4

    from pdos_next.agent.governance.gateway import AgentGateway
    from pdos_next.agent.kernel.types import ModelTurn
    from pdos_next.agent.session.run_store import KernelStore
    from pdos_next.providers.types import ProviderUsage
    from tests.agent.kernel.test_gateway import Client, configured_route, turn
    from tests.agent.memory.support import scope

    run_id, info = start(setup)
    steered = setup.client.post(
        f"/v1/categories/{setup.category}/agent-runs/{run_id}/steer",
        headers=setup.headers,
        json={"text": "待擦除的补充", "idempotency_key": str(uuid4())},
    )
    assert steered.status_code == 202, steered.text
    store = KernelStore(setup.engine)
    gateway = AgentGateway(
        store,
        cost_required=False,
        route_for=lambda _: configured_route(),
        client=Client(
            lambda _: ModelTurn("待擦除的回答", usage=ProviderUsage(12, 3), structured={"ok": True})
        ),
    )
    turn(gateway, scope(setup, run_id))
    finish(setup, run_id)
    delete(setup, info["session_id"])
    assert purge(setup) == (1, 0)
    with Session(setup.admin) as session:
        assert session.execute(
            text(
                "SELECT result,charged_tokens FROM agent_tool_calls "
                "WHERE run_id=:id AND tool='model'"
            ),
            {"id": run_id},
        ).one() == ({"body_cleared": True}, 15)
        assert (
            session.scalar(
                text("SELECT answers FROM agent_run_inputs WHERE run_id=:id"), {"id": run_id}
            )
            == {}
        )


def test_named_command_receipt_preserves_the_originating_run_body(setup):
    from tests.agent.kernel.test_claim_candidate_transactions import candidate

    bound, _, command, path = candidate(setup)
    response = setup.client.post(path, headers=setup.headers, json=command)
    assert response.status_code == 200, response.text
    identity = bound.scope.run_id
    answer = finish(setup, identity)
    with Session(setup.admin) as session:
        original = session.get(AgentRun, identity)
        goal, sid = original.goal, original.session_id
        assert (
            session.scalar(
                text("SELECT count(*) FROM action_receipts WHERE agent_run_id=:id"),
                {"id": identity},
            )
            > 0
        )
    delete(setup, str(sid))
    assert purge(setup) == (0, 0)
    with Session(setup.admin) as session:
        original = session.get(AgentRun, identity)
        assert original.goal == goal and original.result["summary"] == answer["summary"]
