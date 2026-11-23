"""D698 / P47 item 5: a tenant administrator configures a named member's model budget."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.session.api import StartInput
from pdos_next.agent.session.models import ValidationBudget
from pdos_next.agent.session.run_store import KernelStore, create_run
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Principal, Receipt
from pdos_next.core.service import Context
from pdos_next.errors import DomainError
from tests.agent.kernel.test_budget_management import LIMITS, path, post, preview
from tests.agent.kernel.test_cost_budget import rate
from tests.agent.kernel.test_skill_management import promote


def as_peer(setup):
    return {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}


def member_reading(setup, member, headers=None):
    return setup.client.get(path(setup) + f"?member_id={member}", headers=headers or setup.headers)


def member_command(setup, member, action="allocate", current=None):
    current = current or member_reading(setup, member).json()
    return {
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "category_id": str(setup.category),
        "product_id": None,
        "operation": "ai.budget.configure",
        "expected_revision": current["category_revision"],
        "source_read_set": [],
        "payload": {
            "action": action,
            "expected_active_digest": current["active_digest"],
            "limits": LIMITS if action == "allocate" else None,
            "member_id": str(member),
        },
    }


def peer_run(setup):
    """The member starts a new run exactly as the start path binds it, then makes a priced call."""
    ctx = Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category)
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.peer,
        requester_id=setup.peer,
        category_id=setup.category,
    ) as session:
        bound = Bootstrap(setup.engine).binding_for(
            session, ctx, StartInput(goal="Synthetic member question", idempotency_key=str(uuid4()))
        )
        identity = create_run(
            session,
            ctx,
            goal="Synthetic member question",
            writer_id=setup.agent,
            intent_key="member-budget:" + str(uuid4()),
            token_limit=bound.token_limit,
            validation_budget_id=bound.validation_budget_id,
        ).id
    store = KernelStore(setup.engine)
    scope = store.scope(
        tenant_id=setup.tenant,
        requester_id=setup.peer,
        writer_id=setup.agent,
        category_id=setup.category,
        run_id=identity,
    )
    card = rate()

    def priced():
        return store.claim(
            scope,
            "member-first-call:" + str(uuid4()),
            "model",
            {},
            reservation=200,
            cost_lease=(card.reserve(100, 100), 100, 100, card.snapshot()),
        )

    return bound, priced


def test_member_without_budget_still_stops_with_personal_budget_missing(setup):
    bound, priced = peer_run(setup)
    assert bound.validation_budget_id is None
    with pytest.raises(DomainError) as missing:
        priced()
    assert missing.value.reason == "PERSONAL_BUDGET_MISSING"


def test_admin_allocates_member_budget_and_member_first_priced_call_passes(setup):
    promote(setup)
    members = setup.client.get(path(setup, "agent-budgets/members"), headers=setup.headers)
    assert members.status_code == 200, members.text
    listed = {row["principal_id"]: row for row in members.json()["items"]}
    assert str(setup.agent) not in listed and str(setup.other_human) not in listed
    assert listed[str(setup.peer)]["budget"] is None and listed[str(setup.human)]["self"]

    current = member_reading(setup, setup.peer).json()
    assert current["requester_id"] == current["member_id"] == str(setup.peer)
    assert current["can_edit"] and not current["active_budgets"]
    original = preview(setup, member_command(setup, setup.peer, current=current))
    review_scope = original["payload"]["member_id"]
    assert review_scope == str(setup.peer)
    saved = post(setup, original)
    assert saved.status_code == 200, saved.text
    saved = saved.json()
    assert saved["result"]["scope"] == "member"
    assert saved["result"]["requester_id"] == str(setup.peer)
    assert saved["result"]["assigned_by"] == str(setup.human)
    with Session(setup.admin) as session:
        receipt = session.get(Receipt, UUID(saved["id"]))
        wallet = session.get(ValidationBudget, UUID(saved["subject_id"]))
        assert receipt.actor_id == setup.human and wallet.requester_id == setup.peer
        assert wallet.active and wallet.receipt_id == receipt.id

    # The member sees the amount and usage on their own page, cannot edit, and the
    # administrator's own budget stays empty.
    own = setup.client.get(path(setup), headers=as_peer(setup)).json()
    assert own["selected_budget_id"] == saved["subject_id"] and not own["can_edit"]
    assert own["member_id"] is None
    assert own["active_budgets"][0]["limit_micro_usd"] == LIMITS["limit_micro_usd"]
    assert setup.client.get(path(setup), headers=setup.headers).json()["active_budgets"] == []

    bound, priced = peer_run(setup)
    assert str(bound.validation_budget_id) == saved["subject_id"]
    call, _ = priced()
    assert call is not None
    with Session(setup.admin) as session:
        wallet = session.get(ValidationBudget, UUID(saved["subject_id"]))
        assert wallet.calls == 1 and wallet.held_micro_usd > 0
    listed = setup.client.get(path(setup, "agent-budgets/members"), headers=setup.headers)
    row = {r["principal_id"]: r for r in listed.json()["items"]}[str(setup.peer)]
    assert row["budget"]["id"] == saved["subject_id"] and row["budget"]["calls"] == 1

    # Stopping the member's budget keeps usage and leaves new runs without a budget.
    stopped = post(setup, preview(setup, member_command(setup, setup.peer, "stop")))
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["result"]["retired_budgets"][0]["id"] == saved["subject_id"]
    with Session(setup.admin) as session:
        wallet = session.get(ValidationBudget, UUID(saved["subject_id"]))
        assert not wallet.active and wallet.calls == 1
    bound, priced = peer_run(setup)
    assert bound.validation_budget_id is None
    with pytest.raises(DomainError) as missing:
        priced()
    assert missing.value.reason == "PERSONAL_BUDGET_MISSING"


def test_non_admin_cannot_read_or_configure_anyone_elses_budget(setup):
    # The peer is not an administrator: neither the member list nor another person's
    # budget is readable, and a command for someone else is refused before any write.
    assert (
        setup.client.get(path(setup, "agent-budgets/members"), headers=as_peer(setup)).status_code
        == 403
    )
    assert member_reading(setup, setup.human, as_peer(setup)).status_code == 403
    own = setup.client.get(path(setup), headers=as_peer(setup)).json()
    data = member_command(setup, setup.human, current=own)
    refused = setup.client.post(path(setup, "commands/preview"), headers=as_peer(setup), json=data)
    assert refused.status_code == 403
    with Session(setup.admin) as session:
        assert session.query(ValidationBudget).filter_by(tenant_id=setup.tenant).count() == 0


def test_admin_cannot_assign_to_agents_other_tenants_or_inactive_people(setup):
    promote(setup)
    with Session(setup.admin) as session, session.begin():
        gone = Principal(
            tenant_id=setup.tenant, name="Synthetic former", kind="human", active=False
        )
        session.add(gone)
        session.flush()
        gone = gone.id
    for target in (setup.agent, setup.other_human, gone, uuid4()):
        assert member_reading(setup, target).status_code == 404
        current = setup.client.get(path(setup), headers=setup.headers).json()
        data = member_command(setup, target, current=current)
        assert post(setup, data, "commands/preview").status_code == 404


def test_member_budget_rls_lets_admin_only_deactivate_other_wallets(setup):
    from sqlalchemy import text

    promote(setup)
    saved = post(setup, preview(setup, member_command(setup, setup.peer))).json()
    wallet = UUID(saved["subject_id"])
    admin = dict(actor_id=setup.human, requester_id=setup.human, category_id=setup.category)
    # The administrator may deactivate but not re-activate another person's wallet.
    with pytest.raises(Exception, match="row-level security"):
        with tenant_session(setup.engine, setup.tenant, **admin) as session:
            session.execute(
                text("UPDATE agent_validation_budgets SET active=false WHERE id=:id"),
                {"id": wallet},
            )
            session.execute(
                text("UPDATE agent_validation_budgets SET active=true WHERE id=:id"), {"id": wallet}
            )
    # A member reads only their own wallets and cannot insert one for anyone.
    peer = dict(actor_id=setup.peer, requester_id=setup.peer, category_id=setup.category)
    with tenant_session(setup.engine, setup.tenant, **peer) as session:
        owners = session.execute(
            text("SELECT requester_id FROM agent_validation_budgets")
        ).scalars()
        assert set(owners) == {setup.peer}
    with pytest.raises(Exception, match="row-level security"):
        with tenant_session(setup.engine, setup.tenant, **peer) as session:
            session.add(ValidationBudget(tenant_id=setup.tenant, requester_id=setup.peer, **LIMITS))
            session.flush()
