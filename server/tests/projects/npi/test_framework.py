from types import SimpleNamespace
from uuid import uuid4

from pdos_next.domain.projects.npi.rules import (
    PATH_FIELDS,
    Framework,
    PlanBasis,
    applicable,
    attributes,
    check,
    path_for,
)
from pdos_next.schemas.planning.plan import PlanTask


def test_stage_filters_follow_transitive_dependencies_in_unsorted_plans():
    from pdos_next.domain.projects.npi.task_details import fixed

    proposal = SimpleNamespace(
        input_snapshot={
            "npi": {
                "basis": {
                    "tasks": {
                        "first": {"outcome_keys": []},
                        "last": {"outcome_keys": ["report"]},
                        "middle": {"outcome_keys": []},
                    }
                },
                "checked": {
                    "outcomes": [{"key": "report", "stage": "evt"}],
                    "assignments": {"first": None, "last": None, "middle": None},
                },
            }
        },
        forecast={
            "tasks": [
                {"key": "middle", "depends_on": ["first"]},
                {"key": "first", "depends_on": []},
                {"key": "last", "depends_on": ["middle"]},
            ]
        },
    )
    assert all(row["stage_keys"] == ["evt"] for row in fixed(proposal).values())


def test_conflicting_or_unknown_definition_fields_cannot_select_light_path():
    specs = [{"key": key, "availability": "known", "text": "否"} for key in PATH_FIELDS]
    assert path_for(attributes({"specs": specs})) == "light"
    for extra in (
        {"key": "has_battery", "availability": "known", "text": "是"},
        {"key": "has_battery", "availability": "unknown", "text": "否"},
        {"key": "has_battery", "availability": "known", "text": "待核对"},
    ):
        contradictory = [*specs, extra, specs[0]]
        assert path_for(attributes({"specs": contradictory})) == "full"


FRAMEWORK = {
    "stages": [
        {"key": "planning", "name": "规划", "node": "G1"},
        {"key": "evt", "name": "EVT", "node": "样机验证"},
        {"key": "dvt", "name": "DVT", "node": "可靠性验证"},
        {"key": "pvt", "name": "PVT", "node": "试产评审"},
        {"key": "mp", "name": "移交", "node": "首批放行"},
    ],
    "outcomes": [
        {
            "key": "specification_freeze",
            "stage": "planning",
            "name": "冻结规格",
            "role": "product_manager",
        },
        {
            "key": "performance_report",
            "stage": "evt",
            "name": "泵性能报告",
            "role": "test_engineering",
        },
        {
            "key": "certification_report",
            "stage": "dvt",
            "name": "认证报告",
            "role": "certification",
            "when_any": ["needs_new_certification"],
            "redline": True,
        },
        {
            "key": "eol_test_capability",
            "stage": "pvt",
            "name": "EOL 测试能力",
            "role": "quality",
            "redline": True,
        },
        {
            "key": "first_production_release",
            "stage": "mp",
            "name": "首批量产放行",
            "role": "quality",
            "redline": True,
        },
    ],
    "metrics": [
        {
            "key": "functional_pass_rate",
            "stage": "evt",
            "name": "主要功能通过率",
            "minimum_percent": 95,
        },
    ],
}


def test_paths_and_applicability_use_only_fixed_definition_facts():
    facts = dict.fromkeys(PATH_FIELDS, False)
    assert path_for(facts) == "light"
    assert path_for(facts, force_full=True) == "full"
    assert all(path_for(facts | {field: None}) == "full" for field in PATH_FIELDS)
    assert all(path_for(facts | {field: True}) == "full" for field in PATH_FIELDS)
    stages, outcomes, metrics = applicable(Framework.model_validate(FRAMEWORK), facts, "light")
    assert [stage.key for stage in stages] == ["planning", "prototype_validation", "pvt", "mp"]
    assert {outcome.key for outcome in outcomes if outcome.redline} == {
        "eol_test_capability",
        "first_production_release",
    }
    assert metrics[0].stage == "prototype_validation"
    _, unknown, _ = applicable(Framework.model_validate(FRAMEWORK), {}, "full")
    assert "certification_report" in {outcome.key for outcome in unknown}


def test_invalid_plan_localizes_cycle_redline_source_and_duration():
    stages, outcomes, _ = applicable(Framework.model_validate(FRAMEWORK), {}, "full")
    framework_id = uuid4()
    basis = PlanBasis.model_validate(
        {
            "framework_id": framework_id,
            "framework_revision": 2,
            "tasks": {
                "spec": {
                    "role": "product_manager",
                    "deliverable": "完整规格",
                    "outcome_keys": ["specification_freeze"],
                    "sources": [
                        {
                            "kind": "framework_outcome",
                            "id": str(framework_id),
                            "revision": 1,
                            "key": "specification_freeze",
                        }
                    ],
                },
            },
            "milestones": {"planning": "spec"},
        }
    )
    checks = check(
        stages=stages,
        outcomes=outcomes,
        tasks=[
            PlanTask(
                key="spec",
                title="起草规格",
                discipline="npi",
                depends_on=("spec",),
                duration_min_minutes=30,
                duration_max_minutes=30,
                estimate_source="unsupported",
            )
        ],
        basis=basis,
        role_keys={"product_manager"},
        sources={("framework_outcome", str(framework_id), 2, "specification_freeze")},
    )
    assert ("REDLINE_UNCOVERED", "eol_test_capability") in {(v["code"], v["key"]) for v in checks}
    assert {"DEPENDENCY_CYCLE", "SOURCE_OUTSIDE_BASIS", "DURATION_UNSUPPORTED"} <= {
        value["code"] for value in checks
    }


