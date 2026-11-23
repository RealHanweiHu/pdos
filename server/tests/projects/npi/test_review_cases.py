"""Unreviewed fixtures exercise the real checker without granting qualification."""

import json
from pathlib import Path

from pdos_next.domain.projects.npi.rules import Framework, PlanBasis, applicable, check, path_for
from pdos_next.domain.projects.schemas import PlanProposePayload
from pdos_next.schemas.planning.plan import PlanTask

ROOT = Path(__file__).resolve().parents[4] / "docs/reports/evidence/mainline-a-20261116"


def test_twelve_offline_review_plans_match_deterministic_rules_and_keep_scores_unsigned():
    package = json.loads((ROOT / "plan-review-cases.synthetic.json").read_text())
    assert package["synthetic"] is True and package["formal_reviewed"] is False
    assert len(package["cases"]) == 12
    assert {case["project_type"] for case in package["cases"]} == {"new_product", "derivative"}
    assert {case["expected_path"] for case in package["cases"]} == {"light", "full"}
    for case in package["cases"]:
        PlanProposePayload.model_validate(
            {
                key: case[key]
                for key in ("project_id", "expected_project_revision", "reason", "schedule", "npi")
            }
        )
        framework = Framework.model_validate(
            json.loads((ROOT / case["framework_fixture"]).read_text())["framework"]
        )
        path = path_for(case["definition"]["facts"], force_full=case["force_full_g0"])
        assert path == case["expected_path"]
        stages, outcomes, _ = applicable(framework, case["definition"]["facts"], path)
        basis = PlanBasis.model_validate(case["npi"])
        sources = {source.ref for task in basis.tasks.values() for source in task.sources}
        issues = check(
            stages=stages,
            outcomes=outcomes,
            tasks=[PlanTask.model_validate(task) for task in case["schedule"]["tasks"]],
            basis=basis,
            sources=sources,
            role_keys=case["role_members"].keys(),
        )
        assert issues == case["expected_check_issues"], case["id"]
        assert all(task["duration_min_minutes"] is None for task in case["schedule"]["tasks"])
        assert case["review"]["reviewer_id"] is None
        assert case["review"]["conclusion"] is None
        assert all(score is None for score in case["review"]["scores"].values())
    failed = next(case for case in package["cases"] if case["id"] == "SYN-NPI-10")
    assert {issue["code"] for issue in failed["expected_check_issues"]} >= {
        "DEPENDENCY_CYCLE",
        "REDLINE_UNCOVERED",
    }
