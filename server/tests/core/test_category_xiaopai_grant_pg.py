"""P125: the owner may let 小Pai work in a new category at creation, and revoke it later."""

from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pdos_next.core.models import Grant, Outbox, Receipt, now


def create(setup, **extra):
    payload = {
        "key": "category-" + uuid4().hex,
        "name": "桨板充气泵",
        "purpose": "合成品类：小Pai 授权验证",
        "idempotency_key": str(uuid4()),
        "deidentified_confirmed": True,
        **extra,
    }
    preview = setup.client.post("/v1/categories/preview", headers=setup.headers, json=payload)
    assert preview.status_code == 200, preview.text
    payload["confirmation_token"] = preview.json()["confirmation_token"]
    created = setup.client.post("/v1/categories", headers=setup.headers, json=payload)
    assert created.status_code == 201, created.text
    return payload, preview.json(), created.json()["subject_id"]


def access(setup, category, headers=None):
    response = setup.client.get(
        f"/v1/categories/{category}/xiaopai-access", headers=headers or setup.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def counts(setup, category):
    with Session(setup.admin) as s:
        receipts = dict(
            s.execute(
                select(Receipt.operation, func.count())
                .where(Receipt.category_id == category)
                .group_by(Receipt.operation)
            ).all()
        )
        events = dict(
            s.execute(
                select(Outbox.type, func.count())
                .where(Outbox.category_id == category)
                .group_by(Outbox.type)
            ).all()
        )
        grant = s.scalar(
            select(Grant).where(Grant.category_id == category, Grant.principal_id == setup.agent)
        )
    return receipts, events, grant


def test_without_the_choice_only_the_owner_is_granted(setup):
    _payload, preview, category = create(setup)
    assert preview["allow_xiaopai"] is False
    receipts, events, grant = counts(setup, category)
    assert grant is None
    assert "category.member.grant" not in receipts and "category.member_granted" not in events
    state = access(setup, category)
    assert state == {
        **state, "xiaopai_id": str(setup.agent), "granted": False, "can_manage": True,
    }


def test_the_owners_choice_grants_xiaopai_once_with_its_own_receipt(setup):
    payload, preview, category = create(setup, allow_xiaopai=True)
    assert preview["allow_xiaopai"] is True and "授权小Pai" in preview["effect"]
    replay = setup.client.post("/v1/categories", headers=setup.headers, json=payload)
    assert replay.status_code == 201 and replay.json()["subject_id"] == category
    receipts, events, grant = counts(setup, category)
    assert receipts == {
        "category.create": 1,
        "category.member.grant": 1,
        "evidence.artifact.register": 1,
    }
    assert events == {"category.created": 1, "category.member_granted": 1, "artifact.registered": 1}
    assert grant.can_write is True and grant.expires_at is None
    with Session(setup.admin) as s:
        result = s.scalar(
            select(Receipt.result).where(
                Receipt.category_id == category, Receipt.operation == "category.member.grant"
            )
        )
    assert result["decided_by"] == str(setup.human) and result["tier"] == "T2"
    assert access(setup, category)["granted"] is True


def test_the_owner_revokes_and_grants_again_others_cannot(setup):
    _payload, _preview, category = create(setup, allow_xiaopai=True)
    state = access(setup, category)
    body = {
        "principal_id": str(setup.agent),
        "expected_revision": state["category_revision"],
        "idempotency_key": str(uuid4()),
        "decision": "批准",
    }
    own = setup.client.post(
        f"/v1/categories/{category}/members/revoke",
        headers=setup.headers,
        json={**body, "principal_id": str(setup.human), "idempotency_key": str(uuid4())},
    )
    assert own.status_code == 422, own.text
    revoked = setup.client.post(
        f"/v1/categories/{category}/members/revoke", headers=setup.headers, json=body
    )
    assert revoked.status_code == 200, revoked.text
    again = setup.client.post(
        f"/v1/categories/{category}/members/revoke", headers=setup.headers, json=body
    )
    assert again.status_code == 200 and again.json()["id"] == revoked.json()["id"]
    receipts, events, grant = counts(setup, category)
    assert receipts["category.member.revoke"] == 1 and events["category.member_revoked"] == 1
    assert grant.expires_at <= now()
    state = access(setup, category)
    assert state["granted"] is False
    regranted = setup.client.post(
        f"/v1/categories/{category}/members",
        headers=setup.headers,
        json={
            "principal_id": str(setup.agent),
            "can_write": True,
            "expected_revision": state["category_revision"],
            "idempotency_key": str(uuid4()),
            "decision": "批准",
        },
    )
    assert regranted.status_code == 200, regranted.text
    assert access(setup, category)["granted"] is True


def test_a_member_who_is_not_the_owner_only_reads_the_state(setup):
    peer = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    state = access(setup, setup.category, peer)
    assert state["can_manage"] is False
    denied = setup.client.post(
        f"/v1/categories/{setup.category}/members/revoke",
        headers=peer,
        json={
            "principal_id": str(setup.agent),
            "expected_revision": state["category_revision"],
            "idempotency_key": str(uuid4()),
            "decision": "批准",
        },
    )
    assert denied.status_code == 403, denied.text
    with Session(setup.admin) as s:
        grant = s.scalar(
            select(Grant).where(
                Grant.category_id == setup.category, Grant.principal_id == setup.agent
            )
        )
    assert grant.expires_at is None or grant.expires_at > now()
