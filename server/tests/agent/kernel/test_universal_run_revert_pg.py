"""P271 on real PostgreSQL: universal whole-run undo (`run_reverted_records`, s0_0989).

Verifies that:
- Reverting an AI run whose receipt is in ``UNIVERSAL_REVERT_OPERATIONS`` (e.g.
  ``work.external_wait.record``) records a ``run_reverted_records`` row, stamps
  ``agent_runs.reverted_at``, and hides the reverted draft from active reads.
- If a later receipt has touched the same subject after the run, ``ai.run.revert``
  refuses with 409 ``UNDO_BLOCKED_BY_DEPENDENCY``.
"""

from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Receipt, RunRevertedRecord
from pdos_next.core.run_revert import reverted_receipt_ids
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import digest
from tests.agent.kernel.test_public_run_revert import preview
from tests.agent.kernel.test_transactions import run


def _write_receipt(setup, *, run_id, operation, subject_type, subject_id, revision=1, actor=None):
    receipt_id = uuid4()
    with tenant_session(
        setup.admin,
        setup.tenant,
        actor_id=actor or setup.agent,
        requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.add(
            Receipt(
                id=receipt_id,
                tenant_id=setup.tenant,
                category_id=setup.category,
                product_id=setup.product,
                command_id=uuid4(),
                actor_id=actor or setup.agent,
                requester_id=setup.human,
                operation=operation,
                subject_type=subject_type,
                subject_id=subject_id,
                subject_revision=revision,
                visibility="category",
                request_digest=digest(str(uuid4())),
                intent_digest=digest(str(uuid4())),
                agent_run_id=run_id,
                result={"subject_id": str(subject_id), "revision": revision},
            )
        )
        s.flush()
    return receipt_id


def _finish(store, scope):
    with store.transaction(scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}


def test_universal_run_undo_records_reversion_and_hides_receipt(setup):
    verify_test_target(setup.admin)
    store, scope = run(setup, product_id=setup.product)
    wait_id = uuid4()
    orig_receipt = _write_receipt(
        setup,
        run_id=scope.run_id,
        operation="work.external_wait.record",
        subject_type="work_external_wait",
        subject_id=wait_id,
    )
    _finish(store, scope)

    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    assert {r["operation"] for r in candidate.json()["review"]["receipts"]} == {
        "work.external_wait.record"
    }
    done = setup.client.post(
        f"/v1/categories/{setup.category}/commands",
        headers=setup.headers,
        json=candidate.json()["command"],
    )
    assert done.status_code == 200, done.text
    result = done.json()
    assert len(result["result"]["reverted_records"]) == 1
    assert result["result"]["reverted_records"][0]["original_receipt_id"] == str(orig_receipt)

    with Session(setup.admin) as s:
        actual = s.get(AgentRun, scope.run_id)
        assert actual.reverted_at is not None
        records = s.scalars(
            select(RunRevertedRecord).where(
                RunRevertedRecord.tenant_id == setup.tenant,
                RunRevertedRecord.run_id == scope.run_id,
            )
        ).all()
        assert len(records) == 1
        assert records[0].original_receipt_id == orig_receipt
        assert records[0].revert_receipt_id == actual.revert_receipt_id
        assert records[0].subject_id == wait_id
        assert orig_receipt in reverted_receipt_ids(
            s, setup.tenant, operations=("work.external_wait.record",)
        )


def test_universal_run_undo_refuses_when_subject_changed_after_run(setup):
    verify_test_target(setup.admin)
    store, scope = run(setup, product_id=setup.product)
    issue_id = uuid4()
    _write_receipt(
        setup,
        run_id=scope.run_id,
        operation="quality.issue.create",
        subject_type="quality_issue",
        subject_id=issue_id,
        revision=1,
    )
    _finish(store, scope)
    # A human subsequently triaged the issue (new receipt on same subject).
    _write_receipt(
        setup,
        run_id=None,
        operation="quality.issue.triage",
        subject_type="quality_issue",
        subject_id=issue_id,
        revision=2,
        actor=setup.human,
    )

    refused = preview(setup, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text
