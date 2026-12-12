"""Customer sample goes through the real named T2 and manual receipt common groups."""

from uuid import uuid4

from builds.start.test_transactions import approved, import_authority, view
from delivery.test_customer_acceptance_pg import record as acceptance_command
from originals.test_original_security import parsed, security_work, uploaded  # noqa: F401
from sqlalchemy import text
from sqlalchemy.orm import Session
from verification.handoff.fixtures import (
    artifact,
    handoff_work,  # noqa: F401
    known_configuration,  # noqa: F401
    operational_work,  # noqa: F401
    ready_work,  # noqa: F401
)

from manufacturing.external_handoff_transactions.harness import (
    _inputs,
    _reading,
    _root,
    _send,
    _source,
)
from pdos_next.core.models import now
from pdos_next.domain.manufacturing.external_handoff.schemas import ReceiptOriginal
from tests.d47_support import confirmed as confirm_command
from tests.d47_support import get
from tests.d47_support import preview as acceptance_preview

OP = "customer.sample.send"


def test_sample_authorization_and_manual_unknown_reconciliation(handoff_work, security_work):  # noqa: F811
    w = handoff_work
    setup = w.setup
    project = w.config["project"]
    allocation = w.samples[0]["allocation_id"]
    with Session(setup.admin) as s:
        facts = s.scalar(
            text("SELECT external_sample_material(:t,:p,:j,:s)"),
            {"t": setup.tenant, "p": setup.product, "j": project, "s": allocation},
        )

    def source(body):
        row = artifact(setup, body)
        return _source(row["artifact_id"], body)

    scope = {"lots": [facts["lot"]], "quantity": facts["quantity"], "unit": facts["unit"]}
    declaration = dict(
        project_id=project,
        sample_allocation=facts["allocation"],
        goodjob_customer_number="SYN-27",
        visibility="category",
        subject_config=facts["configuration"],
        release_scope=scope,
        destination={"system": "customer", "recipient_id": "A"},
        external_id="SYN-001",
        sources=[source("客户样品合成登记")],
        reason="合成登记",
    )
    _, missing = _inputs(
        w,
        OP,
        {**declaration, "sample_allocation": {"id": str(uuid4()), "revision": 1}},
        expected=409,
    )
    assert missing["code"] == "SOURCE_STALE"
    unsigned, candidate = _inputs(w, OP, declaration)
    assert not candidate["authority"]["authorized"]
    attempted = _send(w, unsigned, preview=True)
    assert attempted.status_code == 200
    assert _send(w, attempted.json()["command"]).status_code in (403, 409)
    for kind in ("duty", "qualification"):
        import_authority(
            w,
            "engineering",
            kind,
            operations=[OP],
            purposes=["customer_sample"],
            external_id=f"sample-{kind}",
        )
    command, material = _inputs(w, OP, declaration)
    assert material["authority"]["authorized"], material["authority"]
    preview = _send(w, command, preview=True)
    assert preview.status_code == 200, preview.text
    confirmed = preview.json()["command"]
    response = _send(w, confirmed)
    assert response.status_code == 200, response.text
    replay = _send(w, confirmed)
    assert replay.status_code == 200 and replay.json()["id"] == response.json()["id"]
    handoff = _reading(w, response.json()["subject_id"])
    endpoint = _root(w) + "/external-handoffs"
    for params, expected in (
        ({"project_id": project}, []),
        ({"project_id": project, "operation": OP}, [handoff["id"]]),
    ):
        page = setup.client.get(endpoint, params=params, headers=setup.headers)
        assert page.status_code == 200, page.text
        assert [r["id"] for r in page.json()["items"]] == expected
    assert handoff["package"] is None and handoff["network_send"] is False
    assert handoff["intent"]["packet"]["sample_allocation"] == facts["allocation"]
    sheet = parsed(security_work, uploaded(security_work, visibility="category"))
    send_ref = {"id": handoff["id"], "revision": 1}
    material = {"build_id": w.build_id, "sheet": str(sheet)}
    for customer, reference, expected_error in (
        ("SYN-27", {**send_ref, "revision": 2}, "SOURCE_UNAVAILABLE"),
        ("OTHER", send_ref, "VALIDATION_FAILED"),
    ):
        invalid = acceptance_command(
            setup,
            material,
            customer={"label": "客户甲", "goodjob_id": customer},
            send_ref=reference,
        )
        assert acceptance_preview(setup, invalid).json()["code"] == expected_error
    acceptance, _ = confirm_command(
        setup,
        acceptance_command(
            setup,
            material,
            customer={"label": "客户 A", "goodjob_id": "SYN-27"},
            send_ref=send_ref,
        ),
    )
    listed = get(setup, f"builds/{w.build_id}/customer-acceptances").json()["items"]
    assert acceptance["id"] and listed[0]["send_ref"] == send_ref
    prior = None
    for outcome in ("unknown", "succeeded"):
        original = dict(
            schema_version="pdos-external-receipt-v1",
            handoff={"id": handoff["id"], "revision": 1},
            intent={"id": handoff["intent"]["id"], "revision": 1},
            destination=declaration["destination"],
            external_id=declaration["external_id"],
            manifest_sha256=handoff["authorization"]["manifest_sha256"],
            release_scope=scope,
            stage="sent",
            outcome=outcome,
            reconciles=prior,
            occurred_at=now().isoformat(),
            external_receipt_id=str(uuid4()),
        )
        record, material = _inputs(
            w,
            "integration.receipt.record",
            dict(
                handoff=original["handoff"],
                intent=original["intent"],
                source=source(ReceiptOriginal.model_validate(original).model_dump_json()),
                reason="具名手工对账",
            ),
        )
        assert material["candidate"]["issuer"]["subject_id"] == str(setup.human)
        result = _send(w, record)
        assert result.status_code == 200, result.text
        prior = {"id": result.json()["subject_id"], "revision": 1}
    latest = _reading(w, handoff["id"])
    assert latest["as_of"]["receipt_count"] == 2
    assert latest["reading"]["sent"]["state"] == "succeeded"
    assert latest["reading"]["accepted"]["state"] == "not_recorded"
    engineering = next(
        row
        for row in view(w)["authorizations"]
        if row["id"] == facts["authorizations"]["engineering"]["id"]
    )
    approved(w, "engineering", action="revoke", previous=engineering)
    _, stale = _inputs(w, OP, declaration, expected=409)
    assert stale["code"] == "SOURCE_STALE"
