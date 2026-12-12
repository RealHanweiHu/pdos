"""Named CAPA maintenance against real problem versions and receipts."""

# ruff: noqa: F401, F811 -- pytest fixture dependencies
import pytest
from builds.start.test_transactions import import_authority
from projects.activity_pg.test_activity import assert_activity_receipts
from projects.test_project_first_plan import accepted, cmd, post

from pdos_next.domain.builds.professional_authority.service import OPERATION_ROLES

from .fixtures import (
    accepted_work,
    fixed_issue,
    followup_integration_contract,
    followup_work,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)


@pytest.mark.parametrize("followup_work", ["prior_executor"], indirect=True)
@pytest.mark.parametrize(
    "operation", ["quality.capa.action.reassign", "quality.issue.close_no_action"]
)
def test_named_capa_disposition(followup_work, operation):
    work = followup_work
    prior = fixed_issue(work)
    payload = {
        "issue_id": str(work.issue_id),
        "expected_issue_revision": prior.revision,
        "reason": "复核发现测量夹具编号录入有误",
    }
    for kind in ("duty", "qualification") if operation in OPERATION_ROLES else ():
        import_authority(
            work,
            "quality",
            kind,
            subject_id=str(work.quality.human),
            operations=[operation],
            purposes=[prior.purpose],
            external_id=f"case-{work.issue_id}-{kind}",
        )
    if operation.endswith("reassign"):
        payload.update(action_id=work.actions[0]["id"], executor_id=str(work.quality.human))
    request = cmd(work.quality, operation, payload)
    if operation.endswith("close_no_action"):
        refused = post(work.quality, request)
        assert refused.status_code == 409 and "NAMED_APPROVAL_REQUIRED" in refused.text, (
            refused.text
        )
        preview = post(work.quality, request, preview=True).json()
        assert preview["named_decision"] and preview["expires_at"] is None
    receipt, confirmed = accepted(work.quality, request)
    assert post(work.quality, confirmed).json() == receipt
    assert_activity_receipts(work.quality, prior.project_id, [receipt], hidden_from=work.setup.peer)
    saved = fixed_issue(work)
    assert saved.previous_issue_version_id == prior.id and saved.writer_id == work.quality.human
    assert saved.reason == payload["reason"] and receipt["operation"] == operation
    if operation.endswith("reassign"):
        assert saved.issue_snapshot["capa"]["actions"][0]["executor_id"] == str(work.quality.human)
        for actor in (work.quality, work.setup):
            notes = work.setup.client.get("/v1/personal/notifications", headers=actor.headers)
            assert notes.status_code == 200, notes.text
            assert any(
                item["reason"] == "capa.action_reassigned"
                and item["subject_id"] == str(prior.project_id)
                for item in notes.json()["items"]
            )
    else:
        assert (
            saved.status == "closed"
            and saved.issue_snapshot["closure"]["text"] == payload["reason"]
        )
        assert saved.issue_snapshot["capa"]["effectiveness"] is None
