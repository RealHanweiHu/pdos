"""A certified change requires named review before real adoption of both new configurations."""

# ruff: noqa: F401, F811 -- imported PG fixtures
from datetime import datetime

import pytest
from builds.start.test_transactions import import_authority
from delivery.test_product_certificates_pg import certificate
from originals.test_original_security import parsed, security_work, uploaded
from projects.test_project_first_plan import accepted, cmd, post

from tests.d47_support import confirmed

from . import approved_configuration_helpers as helper
from . import test_transactions as change
from .test_approved_configuration_implementation_chain import (
    accepted_work,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)
from .test_native_field_completion_chain import run_native_field_completion


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
def test_certified_order_requires_a_reasoned_named_decision(
    security_work, quality_work, monkeypatch
):
    work = quality_work
    artifact = parsed(security_work, uploaded(security_work, visibility="category"))
    confirmed(work.setup, certificate(work.setup, {"sheet": str(artifact)}, work.config))
    for kind in ("duty", "qualification"):
        import_authority(
            work,
            "regulatory",
            kind,
            subject_id=str(work.engineer.human),
            operations=["change.order.approve"],
            external_id=f"cert-review-{kind}",
        )

    def confirm_scope(work, change_id, report, items):
        current, _ = change.current(work, change_id)
        order = current["request_snapshot"]["orders"][-1]
        assert current["status"] == "review"
        assert set(order["required_disciplines"]) == {"engineering", "manufacturing", "regulatory"}
        assert len(order["approvals"]) == 2
        common = dict(
            change_id=change_id, expected_change_revision=current["revision"], visibility="category"
        )
        sample = work.samples[0]
        attempt = cmd(
            work.setup,
            "change.effectivity.record",
            {
                **common,
                "item_id": str(items[0].id),
                "lot": {"id": str(sample["lot_id"]), "revision": 1},
                "sample_refs": [{"id": str(sample["id"]), "revision": 1, "kind": "sample"}],
            },
        )
        pending = post(work.setup, attempt, True)
        assert pending.status_code == 409 and pending.json()["detail"]["reason"] == (
            "NAMED_DECISION_REQUIRED"
        ), pending.text
        reviewed, _ = helper.inputs(
            work,
            work.engineer,
            "change.order.approve",
            {
                **common,
                "discipline": "regulatory",
                "review_decision": "no_recertification_needed",
                "text": "Mounting change preserves the conditions of the fixed CE report.",
                "expires_at": None,
                "sources": [report.model_dump(mode="json")],
            },
        )
        receipt, prepared = accepted(work.engineer, reviewed)
        assert prepared["payload"]["approval_token"] and receipt["writer_id"] == str(
            work.engineer.human
        )

    change_id = run_native_field_completion(work, monkeypatch, before_approved=confirm_scope)
    current, _ = change.current(work, change_id)
    order = current["request_snapshot"]["orders"][-1]
    decision = next(a for a in order["approvals"] if a["discipline"] == "regulatory")
    assert decision["review_decision"] == "no_recertification_needed"
    assert decision["actor_id"] == str(work.engineer.human)
    assert decision["content_digest"] == order["content_digest"]
    assert current["status"] == "closed" and len(order["effectivity"]) == 2
    for adopted in order["effectivity"]:
        assert adopted["stage"] == "effective" and adopted["outcome"] == "succeeded"
        assert datetime.fromisoformat(adopted["received_at"]) >= datetime.fromisoformat(
            decision["at"]
        )
