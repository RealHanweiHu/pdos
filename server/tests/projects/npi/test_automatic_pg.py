"""Actual registered NPI domain writes with synthetic model ledgers and qualification."""

from copy import deepcopy
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from g0_fixture import create_g0_project
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.domain_bindings.host import BoundHost
from pdos_next.agent.governance.skill_quality import counts
from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.models import TenantAdministrator, TenantSkillEnablement
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Receipt
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.schemas import PlanApplyPayload
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.errors import DomainError
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.projects.npi.test_framework import FRAMEWORK
from tests.projects.npi.test_pump_project_pg import framework_command
from tests.projects.test_project_first_plan import accepted, cmd


def publish_framework(setup):
    with Session(setup.admin) as s, s.begin():
        if not s.scalar(
            select(TenantAdministrator.id).where(
                TenantAdministrator.tenant_id == setup.tenant,
                TenantAdministrator.principal_id == setup.human,
            )
        ):
            s.add(
                TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True)
            )
    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "expected_framework_revision": 0,
                "framework": deepcopy(FRAMEWORK),
                "reason": "Synthetic T0 framework",
            },
        ),
    )
    accepted(
        setup,
        framework_command(
            setup,
            "work.framework.publish",
            {
                "project_type": "new_product",
                "expected_framework_revision": 1,
                "framework_id": draft["subject_id"],
                "action": "publish",
                "reason": "Synthetic publication",
            },
        ),
    )


def planning(setup, *, initial=True):
    publish_framework(setup)
    project = create_g0_project(setup)
    root = f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project.project_id}"
    team = setup.client.get(root + "/team", headers=setup.headers).json()
    assigned = setup.client.post(
        root + "/team",
        headers=setup.headers,
        json={
            "expected_revision": team["revision"],
            "request_key": str(uuid4()),
            "changes": [
                {
                    "action": "set_roles",
                    "principal_id": str(setup.peer),
                    "roles": [{"key": "test_engineering"}],
                }
            ],
        },
    )
    assert assigned.status_code == 200, assigned.text
    info = setup.client.get(root + "/npi", headers=setup.headers).json()
    tasks, basis, milestones = [], {}, {}
    for stage in info["stages"]:
        outcomes = [item for item in info["outcomes"] if item["stage"] == stage["key"]]
        if not outcomes:
            continue
        key = "task_" + stage["key"]
        tasks.append({"key": key, "title": outcomes[0]["name"], "discipline": "npi"})
        basis[key] = {
            "role": outcomes[0]["role"],
            "deliverable": outcomes[0]["name"],
            "outcome_keys": [item["key"] for item in outcomes],
            "sources": [
                {
                    "kind": "framework_outcome",
                    "id": info["framework"]["id"],
                    "revision": info["framework"]["revision"],
                    "key": item["key"],
                }
                for item in outcomes
            ],
        }
        milestones[stage["key"]] = key
    draft = {
        "project_id": project.project_id,
        "expected_project_revision": 1,
        "execution_recipient_id": str(setup.human),
        "reason": "Synthetic checked plan",
        "schedule": {
            "start": "2026-11-18T01:00:00Z",
            "tasks": tasks,
            "calendar": {
                "version": "synthetic@1",
                "timezone": "UTC",
                "working_weekdays": [0],
                "intervals": [{"start_minute": 0, "end_minute": 60}],
            },
        },
        "npi": {
            "framework_id": info["framework"]["id"],
            "framework_revision": info["framework"]["revision"],
            "tasks": basis,
            "milestones": milestones,
        },
    }
    # A real one-confirmation record fixes the receiver before qualified maintenance.
    if not initial:
        draft.pop("execution_recipient_id")
        return project, root, draft
    PlanApplyPayload.model_validate(
        {
            "project_id": project.project_id,
            "expected_project_revision": 1,
            "draft": draft,
        }
    )
    first, _ = accepted(
        setup,
        cmd(
            setup,
            "work.plan.apply",
            {
                "project_id": project.project_id,
                "expected_project_revision": 1,
                "draft": draft,
            },
        ),
    )
    draft["expected_project_revision"] = 2
    draft["base_plan_id"] = first["subject_id"]
    return project, root, draft