def test_p142_collaborative_roles_human_and_historical_durations_and_starter_review_roles():
    from pdos_next.domain.projects.npi.starter import STARTERS, starter

    for project_type in sorted(STARTERS):
        doc = starter(project_type)
        assert doc.get("definition_review_roles") == [
            "mechanical",
            "electronics",
            "quality",
            "process_factory",
        ]
    new_keys = {item["key"] for item in starter("new_product")["outcomes"]}
    assert {"initial_process_fixture_plan", "pfmea_fixture_acceptance"} <= new_keys

    stages, outcomes, _ = applicable(Framework.model_validate(FRAMEWORK), dict.fromkeys(PATH_FIELDS, False), "light")
    framework_id = uuid4()
    src = lambda key: [{"kind": "framework_outcome", "id": str(framework_id), "revision": 1, "key": key}]
    # Contributing role ("electronics") may share outcome_keys with accountable role ("product_manager"),
    # while missing the accountable role triggers OUTCOME_ROLE_MISMATCH.
    basis = PlanBasis.model_validate(
        {
            "framework_id": framework_id,
            "framework_revision": 1,
            "tasks": {
                "spec_contrib": {
                    "role": "electronics",
                    "deliverable": "硬件接口规格输入",
                    "outcome_keys": ["specification_freeze"],
                    "sources": src("specification_freeze"),
                },
                "spec_owner": {
                    "role": "product_manager",
                    "deliverable": "完整规格冻结包",
                    "outcome_keys": ["specification_freeze"],
                    "sources": src("specification_freeze"),
                },
                "perf": {
                    "role": "test_engineering",
                    "deliverable": "性能测试报告",
                    "outcome_keys": ["performance_report"],
                    "sources": src("performance_report"),
                },
                "eol": {
                    "role": "quality",
                    "deliverable": "EOL 验收",
                    "outcome_keys": ["eol_test_capability"],
                    "sources": src("eol_test_capability"),
                },
                "mp_rel": {
                    "role": "quality",
                    "deliverable": "首批放行",
                    "outcome_keys": ["first_production_release"],
                    "sources": src("first_production_release"),
                },
            },
            "milestones": {
                "planning": "spec_owner",
                "prototype_validation": "perf",
                "pvt": "eol",
                "mp": "mp_rel",
            },
        }
    )
    authorized = {
        ("framework_outcome", str(framework_id), 1, key)
        for key in ("specification_freeze", "performance_report", "eol_test_capability", "first_production_release")
    }
    roles = {"electronics", "product_manager", "test_engineering", "quality"}
    plan_tasks = [
        PlanTask(
            key="spec_contrib",
            title="电子规格输入",
            discipline="engineering",
            depends_on=(),
            duration_min_minutes=120,
            duration_max_minutes=240,
            estimate_source="human_estimate",
        ),
        PlanTask(
            key="spec_owner",
            title="规格汇总冻结",
            discipline="npi",
            depends_on=("spec_contrib",),
            duration_min_minutes=60,
            duration_max_minutes=180,
            estimate_source="category_historical",
        ),
        PlanTask(key="perf", title="样机测试", discipline="npi", depends_on=("spec_owner",)),
        PlanTask(key="eol", title="EOL 验证", discipline="npi", depends_on=("perf",)),
        PlanTask(key="mp_rel", title="量产放行", discipline="npi", depends_on=("eol",)),
    ]
    # Automated T0 cannot self-claim human_estimate; human confirmation allows it alongside category_historical.
    auto_issues = check(
        stages=stages,
        outcomes=outcomes,
        tasks=plan_tasks,
        basis=basis,
        sources=authorized,
        role_keys=roles,
        estimates={("category_historical_outcome", "specification_freeze"): (60, 180)},
        allow_human_estimate=False,
    )
    assert auto_issues == [{"code": "DURATION_UNSUPPORTED", "key": "spec_contrib"}]
    human_issues = check(
        stages=stages,
        outcomes=outcomes,
        tasks=plan_tasks,
        basis=basis,
        sources=authorized,
        role_keys=roles,
        estimates={("category_historical_outcome", "specification_freeze"): (60, 180)},
        allow_human_estimate=True,
    )
    assert human_issues == []
