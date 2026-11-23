"""Dictionary-bound test skeletons preserve exact versions and missing methods."""

from copy import deepcopy

from tests.categories.preproject.test_material_commands_pg import parameter
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.npi.test_pump_project_pg import framework_command
from tests.projects.test_project_first_plan import accepted, cmd, post


def test_plan_consumes_dictionary_test_skeleton_and_rejects_replaced_version(setup):
    project, root, draft = planning(setup, initial=False)
    registered, _ = accepted(
        setup,
        framework_command(setup, "category.parameter.publish", parameter()),
    )
    info = setup.client.get(root + "/npi", headers=setup.headers).json()
    template = next(row for row in info["sources"] if row["ref"]["kind"] == "test_template")
    identity = registered["result"]["parameter_id"]
    assert template["ref"] == {
        "kind": "test_template", "id": identity, "revision": 1, "key": None,
    }
    assert template["value"]["method"] is None
    assert template["value"]["applicability"] == "requires_professional_review"
    assert set(template["value"]["missing_fields"]) == {
        "method", "standard_condition", "acceptance_criterion",
    }
    draft["npi"]["tasks"]["task_evt"]["sources"].append(template["ref"])
    request = cmd(setup, "work.plan.apply", {
        "project_id": project.project_id,
        "expected_project_revision": 1,
        "draft": draft,
    })
    assert post(setup, request, True).status_code == 200
    accepted(
        setup,
        framework_command(setup, "category.parameter.publish", parameter(
            parameter_id=identity,
            expected_current_version=1,
            method="Synthetic fixed microphone arrangement",
            change_note="Synthetic version two with an explicit method",
        )),
    )
    stale = post(setup, request, True)
    assert stale.status_code == 422, stale.text
    assert any(item["code"] == "SOURCE_OUTSIDE_BASIS" for item in stale.json()["detail"]["issues"])
    current = setup.client.get(root + "/npi", headers=setup.headers).json()
    updated = next(row for row in current["sources"] if row["ref"]["kind"] == "test_template")
    assert updated["ref"]["revision"] == 2
    assert updated["value"]["method"] == "Synthetic fixed microphone arrangement"
    revised = deepcopy(request)
    revised["payload"]["draft"]["npi"]["tasks"]["task_evt"]["sources"][-1] = updated["ref"]
    receipt, _ = accepted(setup, revised)
    assert receipt["operation"] == "work.plan.apply"
