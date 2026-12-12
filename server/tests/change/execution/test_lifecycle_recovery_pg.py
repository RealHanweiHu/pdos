"""Historical stuck versions are loaded as fixtures; all commands run as pdos_next_app."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from projects.test_project_first_plan import cmd, definition, post  # noqa: F401
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from change.control.helpers import graph, plan
from pdos_next.core.models import Audit, Confirmation, Outbox, Receipt, now
from pdos_next.domain.change.control.rules import compute_impact, digest, fully_effective
from pdos_next.domain.change.execution.models import ChangeCurrent, ChangeRequestVersion
from pdos_next.schemas.change_control.contracts import (
    Approval,
    ChangeOrder,
    ChangeRequest,
    EffectivityFact,
    ImplementationFact,
    Unknown,
    Verification,
    VerificationFact,
)


def historical(setup, source_id, case, *, requester=None, visibility="private"):
    requester = requester or setup.human
    scope = dict(tenant_id=setup.tenant, product_id=setup.product, project_id=setup.g0.project_id)
    fixed = graph()
    assessment = compute_impact(fixed, 1, ())
    if case == "unknown":
        assessment = assessment.model_copy(
            update={"unknown": (Unknown(facet="engineering", reason="Field evidence pending"),)}
        )
    selected = plan()
    selected = selected.model_copy(
        update={
            "expires_at": now()
            + timedelta(days=-1 if case in {"expired", "expired_effective"} else 3)
        }
    )
    item, other = selected.items
    evidence = fixed.sources
    applied, effective = [], []
    for entry in selected.items:
        units = ("batch:A",) if case == "narrow" and entry == item else entry.selection.units
        fact = ImplementationFact(
            id=uuid4(),
            item_id=entry.id,
            intent_id=entry.intent.id,
            executor_id=uuid4(),
            outcome="succeeded",
            occurred_at=now(),
            received_at=now(),
            sources=evidence,
            outputs=entry.intent.basis,
            note="Historical implementation",
            nature="synthetic",
        )
        applied.append(fact)
        effective.append(
            EffectivityFact(
                id=uuid4(),
                item_id=entry.id,
                intent_id=entry.intent.id,
                stage="effective",
                outcome="succeeded",
                covered_units=units,
                conditions_digest=digest(entry.selection),
                occurred_at=now(),
                received_at=now(),
                sources=evidence,
                output_refs=fact.outputs,
                system="fixture",
                external_id=str(uuid4()),
                nature="synthetic",
            )
        )
    failure = VerificationFact(
        id=uuid4(),
        verifier_id=uuid4(),
        executor_ids=(uuid4(),),
        content_digest="a" * 64,
        result="fail",
        item_ids=(item.id, other.id),
        output_refs=applied[0].outputs,
        sources=evidence,
        observed_from=now(),
        observed_until=now(),
        applicable=True,
        current=True,
        nature="synthetic",
    )
    verification = Verification(
        actor_id=failure.verifier_id,
        at=now(),
        text="Retest required",
        read_digest="b" * 64,
        sources=evidence,
        fact=failure,
        decision_id=uuid4(),
    )
    order = ChangeOrder(
        id=uuid4(),
        assessment_id=assessment.id,
        assessment_digest=digest(assessment),
        plan=selected,
        policy=evidence[0],
        required_disciplines=("engineering", "manufacturing"),
        content_digest="a" * 64,
        approvals=(
            Approval(
                actor_id=setup.peer,
                at=now(),
                text="Engineering accepted",
                read_digest="b" * 64,
                sources=evidence,
                discipline="engineering",
                decision_id=uuid4(),
                content_digest="a" * 64,
            ),
        )
        if case in {"signed", "approved"}
        else (),
        implementations=tuple(applied)
        if case in {"implemented", "failed", "narrow", "effective", "expired_effective"}
        else (),
        effectivity=tuple(effective)
        if case in {"failed", "narrow", "effective", "expired_effective"}
        else (),
        verifications=(verification,) if case == "failed" else (),
    )
    status, operation = {
        "request": ("draft", "change.request.create"),
        "unknown": ("review", "change.order.prepare"),
        "expired": ("approved", "change.order.approve"),
        "implemented": ("implementing", "change.implementation.record"),
        "signed": ("review", "change.order.approve"),
        "approved": ("approved", "change.order.approve"),
        "failed": ("verifying", "change.verification.record"),
        "narrow": ("implementing", "change.effectivity.record"),
        "expired_effective": ("verifying", "change.effectivity.record"),
        "effective": ("verifying", "change.effectivity.record"),
    }[case]
    request = ChangeRequest(
        id=uuid4(),
        revision=1,
        scope=scope,
        audience=("internal",),
        requester_id=requester,
        title="Legacy ECN",
        reason="Historical change",
        roots=fixed.roots,
        references=(),
        sources=evidence,
        status=status,
        assessments=() if case == "request" else (assessment,),
        orders=() if case == "request" else (order,),
    )
    with Session(setup.admin) as s, s.begin():
        # Import the historical starting snapshot only. The app command connection
        # uses normal triggers, RLS, confirmation, receipt and pointer guards.
        s.execute(text("SET LOCAL session_replication_role = replica"))
        row = ChangeRequestVersion(
            id=uuid4(),
            **scope,
            category_id=setup.category,
            change_id=request.id,
            revision=1,
            owner_id=requester,
            visibility=visibility,
            operation=operation,
            status=status,
            intent_digest=str(uuid4()),
            request_snapshot=request.model_dump(mode="json"),
            request_sha256=digest(request),
            sources=[v.model_dump(mode="json") for v in evidence],
            required_source_read_set=[dict(artifact_id=source_id, expected_revision=1)],
            source_basis={},
            authority_snapshot={"subject_id": str(setup.human)},
        )
        s.add(row)
        s.add(
            ChangeCurrent(
                tenant_id=setup.tenant,
                product_id=setup.product,
                category_id=setup.category,
                change_id=request.id,
                version_id=row.id,
                revision=1,
            )
        )
    return request, item


@pytest.mark.parametrize(
    ("case", "operation", "expected"),
    [
        ("request", "change.request.withdraw", "withdrawn"),
        ("unknown", "change.order.reassess", "draft"),
        ("expired", "change.order.void", "voided"),
        ("failed", "change.verification.retry", "verifying"),
        ("narrow", "change.order.rescope", "verifying"),
        ("expired_effective", "change.order.renew", "draft"),
        ("effective", "change.order.void", None),
    ],
)
def test_named_recovery(setup, definition, case, operation, expected):  # noqa: F811
    request, item = historical(setup, definition[0], case)
    payload = dict(change_id=str(request.id), expected_change_revision=1, reason="Disposition 19")
    if operation == "change.order.rescope":
        payload.update(item_id=str(item.id), exclude_units=["batch:B"])
    if case == "narrow":
        refused = post(
            setup, cmd(setup, operation, {**payload, "exclude_units": ["batch:A"]}), True
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["reason"] == "INVALID_EFFECTIVITY_SCOPE"
    if case == "request":
        for overrides, status in (({"reason": "  "}, 422), ({"expected_change_revision": 5}, 409)):
            denied = post(setup, cmd(setup, operation, {**payload, **overrides}), True)
            assert denied.status_code == status, denied.text
    command = cmd(setup, operation, payload)
    preview = post(setup, command, True)
    if expected is None:
        assert preview.status_code == 409, preview.text
        assert preview.json()["detail"]["reason"] == "EFFECTIVITY_RECORDED", preview.text
        withdrawn = post(setup, cmd(setup, "change.request.withdraw", payload), True)
        assert withdrawn.status_code == 409, withdrawn.text
        assert withdrawn.json()["detail"]["reason"] == "EFFECTIVITY_RECORDED"
        return
    assert preview.status_code == 200, preview.text
    if operation in {"change.order.void", "change.order.rescope"}:
        assert preview.json()["named_decision"] and preview.json()["write_tier"] == "T2"
        assert preview.json()["expires_at"] is None
        assert (
            preview.json()["approval_token"]
            == preview.json()["command"]["payload"]["approval_token"]
        )
        assert "confirmation_token" not in preview.json()
        assert post(setup, command).status_code != 200
    else:
        assert "confirmation_token" in preview.json() and "approval_token" not in preview.json()
    prepared = preview.json()["command"]
    saved = post(setup, prepared)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    assert receipt["writer_id"] == str(setup.human)
    assert receipt["result"]["status"] == expected
    replay = post(setup, prepared)
    assert replay.status_code == 200 and replay.json()["id"] == receipt["id"]
    with Session(setup.admin) as s:
        current = s.scalar(select(ChangeCurrent).where(ChangeCurrent.change_id == request.id))
        row = s.get(ChangeRequestVersion, current.version_id)
        original = s.get(ChangeRequestVersion, row.previous_version_id)
        assert original.request_snapshot == request.model_dump(mode="json")
        assert current.revision == row.revision == 2
        assert row.request_snapshot["history"][-1]["note"] == payload["reason"]
        assert row.request_snapshot["history"][-1]["actor_id"] == str(setup.human)
        stored_receipt = s.get(Receipt, UUID(receipt["id"]))
        assert s.get(Confirmation, stored_receipt.confirmation_id).consumed
        for model in (Audit, Outbox):
            assert s.scalars(select(model).where(model.receipt_id == stored_receipt.id)).one()
        if case == "unknown":
            assert not row.request_snapshot["orders"] and not row.request_snapshot["assessments"]
        if case == "failed":
            assert not row.request_snapshot["orders"][-1]["verifications"]
        if case == "narrow":
            order = row.request_snapshot["orders"][-1]
            assert order["plan"] == request.orders[-1].plan.model_dump(mode="json")
            assert order["effectivity"] == original.request_snapshot["orders"][-1]["effectivity"]
            assert fully_effective(ChangeOrder.model_validate(order))
        if case == "expired_effective":
            assert not row.request_snapshot["orders"] and not row.request_snapshot["assessments"]
            assert row.request_snapshot["renewals"] == [
                dict(previous_revision=1, order_id=str(request.orders[-1].id), had_effectivity=True)
            ]
    if case == "expired_effective":
        withdrawal = cmd(
            setup, "change.request.withdraw", {**payload, "expected_change_revision": 2}
        )
        denied = post(setup, withdrawal, True)
        assert (
            denied.status_code == 409
            and denied.json()["detail"]["reason"] == "EFFECTIVITY_RECORDED"
        )


def test_receipt_and_pointer_roll_back_if_disposition_loses_source_basis(setup, definition):  # noqa: F811
    from sqlalchemy import event

    request, _ = historical(setup, definition[0], "request")
    value = cmd(
        setup,
        "change.request.withdraw",
        {"change_id": str(request.id), "expected_change_revision": 1, "reason": "Withdraw scope"},
    )
    preview = post(setup, value, True)
    assert preview.status_code == 200, preview.text
    command = preview.json()["command"]

    def simulate_writer_regression(mapper, connection, row):
        if row.change_id == request.id:
            row.required_source_read_set = [
                {**read, "expected_revision": 2} for read in row.required_source_read_set
            ]

    event.listen(ChangeRequestVersion, "before_insert", simulate_writer_regression)
    try:
        rejected = post(setup, command)
    finally:
        event.remove(ChangeRequestVersion, "before_insert", simulate_writer_regression)
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"
    with Session(setup.admin) as s:
        pointer = s.scalar(select(ChangeCurrent).where(ChangeCurrent.change_id == request.id))
        assert pointer.revision == 1
        assert (
            s.scalar(select(Receipt.id).where(Receipt.command_id == UUID(value["command_id"])))
            is None
        )
    replay = post(setup, command)
    assert replay.status_code == 200, replay.text
    assert replay.json()["subject_revision"] == 2


@pytest.mark.parametrize(
    ("case", "operation", "reason"),
    [
        ("implemented", "change.order.void", "IMPLEMENTATION_RECORDED"),
        ("signed", "change.order.reassess", "APPROVAL_ALREADY_RECORDED"),
    ],
)
def test_disposition_preserves_work(setup, definition, case, operation, reason):  # noqa: F811
    request, _ = historical(setup, definition[0], case)
    value = cmd(
        setup,
        operation,
        dict(change_id=str(request.id), expected_change_revision=1, reason="Revisit change"),
    )
    response = post(setup, value, True)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["reason"] == reason


@pytest.mark.parametrize("operation", ["change.order.void", "change.order.rescope"])
def test_signer_can_dispose_but_unsigned_requester_cannot(setup, operation):
    from copy import copy

    from projects.test_project_first_plan import create_definition

    source, _ = create_definition(setup, visibility="category")
    actor = copy(setup)
    actor.headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    for case, requester, signed in [
        ("expired", setup.peer, False),
        ("approved", setup.human, True),
    ]:
        request, item = historical(setup, source, case, requester=requester, visibility="category")
        payload = dict(
            change_id=str(request.id),
            expected_change_revision=1,
            reason="Correct the scope",
            visibility="category",
        )
        if operation == "change.order.rescope":
            payload.update(item_id=str(item.id), exclude_units=["batch:B"])
        preview = post(actor, cmd(actor, operation, payload), True)
        if not signed:
            assert preview.status_code == 403, preview.text
        else:
            assert preview.status_code == 200, preview.text
            saved = post(actor, preview.json()["command"])
            assert saved.status_code == 200, saved.text


@pytest.mark.parametrize("earlier_order", [False, True])
def test_publication_blocks_disposition_of_same_request(setup, definition, earlier_order):  # noqa: F811
    from pdos_next.domain.categories.products.freeze_models import DefinitionSignoff
    from pdos_next.domain.change.lifecycle import TRANSITION

    request, item = historical(setup, definition[0], "approved")
    change_control = {
        "change_request_id": str(request.id),
        "order_id": str(uuid4() if earlier_order else request.orders[-1].id),
    }
    # Import a legacy signed publication, even if the ECN has no implementation capture yet.
    with Session(setup.admin) as s, s.begin():
        s.execute(text("SET LOCAL session_replication_role = replica"))
        published = uuid4()
        s.add(
            DefinitionSignoff(
                id=published,
                definition_id=published,
                tenant_id=setup.tenant,
                category_id=setup.category,
                product_id=setup.product,
                project_id=request.scope.project_id,
                revision=2,
                operation="product.definition.publish",
                actor_id=setup.human,
                framework_id=uuid4(),
                body={"change_control": change_control},
                command={},
                confirmation_id=uuid4(),
                receipt_id=uuid4(),
            )
        )
    for op in ("change.order.void", "change.order.reassess", "change.order.rescope"):
        material = dict(
            change_id=str(request.id), expected_change_revision=1, reason="Review scope"
        )
        if op == "change.order.rescope":
            material.update(item_id=str(item.id), exclude_units=["batch:B"])
        with Session(setup.admin) as s:
            transition = s.scalar(
                TRANSITION,
                dict(
                    prior=request.model_dump(mode="json"),
                    operation=op,
                    material=material,
                    at=now(),
                    policy_until=None,
                ),
            )
            assert transition.get("error") == "DEFINITION_ALREADY_PUBLISHED"
        response = post(setup, cmd(setup, op, material), True)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["reason"] == "DEFINITION_ALREADY_PUBLISHED"
    unrelated, _ = historical(setup, definition[0], "approved")
    preview = post(
        setup,
        cmd(
            setup,
            "change.order.void",
            dict(change_id=str(unrelated.id), expected_change_revision=1, reason="Unrelated order"),
        ),
        True,
    )
    assert preview.status_code == 200, preview.text
