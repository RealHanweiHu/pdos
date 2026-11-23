"""T1 adoption preserves authorship without transferring human decision authority."""

from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.models import Receipt
from pdos_next.domain.projects.npi.origin_models import PlanAdoption
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.errors import DomainError
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import accepted, cmd, post


@pytest.mark.parametrize("human_edit", [False, True])
def test_adopted_candidate_is_ai_authored_and_human_edits_remain_protected(setup, human_edit):
    project, root, draft = planning(setup, initial=False)
    f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management",
                    tool_groups=("plan",))
    f.store = KernelStore(setup.engine)
    bootstrap = Bootstrap(setup.engine)
    candidate = bootstrap.prepare_candidate(
        f.scope, f.registry.get("work.plan.apply"),
        {"project_id": project.project_id, "expected_project_revision": 1, "draft": draft},
        str(uuid4()),
    )
    command = deepcopy(candidate["command"])
    command["payload"]["draft"]["execution_recipient_id"] = str(setup.human)
    applied, original = accepted(setup, command)
    assert applied["agent_run_id"] == str(f.scope.run_id)
    assert applied["writer_id"] == str(setup.human)
    assert applied["result"]["writer_id"] == str(setup.agent)
    assert applied["result"]["confirmed_by"] == str(setup.human)
    assert post(setup, original).json()["id"] == applied["id"]
    with Session(setup.admin) as s:
        adoption = s.scalar(select(PlanAdoption).where(
            PlanAdoption.plan_id == UUID(applied["subject_id"]),
        ))
        assert adoption is not None
        assert "confirmation_token" not in adoption.command["payload"]
        rows = s.scalars(
            select(WorkTaskVersion).join(
                WorkTaskCurrent, WorkTaskCurrent.version_id == WorkTaskVersion.id,
            ).where(WorkTaskVersion.project_id == UUID(project.project_id))
        ).all()
        selected = next(
            row for row in rows if row.source_basis["npi_plan_task"]["key"] == "task_evt"
        )
        task_id, revision = str(selected.task_id), selected.revision
        child = s.get(Receipt, selected.receipt_id)
        assert child.actor_id == setup.human
        assert child.agent_run_id == f.scope.run_id
        assert child.result["adoption_id"] == str(adoption.id)
    arguments = {
        "project_id": project.project_id,
        "task": {"id": task_id, "revision": revision},
        "action": "edit", "goal": "Same fixed outputs, clearer synthetic verification scope",
        "sources": [], "reason": "Maintain the adopted generated task",
    }
    if human_edit:
        edited, _ = accepted(setup, cmd(setup, "work.task.revise", arguments))
        arguments["task"]["revision"] = edited["subject_revision"]
        arguments["goal"] = "AI proposal after the actual human scope edit"
    model = model_for(f, "work.task.revise", arguments)

    def maintain():
        return f.adapter.execute(
            f.scope, "work.task.revise", arguments,
            execution_key(f.scope.run_id, model.model_call_id, 0),
            source=WriteSource(
                skill=f.source.skill, model_call_id=model.model_call_id, response_index=0,
            ),
        )

    if human_edit:
        with pytest.raises(DomainError) as rejected:
            maintain()
        assert rejected.value.code == "CONFIRMATION_REQUIRED"
    else:
        maintained = maintain()
        assert maintained["writer_id"] == str(setup.agent)
    revert = cmd(setup, "ai.run.revert", {"run_id": str(f.scope.run_id)})
    preview = post(setup, revert, True)
    assert preview.status_code == 200, preview.text
    assert bool(preview.json()["review"]["npi"]["retained"]) == human_edit
    result = post(setup, preview.json()["command"])
    assert result.status_code == 200, result.text
    assert result.json()["result"]["npi_changes"]
    current = setup.client.get(root + "/governance", headers=setup.headers)
    assert current.status_code == 200, current.text


def test_changed_candidate_cannot_forge_registered_authorship(setup, monkeypatch):
    from pdos_next.agent.session.models import AgentEvent, AgentRun
    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.projects.npi import origins

    project, _, draft = planning(setup, initial=False)
    f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management",
                    tool_groups=("plan",))
    bootstrap = Bootstrap(setup.engine)
    candidate = bootstrap.prepare_candidate(
        f.scope, f.registry.get("work.plan.apply"),
        {"project_id": project.project_id, "expected_project_revision": 1, "draft": draft},
        str(uuid4()),
    )
    altered = deepcopy(candidate["command"])
    altered["payload"]["draft"]["reason"] = "A different human planning intent"

    def forged(session, _ctx, _project, command):
        event = session.scalar(select(AgentEvent).where(
            AgentEvent.run_id == f.scope.run_id,
            AgentEvent.body["type"].astext == "npi_plan_candidate",
        ))
        return event, session.get(AgentRun, f.scope.run_id), origins.normalized(command)

    monkeypatch.setattr(origins, "candidate", forged)
    preview = post(setup, altered, True)
    assert preview.status_code == 200, preview.text
    rejected = post(setup, preview.json()["command"])
    assert rejected.status_code == 422, rejected.text
    with Session(setup.admin) as s:
        assert s.get(Project, UUID(project.project_id)).current_plan_id is None
        assert not s.scalar(select(Receipt.id).where(Receipt.agent_run_id == f.scope.run_id))
        assert not s.scalar(select(PlanAdoption.id).where(PlanAdoption.run_id == f.scope.run_id))
