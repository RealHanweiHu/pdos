"""A real checked replacement plan precedes T1 or qualified T0 task splitting."""

from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.run_store import KernelStore
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import accepted, cmd, post


@pytest.mark.parametrize("automated", [False, True])
def test_checked_split_retains_original_and_new_work_facts(setup, automated):
    project, _, draft = planning(setup, initial=False)
    f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management",
                    tool_groups=("plan",))
    f.store = KernelStore(setup.engine)
    bootstrap = Bootstrap(setup.engine)

    def adopt(value, revision):
        candidate = bootstrap.prepare_candidate(
            f.scope, f.registry.get("work.plan.apply"),
            {"project_id": project.project_id, "expected_project_revision": revision,
             "draft": value}, str(uuid4()),
        )
        command = deepcopy(candidate["command"])
        command["payload"]["draft"]["execution_recipient_id"] = str(setup.human)
        return accepted(setup, command)[0]

    first = adopt(draft, 1)
    revised = deepcopy(draft)
    revised.update(expected_project_revision=2, base_plan_id=first["subject_id"])
    original = revised["npi"]["tasks"].pop("task_evt")
    original_task = next(item for item in revised["schedule"]["tasks"] if item["key"] == "task_evt")
    revised["schedule"]["tasks"] = [
        item for item in revised["schedule"]["tasks"] if item["key"] != "task_evt"
    ]
    for item in revised["schedule"]["tasks"]:
        item["depends_on"] = ["evt_report" if key == "task_evt" else key
                              for key in item.get("depends_on", ())]
    for key, title, outcomes, predecessors in (
        ("evt_equipment", "Prepare sourced test equipment", [], []),
        ("evt_observations", "Split raw performance observations", [], ["evt_equipment"]),
        ("evt_report", "Split sourced performance report", original["outcome_keys"],
         ["evt_observations"]),
    ):
        revised["schedule"]["tasks"].append({
            **deepcopy(original_task), "key": key, "title": title, "depends_on": predecessors,
        })
        revised["npi"]["tasks"][key] = {
            **deepcopy(original), "deliverable": title, "outcome_keys": outcomes,
        }
    revised["npi"]["milestones"]["evt"] = "evt_report"
    second = adopt(revised, 2)
    root = f"/v1/categories/{setup.category}/products/{setup.product}/project-work"

    def work():
        response = setup.client.get(root + f"?project_id={project.project_id}",
                                    headers=setup.headers)
        assert response.status_code == 200, response.text
        return {row["checked_plan_source"]["key"]: row for row in response.json()["tasks"]}

    tasks = work()
    previous = tasks["task_evt"]
    targets = [tasks["evt_observations"], tasks["evt_report"]]
    payload = {
        "project_id": project.project_id, "task": {"id": previous["id"],
                                                    "revision": previous["revision"]},
        "action": "split", "split_into": [
            {"id": row["id"], "revision": row["revision"]} for row in targets
        ], "sources": [],
        "reason": "The checked replacement plan separates observations and report",
    }
    missing = deepcopy(payload)
    other = tasks["evt_equipment"]
    missing["split_into"][1] = {"id": other["id"], "revision": other["revision"]}
    rejected = post(setup, cmd(setup, "work.task.revise", missing), True)
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "MISSING_REQUIRED_EVIDENCE"
    if automated:
        model = model_for(f, "work.task.revise", payload)
        key = execution_key(f.scope.run_id, model.model_call_id, 0)
        source = WriteSource(skill=f.source.skill, model_call_id=model.model_call_id,
                             response_index=0)
        receipt = f.adapter.execute(f.scope, "work.task.revise", payload, key, source=source)
        replayed = f.adapter.execute(f.scope, "work.task.revise", payload, key, source=source)
        assert replayed == receipt
    else:
        receipt, request = accepted(setup, cmd(setup, "work.task.revise", payload))
        assert post(setup, request).json()["id"] == receipt["id"]
    after = work()
    assert after["task_evt"]["state"] == "cancelled"
    assert after["task_evt"]["cancellation"]["split_into"] == payload["split_into"]
    assert after["task_evt"]["goal"] == previous["goal"]
    assert after["task_evt"]["sources"] == previous["sources"]
    assert after["evt_observations"]["state"] == targets[0]["state"]
    assert after["evt_report"]["state"] == targets[1]["state"]
    assert after["evt_report"]["split_from"] == [{
        "id": previous["id"], "revision": receipt["subject_revision"],
    }]
    assert second["subject_id"] != first["subject_id"]
