"""P277 D961c. Actual draft and publication revisions and named retirements."""

from copy import copy

import pytest
from projects.activity_pg.test_activity import assert_activity_receipts
from projects.test_project_first_plan import accepted, cmd, post

from manufacturing.preparation_transactions import fixtures as draft
from manufacturing.preparation_transactions.test_transactions import reference, save

from . import publication_pg_helpers as helper
from .publication_pg_helpers import publication_case  # noqa: F401


@pytest.mark.parametrize(
    "kind", ["successor", "manufacturing_baseline", "manufacturing_publication"]
)
def test_baseline_lifecycle(publication_case, kind):  # noqa: F811
    work = publication_case
    helper.import_authority(work, work.setup.human)
    baseline = helper.save_drafts(work)
    if kind == "successor":
        sign, _ = helper.prepare_publication(work, helper.publication_payload(work))
        original_publication = post(work.setup, sign)
        assert original_publication.status_code == 200, original_publication.text
        wi = draft.payload(
            work, "work_instruction", previous=work.documents["work_instruction"], revision=2
        )
        wi["visibility"] = "category"
        _, _, current = save(work, draft.inputs(work, "work_instruction", wi))
        old_publication = helper.publication(work, original_publication.json())
        assert old_publication["source_status"] == "needs_recheck"
        value = draft.payload(
            work,
            "manufacturing_baseline",
            previous=baseline,
            revision=2,
            documents={
                "work_instruction": reference(current),
                "control_plan": reference(work.documents["control_plan"]),
            },
        )
        value["visibility"] = "category"
        _, _, successor = save(work, draft.inputs(work, "manufacturing_baseline", value))
        assert (
            successor["series_id"] == baseline["series_id"]
            and successor["previous_id"] == baseline["id"]
        )
        return
    target = baseline
    if kind == "manufacturing_publication":
        command, _ = helper.prepare_publication(work, helper.publication_payload(work))
        receipt = post(work.setup, command)
        assert receipt.status_code == 200, receipt.text
        target = helper.publication(work, receipt.json())
    reason = "生产工艺切换，保留旧批次的签名记录"
    request = cmd(
        work.setup,
        "release.lifecycle.record",
        {
            "project_id": str(work.project_id),
            "kind": kind,
            "id": target["id"],
            "revision": target["revision"],
            "action": "retire",
            "reason": reason,
        },
    )
    outsider = work.setup.client.post(
        f"/v1/categories/{work.setup.category}/commands/preview",
        headers=helper.headers(work, work.setup.peer),
        json=request,
    )
    assert outsider.status_code == 403, outsider.text
    signer = work.setup
    if kind == "manufacturing_publication":
        original = post(work.setup, request, preview=True)
        assert original.status_code == 200 and original.json()["named_decision"]
        helper.import_authority(work, work.setup.peer)
        signer = copy(work.setup)
        signer.headers = helper.headers(work, work.setup.peer)
    saved, confirmed = accepted(signer, request)
    assert post(signer, confirmed).json() == saved
    denied = post(
        work.setup,
        cmd(
            work.setup,
            "release.lifecycle.record",
            {
                key: value
                for key, value in confirmed["payload"].items()
                if key != "approval_token"
            },
        ),
        preview=True,
    )
    assert denied.status_code == 409, denied.text
    viewed = (
        helper.publication(work, target)
        if kind == "manufacturing_publication"
        else draft.fixed(work, kind, work.draft_receipts[kind])
    )
    assert not viewed["is_current"] and viewed["source_status"] == "retired"
    assert viewed["disposition"]["receipt_id"] == saved["id"]
    (item,) = assert_activity_receipts(work.setup, work.project_id, [saved])
    label = "制造准备基线" if kind == "manufacturing_baseline" else "制造发布记录"
    assert item["summary"] == f"退役了{label}"
    if kind == "manufacturing_publication":
        assert viewed["disposition"]["actor_id"] == str(work.setup.peer)
