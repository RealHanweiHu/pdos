"""D997: an NPI partial withdrawal keeps a run's external wait, and cannot delete it.

The run applies a generated plan (an NPI automatic operation) and records an external wait.
``ai.run.revert`` then takes the NPI partial path: the plan is withdrawn and the wait is
declared retained. A stray delete of the wait's Current in that same transaction must be
refused by ``require_external_wait_withdraw()`` (the receipt does not list it and is an NPI
partial withdrawal); without the stray delete the withdrawal commits and the wait stays.
"""

from hashlib import sha256
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.models import AgentRun
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.domain.projects.external_wait.models import ExternalWaitCurrent
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.projects.external_wait_pg.test_workflow import create_record
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import cmd, post


@pytest.mark.parametrize("listed", [False, True], ids=["unlisted", "listed_in_npi_receipt"])
def test_npi_partial_withdrawal_cannot_delete_the_runs_retained_wait(setup, monkeypatch, listed):
    """Unlisted: the receipt does not name the pointer. Listed: the NPI receipt even names it,
    so only the NPI-withdrawal exclusion of the guard can refuse the delete."""
    from pdos_next.core import run_revert

    project, _, draft = planning(setup, initial=False)
    f = fixture(
        setup,
        project_id=UUID(project.project_id),
        skill_key="work_management",
        tool_groups=("plan", "followup"),
    )
    f.store = KernelStore(setup.engine)

    def save(operation, arguments):
        model = model_for(f, operation, arguments)
        return f.adapter.execute(
            f.scope,
            operation,
            arguments,
            execution_key(f.scope.run_id, model.model_call_id, 0),
            source=WriteSource(
                skill=f.source.skill, model_call_id=model.model_call_id, response_index=0
            ),
        )

    save(
        "work.plan.apply",
        {"project_id": project.project_id, "expected_project_revision": 1, "draft": draft},
    )
    wait = save(
        "work.external_wait.record",
        {
            "project_id": project.project_id,
            "wait": None,
            "sources": [
                {
                    "kind": "artifact",
                    "id": f.arguments["artifact_id"],
                    "revision": 1,
                    "position": "line:1;quote_sha256:"
                    + sha256(b"Synthetic exact source").hexdigest(),
                }
            ],
            "reason": "按原文登记外部等待",
            "record": create_record(),
        },
    )
    wait_id = UUID(wait["result"]["wait_id"])
    with f.store.transaction(f.scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}

    request = cmd(setup, "ai.run.revert", {"run_id": str(f.scope.run_id)})
    preview = post(setup, request, True)
    assert preview.status_code == 200, preview.text
    retained = preview.json()["review"]["npi"]["retained"]
    assert any(item["receipt_id"] == wait["id"] for item in retained)
    original = preview.json()["command"]

    def current(session):
        return session.scalar(
            select(ExternalWaitCurrent).where(
                ExternalWaitCurrent.tenant_id == setup.tenant,
                ExternalWaitCurrent.wait_id == wait_id,
            )
        )

    real = run_revert.apply

    def stray(s, ctx, command, scope, payload):
        subject, kind, visibility = real(s, ctx, command, scope, payload)
        assert getattr(subject, "npi_prepared", None) is not None  # the NPI partial path
        s.delete(current(s))
        s.flush()
        if listed:
            subject.action_result["external_wait_changes"] = [
                {"wait_id": str(wait_id), "removed_revision": 1, "status": "withdrawn"}
            ]
        return subject, kind, visibility

    with monkeypatch.context() as patch:
        patch.setattr(run_revert, "apply", stray)
        failed = post(setup, original)
        assert failed.status_code == 422, failed.text
        assert failed.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"
    with Session(setup.admin) as session:
        assert current(session) is not None
        assert session.get(AgentRun, f.scope.run_id).revert_receipt_id is None

    saved = post(setup, original)
    assert saved.status_code == 200, saved.text
    with Session(setup.admin) as session:
        assert current(session) is not None  # retained by the partial withdrawal