def test_six_limited_t0_operations_replay_and_protect_human_acceptance(setup):
    project, root, draft = planning(setup)
    f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management",
                    tool_groups=("plan",))
    f.store = KernelStore(setup.engine)
    bootstrap = Bootstrap(setup.engine)
    bootstrap.route = lambda *_: f.route
    f.host = BoundHost(
        f.store,
        replace(bootstrap.adapters(), route_for=lambda _: f.route, tool_registry=f.registry),
    )

    def save(operation, arguments):
        model = model_for(f, operation, arguments)
        source = WriteSource(
            skill=f.source.skill, model_call_id=model.model_call_id, response_index=0
        )
        key = execution_key(f.scope.run_id, model.model_call_id, 0)
        result = f.adapter.execute(f.scope, operation, arguments, key, source=source)
        assert f.adapter.execute(f.scope, operation, arguments, key, source=source) == result
        return result

    skill = f.catalog.configuration("work_management")
    assert f.host.qualified(f.scope, skill, "work.plan.apply")
    # NPI exempts a prompt-only change, but the dated-history contract changes the skill.
    from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
    from pdos_next.agent.kernel.prompts import HISTORY_RECALL_VERSION

    candidate_skill = SkillCatalog(prompt_version=HISTORY_RECALL_VERSION).configuration(skill.key)
    assert not f.host.qualified(f.scope, candidate_skill, "work.plan.apply")
    arguments = {"project_id": project.project_id, "expected_project_revision": 2, "draft": draft}
    applied = save("work.plan.apply", arguments)
    assert applied["agent_run_id"] == str(f.scope.run_id)
    assert applied["result"]["npi_write_tier"] == "T0"
    target = next(item for item in applied["result"]["plan_tasks"] if item["key"] == "task_evt")
    created = save(
        "work.task.create",
        {
            "project_id": project.project_id,
            "plan_task": {"id": target["id"], "revision": 2},
            "title": "Synthetic pump performance",
            "goal": "Versioned performance evidence",
            "outcomes": [
                {"key": "performance_report", "text": "Pump performance", "required": True}
            ],
            "sources": [],
            "reason": "Synthetic NPI execution",
        },
    )
    task_id = created["result"]["task_id"]
    assigned = save(
        "work.task.assign",
        {
            "project_id": project.project_id,
            "task": {"id": task_id, "revision": 1},
            "assignee_id": str(setup.peer),
            "recipient_id": str(setup.human),
            "sources": [],
            "reason": "Unique actual test engineering role",
        },
    )
    assert assigned["agent_run_id"] == str(f.scope.run_id)
    revised = save(
        "work.task.revise",
        {
            "project_id": project.project_id,
            "task": {"id": task_id, "revision": 2},
            "action": "edit",
            "goal": "Versioned flow and pressure performance evidence",
            "sources": [],
            "reason": "Synthetic scope maintenance before acceptance",
        },
    )
    assert revised["subject_revision"] == 3
    # D400: the owner's cockpit counts these 小Pai writes in its read-only duty summary.
    from tests.projects.cockpit_pg.test_cockpit import read_overview

    duty = read_overview(setup, setup.product, UUID(project.project_id), setup.human)[
        "agent_duty"
    ]
    counted = {item["operation"]: item["count"] for item in duty["items"]}
    assert counted.get("work.task.create") == 1 and counted.get("work.task.assign") == 1
    assert counted.get("work.task.revise") == 1
    assert duty["total"] == sum(counted.values()) and duty["counts_as_todo"] is False
    assert all(item["runs"] == 1 for item in duty["items"])
    adopted = save(
        "work.stage.adopt",
        {
            "project_id": project.project_id,
            "expected_project_revision": 3,
            "expected_governance_revision": 0,
            "template": "framework",
            "reason": "Adopt the fixed checked framework",
        },
    )
    stage = next(item for item in adopted["result"]["stages"] if item["key"] == "evt")
    bound = save(
        "work.stage.milestone.bind",
        {
            "project_id": project.project_id,
            "expected_project_revision": 3,
            "expected_governance_revision": 1,
            "stage_id": stage["id"],
            "task_key": "task_evt",
            "reason": "Bind the checked stage predecessor",
        },
    )
    assert bound["agent_run_id"] == str(f.scope.run_id)
    request = cmd(
        setup,
        "work.task.accept",
        {
            "project_id": project.project_id,
            "task": {"id": task_id, "revision": 3},
            "sources": [],
            "reason": "Synthetic assignee accepts with date pending",
        },
    )
    headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    route = f"/v1/categories/{setup.category}/commands"
    preview = setup.client.post(route + "/preview", headers=headers, json=request)
    assert preview.status_code == 200, preview.text
    accepted_task = setup.client.post(route, headers=headers, json=preview.json()["command"])
    assert accepted_task.status_code == 200, accepted_task.text
    with pytest.raises(DomainError) as error:
        save(
            "work.task.revise",
            {
                "project_id": project.project_id,
                "task": {"id": task_id, "revision": 4},
                "action": "cancel",
                "sources": [],
                "reason": "Must preserve human acceptance",
            },
        )
    assert error.value.code == "CONFIRMATION_REQUIRED"
    assert error.value.detail["reason"] == "npi_automatic_scope"
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.human,
        requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        quality = counts(s, setup.tenant, skill.key, skill.version, f.route.version, None)
        assert quality.writes_window == 6 and quality.writes_changed == 0
        assert quality.framework_window == 1 and quality.framework_failed == 0
    change = cmd(
        setup,
        "work.task.revise",
        {
            "project_id": project.project_id,
            "task": {"id": task_id, "revision": 4},
            "action": "edit",
            "goal": "Assignee confirms revised pump evidence scope",
            "sources": [],
            "reason": "Synthetic human modification with original promise retained",
        },
    )
    changed_preview = setup.client.post(route + "/preview", headers=headers, json=change)
    assert changed_preview.status_code == 200, changed_preview.text
    changed = setup.client.post(route, headers=headers, json=changed_preview.json()["command"])
    assert changed.status_code == 200, changed.text
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.human,
        requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        quality = counts(s, setup.tenant, skill.key, skill.version, f.route.version, None)
        assert quality.writes_window == 6 and quality.writes_changed == 3
    with Session(setup.admin) as s, s.begin():
        s.get(TenantSkillEnablement, f.qualification.id).qualification_revoked = True
    assert not f.host.qualified(f.scope, skill, "work.plan.apply")
    with Session(setup.admin) as s:
        rows = s.scalars(select(Receipt).where(Receipt.agent_run_id == f.scope.run_id)).all()
        assert len(rows) == 6
        assert all(row.actor_id == setup.agent and row.confirmation_id is None for row in rows)
        current = s.scalar(
            select(WorkTaskVersion)
            .join(
                WorkTaskCurrent,
                WorkTaskCurrent.version_id == WorkTaskVersion.id,
            )
            .where(WorkTaskVersion.task_id == UUID(task_id))
        )
        assert current.state == "accepted" and current.actor_id == setup.peer
        assert s.get(Project, UUID(project.project_id)).current_plan_id == UUID(
            applied["subject_id"]
        )
