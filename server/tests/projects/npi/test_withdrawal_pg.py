"""Actual full and partial NPI withdrawal, with atomic retry and protected acceptance."""

from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.models import Receipt
from pdos_next.domain.projects.models import Project, ProjectTask
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import accepted, cmd, post


@pytest.mark.parametrize(
    "protect,mixed,pending_change",
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (True, False, True),
    ],
)
def test_generated_plan_task_and_stage_withdrawal_retains_actual_history(
    setup, monkeypatch, protect, mixed, pending_change
):
    project, root, draft = planning(setup, initial=False)
    proposal_id = None
    if mixed:
        from pdos_next.domain.categories.preproject.models import ProposalDecision

        with Session(setup.admin) as session:
            native = session.get(Project, UUID(project.project_id))
            proposal_id = session.get(ProposalDecision, native.g0_decision_id).proposal_id
    f = fixture(
        setup,
        project_id=UUID(project.project_id),
        proposal_id=proposal_id,
        skill_key="work_management", tool_groups=("plan",),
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

    applied = save(
        "work.plan.apply",
        {
            "project_id": project.project_id,
            "expected_project_revision": 1,
            "draft": draft,
        },
    )
    tasks = {}
    for planned in applied["result"]["plan_tasks"]:
        basis = draft["npi"]["tasks"][planned["key"]]
        outcomes = [{"key": key, "text": key, "required": True} for key in basis["outcome_keys"]]
        created = save(
            "work.task.create",
            {
                "project_id": project.project_id,
                "plan_task": {"id": planned["id"], "revision": 1},
                "title": planned["key"],
                "goal": basis["deliverable"],
                "outcomes": outcomes
                or [{"key": "deliverable", "text": basis["deliverable"], "required": True}],
                "sources": [],
                "reason": "Synthetic generated pump work",
            },
        )
        tasks[planned["key"]] = created["result"]["task_id"]
    save(
        "work.stage.adopt",
        {
            "project_id": project.project_id,
            "expected_project_revision": 2,
            "expected_governance_revision": 0,
            "template": "framework",
            "reason": "Adopt the checked synthetic framework",
        },
    )
    other_receipt = None
    if mixed:
        from types import SimpleNamespace

        from pdos_next.agent.session.model_binding import ModelBinding
        from pdos_next.agent.session.models import AgentEvent

        other = fixture(
            setup,
            artifact_id=UUID(f.arguments["artifact_id"]),
            project_id=UUID(project.project_id),
            proposal_id=proposal_id,
        )
        other.arguments["visibility"] = "private"
        skill = other.source.skill.model_copy(update={"load_event_id": uuid4()})
        with f.store.transaction(f.scope, lock=True) as (session, run):
            rows = list(session.scalars(select(AgentEvent).where(AgentEvent.run_id == run.id)))
            session.add(
                AgentEvent(
                    id=skill.load_event_id,
                    tenant_id=setup.tenant,
                    run_id=run.id,
                    sequence=max(row.sequence for row in rows) + 1,
                    body={
                        "type": "skill_loaded",
                        "key": skill.key,
                        "version": skill.version,
                        "digest": skill.digest,
                        "isolation": "main",
                    },
                )
            )
        binding = ModelBinding.model_validate(f.model.execution_binding)
        f.model = SimpleNamespace(
            execution_binding=binding.model_copy(
                update={
                    "loaded_skills": (*binding.loaded_skills, skill),
                }
            ).model_dump(mode="json")
        )
        model = model_for(f, "evidence.claim.record", other.arguments)
        other_receipt = f.adapter.execute(
            f.scope,
            "evidence.claim.record",
            other.arguments,
            execution_key(f.scope.run_id, model.model_call_id, 0),
            source=WriteSource(skill=skill, model_call_id=model.model_call_id, response_index=0),
        )
    protected_task = tasks["task_evt"]
    if protect:
        accepted(
            setup,
            cmd(
                setup,
                "work.task.assign",
                {
                    "project_id": project.project_id,
                    "task": {"id": protected_task, "revision": 1},
                    "assignee_id": str(setup.peer),
                    "recipient_id": str(setup.human),
                    "sources": [],
                    "reason": "Named receiver and actual test engineer",
                },
            ),
        )
        request = cmd(
            setup,
            "work.task.accept",
            {
                "project_id": project.project_id,
                "task": {"id": protected_task, "revision": 2},
                "sources": [],
                "reason": "Actual peer acceptance with date pending",
            },
        )
        headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
        route = f"/v1/categories/{setup.category}/commands"
        preview = setup.client.post(route + "/preview", headers=headers, json=request)
        assert preview.status_code == 200, preview.text
        result = setup.client.post(route, headers=headers, json=preview.json()["command"])
        assert result.status_code == 200, result.text
    if pending_change:
        from pdos_next.errors import DomainError

        protected_source = tasks["task_pvt"]
        with Session(setup.admin) as session:
            fixed = list(
                session.scalars(
                    select(WorkTaskVersion)
                    .join(
                        WorkTaskCurrent,
                        WorkTaskCurrent.version_id == WorkTaskVersion.id,
                    )
                    .where(
                        WorkTaskVersion.task_id.in_([UUID(protected_task), UUID(protected_source)])
                    )
                )
            )
        target = next(row for row in fixed if str(row.task_id) == protected_task)
        source = next(row for row in fixed if str(row.task_id) == protected_source)
        change = {
            "project_id": project.project_id,
            "task": {"id": protected_task, "revision": target.revision},
            "action": "merge",
            "merge_from": [{"id": protected_source, "revision": source.revision}],
            "outcomes": [*target.body["outcomes"], *source.body["outcomes"]],
            "sources": [],
            "reason": "Named pending scope review protects its original generated source",
        }
        accepted(
            setup,
            cmd(
                setup,
                "work.task.change.propose",
                {
                    "project_id": project.project_id,
                    "sources": [],
                    "reason": change["reason"],
                    "operation": "work.task.revise",
                    "request_key": str(uuid4()),
                    "change": change,
                },
            ),
        )
        with pytest.raises(DomainError) as protected:
            save(
                "work.task.revise",
                {
                    "project_id": project.project_id,
                    "task": {"id": protected_source, "revision": source.revision},
                    "action": "edit",
                    "goal": "AI edit during named review",
                    "sources": [],
                    "reason": "Synthetic forbidden automatic scope change",
                },
            )
        assert protected.value.code == "CONFIRMATION_REQUIRED"
    request = cmd(setup, "ai.run.revert", {"run_id": str(f.scope.run_id)})
    preview = post(setup, request, True)
    assert preview.status_code == 200, preview.text
    body = preview.json()["review"]["npi"]
    assert bool(body["retained"]) == (protect or mixed)
    if mixed:
        assert any(item["receipt_id"] == other_receipt["id"] for item in body["retained"])
    assert bool(body["withdraw_plan_id"]) != protect
    original = preview.json()["command"]
    if not protect:
        from pdos_next.domain.projects.npi import withdrawal

        real = withdrawal.apply

        def interrupted(*args):
            real(*args)
            raise RuntimeError("Synthetic interruption after all domain changes")

        with monkeypatch.context() as patch:
            patch.setattr(withdrawal, "apply", interrupted)
            with pytest.raises(RuntimeError, match="Synthetic interruption"):
                post(setup, original)
        with Session(setup.admin) as s:
            assert s.get(Project, UUID(project.project_id)).current_plan_id == UUID(
                applied["subject_id"]
            )
            assert not s.scalar(
                select(Receipt.id).where(
                    Receipt.command_id == UUID(original["command_id"]),
                )
            )
    saved = post(setup, original)
    assert saved.status_code == 200, saved.text
    assert post(setup, original).json()["id"] == saved.json()["id"]
    changes = saved.json()["result"]["npi_changes"]
    if mixed:
        from pdos_next.core.models import Claim

        with Session(setup.admin) as s:
            kept = s.get(Claim, UUID(other_receipt["subject_id"]))
            assert kept.status == "active" and kept.revision == other_receipt["subject_revision"]
        assert any(
            item["receipt_id"] == other_receipt["id"]
            for item in saved.json()["result"]["retained_items"]
        )
    assert any(change["kind"] == "stage_setup" for change in changes)
    current_governance = setup.client.get(root + "/governance", headers=setup.headers)
    assert current_governance.status_code == 200, current_governance.text
    assert current_governance.json()["stages"] == []
    reading = setup.client.get(
        f"/v1/categories/{setup.category}/agent-runs/{f.scope.run_id}",
        headers=setup.headers,
    )
    assert reading.status_code == 200, reading.text
    assert reading.json()["revert_result"]["receipt_id"] == saved.json()["id"]
    assert reading.json()["revert_result"]["npi_changes"] == changes
    with Session(setup.admin) as s:
        p = s.get(Project, UUID(project.project_id))
        assert p.revision == 3
        assert (p.current_plan_id == UUID(applied["subject_id"])) == protect
        current = s.scalars(
            select(WorkTaskVersion)
            .join(
                WorkTaskCurrent,
                WorkTaskCurrent.version_id == WorkTaskVersion.id,
            )
            .where(WorkTaskVersion.project_id == p.id)
        ).all()
        by_task = {str(row.task_id): row for row in current}
        if protect:
            assert by_task[protected_task].state == "accepted"
            if pending_change:
                assert by_task[protected_source].revision == source.revision
                assert any(
                    "具名变更" in item["reason"]
                    for item in saved.json()["result"]["retained_items"]
                )
            assert any(
                item["operation"] == "work.plan.apply"
                for item in saved.json()["result"]["retained_items"]
            )
        else:
            assert all(row.state == "cancelled" for row in current)
    if not protect:
        fresh = deepcopy(draft)
        fresh["expected_project_revision"] = 3
        replacement, _ = accepted(
            setup,
            cmd(
                setup,
                "work.plan.apply",
                {
                    "project_id": project.project_id,
                    "expected_project_revision": 3,
                    "draft": fresh,
                },
            ),
        )
        assert replacement["subject_revision"] == 2
        with Session(setup.admin) as s:
            planned = s.scalar(
                select(ProjectTask).where(
                    ProjectTask.plan_id == UUID(replacement["subject_id"]),
                    ProjectTask.key == "task_evt",
                )
            )
        f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management",
                    tool_groups=("plan",))
        f.store = KernelStore(setup.engine)
        regenerated = save(
            "work.task.create",
            {
                "project_id": project.project_id,
                "plan_task": {"id": str(planned.id), "revision": 2},
                "title": "Regenerated performance verification",
                "goal": "Fresh checked pump evidence",
                "outcomes": [
                    {"key": "performance_report", "text": "Pump performance", "required": True}
                ],
                "sources": [],
                "reason": "Fresh business intent after named withdrawal",
            },
        )
        assert regenerated["result"]["task_id"] != protected_task
