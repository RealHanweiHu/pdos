"""P276 / D934 on real PostgreSQL: no tombstone-only whole-run undo.

P271 reverted 14 draft T0 operations by writing ``run_reverted_records`` only; boards,
attention prompts, figures and 小Pai reads ignored that table, so the "reverted" record stayed
active while the revert returned 200. Until a reverse changes the subject's own state (D935),
``ai.run.revert`` refuses such a run with 409 ``UNDO_BLOCKED_BY_DEPENDENCY``, writes no
tombstone and leaves the run unreverted.
"""

from uuid import uuid4

import pytest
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


@pytest.mark.parametrize(
    ("operation", "subject_type"),
    [
        # No exempt write is left without a reverse (P282); any result the undo does not know
        # must still be refused honestly rather than tombstoned.
        ("category.parameter.publish", "category_parameter"),
    ],
)
def test_run_holding_a_draft_without_its_own_reverse_is_refused_honestly(
    setup, operation, subject_type
):
    verify_test_target(setup.admin)
    store, scope = run(setup, product_id=setup.product)
    _write_receipt(
        setup,
        run_id=scope.run_id,
        operation=operation,
        subject_type=subject_type,
        subject_id=uuid4(),
    )
    _finish(store, scope)

    refused = preview(setup, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text

    with Session(setup.admin) as s:
        assert s.get(AgentRun, scope.run_id).reverted_at is None
        assert not s.scalars(
            select(RunRevertedRecord).where(
                RunRevertedRecord.tenant_id == setup.tenant,
                RunRevertedRecord.run_id == scope.run_id,
            )
        ).all()
        assert not reverted_receipt_ids(s, setup.tenant, operations=(operation,))
