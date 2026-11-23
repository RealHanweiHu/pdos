"""One registered merge yields exact child receipts, with protected scope and atomic recovery."""

from copy import deepcopy
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.models import Receipt
from pdos_next.domain.projects.npi import derivations
from pdos_next.domain.projects.npi.derivation_models import WorkDerivation
from pdos_next.domain.projects.work.models import WorkTaskCurrent
from pdos_next.errors import DomainError
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import accepted, cmd


@pytest.mark.parametrize("protection", [None, "human_edit", "accepted"])
def test_registered_t0_merge_children_and_protection(setup, monkeypatch, protection):
    project, _, draft = planning(setup)
    helper = "evt_conditions"
    basis = deepcopy(draft["npi"]["tasks"]["task_evt"])
    draft["npi"]["tasks"][helper] = {**basis, "outcome_keys": [],
                                     "deliverable": "Fixed pump operating conditions"}
    draft["schedule"]["tasks"].append({
        "key": helper, "title": "Fix sourced operating conditions", "discipline": "engineering",
    })
    next(item for item in draft["schedule"]["tasks"]
         if item["key"] == "task_evt")["depends_on"] = [helper]
    f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management",
                    tool_groups=("plan",))
    f.store = KernelStore(setup.engine)

    def invocation(operation, arguments):
        model = model_for(f, operation, arguments)
        key = execution_key(f.scope.run_id, model.model_call_id, 0)
        source = WriteSource(skill=f.source.skill, model_call_id=model.model_call_id,
                             response_index=0)
        return lambda: f.adapter.execute(f.scope, operation, arguments, key, source=source)

    applied = invocation("work.plan.apply", {
        "project_id": project.project_id, "expected_project_revision": 2, "draft": draft,
    })()
    tasks = {}
    outputs = {
        "task_evt": {"key": "performance_report", "text": "Pump performance report",
                     "required": True},
        helper: {"key": "conditions", "text": "Operating conditions", "required": True},
    }
    for key in ("task_evt", helper):
        planned = next(row for row in applied["result"]["plan_tasks"] if row["key"] == key)
        tasks[key] = invocation("work.task.create", {
            "project_id": project.project_id,
            "plan_task": {"id": planned["id"], "revision": 2},
            "title": planned["key"], "goal": outputs[key]["text"], "outcomes": [outputs[key]],
            "sources": [], "reason": "Actual checked plan for synthetic pump work",
        })()["result"]["task_id"]
    source_revision = 1
    if protection == "human_edit":
        accepted(setup, cmd(setup, "work.task.revise", {
            "project_id": project.project_id, "task": {"id": tasks[helper], "revision": 1},
            "action": "edit", "goal": "Named human scope change", "sources": [],
            "reason": "Actual owner maintenance",
        }))
        source_revision = 2
    if protection == "accepted":
        invocation("work.task.assign", {
            "project_id": project.project_id, "task": {"id": tasks[helper], "revision": 1},
            "assignee_id": str(setup.peer), "recipient_id": str(setup.human), "sources": [],
            "reason": "Actual unique test-engineering role and named receiver",
        })()
        request = cmd(setup, "work.task.accept", {
            "project_id": project.project_id, "task": {"id": tasks[helper], "revision": 2},
            "sources": [], "reason": "Peer accepts with date pending",
        })
        route = f"/v1/categories/{setup.category}/commands"
        headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
        prepared = setup.client.post(route + "/preview", json=request, headers=headers)
        assert prepared.status_code == 200, prepared.text
        saved = setup.client.post(route, json=prepared.json()["command"], headers=headers)
        assert saved.status_code == 200, saved.text
        source_revision = 3
    merge = invocation("work.task.revise", {
        "project_id": project.project_id, "task": {"id": tasks["task_evt"], "revision": 1},
        "action": "merge", "merge_from": [{"id": tasks[helper], "revision": source_revision}],
        "title": "Pump performance and operating conditions",
        "outcomes": list(outputs.values()), "sources": [],
        "reason": "One registered qualified merge retains both deliverables",
    })
    if protection:
        with pytest.raises(DomainError) as rejected:
            merge()
        assert rejected.value.code == "CONFIRMATION_REQUIRED"
        with Session(setup.admin) as s:
            assert not s.scalar(select(WorkDerivation.id).where(
                WorkDerivation.project_id == UUID(project.project_id),
            ))
        return

    original = derivations.record

    def interrupted(*args):
        original(*args)
        raise RuntimeError("Synthetic restart after exact child receipt")

    with monkeypatch.context() as patch:
        patch.setattr(derivations, "record", interrupted)
        with pytest.raises(RuntimeError, match="Synthetic restart"):
            merge()
    with monkeypatch.context() as patch:
        patch.setattr(derivations, "record", lambda *_args: None)
        with pytest.raises(DBAPIError):
            merge()
    with Session(setup.admin) as s:
        heads = s.scalars(select(WorkTaskCurrent).where(
            WorkTaskCurrent.project_id == UUID(project.project_id),
        )).all()
        assert len(heads) == 2 and all(row.revision == 1 for row in heads)
        assert not s.scalar(select(WorkDerivation.id).where(
            WorkDerivation.project_id == UUID(project.project_id),
        ))
    receipt = merge()
    assert merge() == receipt
    children = receipt["result"]["derived_receipts"]
    assert len(children) == 1 and children[0]["task_id"] == tasks[helper]
    with Session(setup.admin) as s:
        fact = s.scalar(select(WorkDerivation).where(
            WorkDerivation.parent_receipt_id == UUID(receipt["id"]),
        ))
        assert fact.receipt_id == UUID(children[0]["id"]) and fact.run_id == f.scope.run_id
        child = s.get(Receipt, fact.receipt_id)
        assert child.agent_run_id == f.scope.run_id and child.actor_id == setup.agent
        target = s.scalar(select(WorkTaskCurrent).where(
            WorkTaskCurrent.task_id == UUID(tasks["task_evt"]),
        ))
        source = s.scalar(select(WorkTaskCurrent).where(
            WorkTaskCurrent.task_id == UUID(tasks[helper]),
        ))
        assert target.revision == 2 and target.state == "proposed"
        assert source.revision == 2 and source.state == "cancelled"
