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

    stages, outcomes, _ = applicable(
        Framework.model_validate(FRAMEWORK), dict.fromkeys(PATH_FIELDS, False), "light"
    )
    framework_id = uuid4()

    def src(key):
        return [{"kind": "framework_outcome", "id": str(framework_id), "revision": 1, "key": key}]

    # Contributing role may share outcome_keys with accountable role;
    # missing the accountable role triggers OUTCOME_ROLE_MISMATCH.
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
        for key in (
            "specification_freeze",
            "performance_report",
            "eol_test_capability",
            "first_production_release",
        )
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
    # Automated T0 cannot self-claim human_estimate; human confirmation allows it.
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


def test_p152_category_presets_custom_attributes_and_blueprint_pruning():
    from pdos_next.domain.projects.npi.rules import applicable_blueprints, attributes, path_for
    from pdos_next.domain.projects.npi.starter import PRESET_CATALOG, presets
    from pdos_next.domain.projects.team.roles import DEFAULT_ROLES

    valid_roles = {key for key, _ in DEFAULT_ROLES}
    assert {item["key"] for item in PRESET_CATALOG} == {
        "smart_appliance",
        "iot_connected",
        "structural_accessory",
        "regulated_safety",
        "portable_inflator",
    }
    for kind in ("new_product", "derivative"):
        entries = presets(kind)
        assert len(entries) == 5
        for entry in entries:
            fw = Framework.model_validate(entry["framework"])
            assert fw.activation_mode == "stage_gated"
            assert len(fw.task_blueprints) >= 4
            assert {o.role for o in fw.outcomes} <= valid_roles
            assert {bp.role for bp in fw.task_blueprints} <= valid_roles

    # Custom category attribute drives full/light path & bridges pruned blueprint dependencies
    custom_fw = Framework.model_validate(
        {
            "activation_mode": "stage_gated",
            "custom_attributes": [
                {"key": "has_laser_radar", "name": "含激光雷达", "affects_full_path": True},
            ],
            "stages": [
                {"key": "planning", "name": "策划", "node": "G1"},
                {"key": "evt", "name": "工程验证", "node": "G2"},
                {"key": "dvt", "name": "设计验证", "node": "G3"},
                {"key": "pvt", "name": "试产验证", "node": "G4"},
                {"key": "mp", "name": "量产导入", "node": "G5"},
            ],
            "outcomes": [
                {
                    "key": "specification_freeze",
                    "stage": "planning",
                    "name": "规格书",
                    "role": "product_manager",
                },
                {
                    "key": "lidar_cal",
                    "stage": "evt",
                    "name": "雷达标定",
                    "role": "electronics",
                    "when_any": ["has_laser_radar"],
                },
                {
                    "key": "sys_test",
                    "stage": "dvt",
                    "name": "整机联调",
                    "role": "test_engineering",
                },
                {
                    "key": "eol_test_capability",
                    "stage": "pvt",
                    "name": "产线终检能力",
                    "role": "quality",
                    "redline": True,
                },
                {
                    "key": "first_production_release",
                    "stage": "mp",
                    "name": "首批放行",
                    "role": "quality",
                    "redline": True,
                },
            ],
            "metrics": [],
            "task_blueprints": [
                {
                    "key": "t_spec",
                    "title": "规格编制",
                    "stage": "planning",
                    "discipline": "npi",
                    "role": "product_manager",
                    "deliverable": "规格书",
                    "outcome_keys": ["specification_freeze"],
                    "depends_on": [],
                    "min_days": 2,
                    "max_days": 4,
                },
                {
                    "key": "t_lidar",
                    "title": "雷达标定验证",
                    "stage": "evt",
                    "discipline": "engineering",
                    "role": "electronics",
                    "deliverable": "雷达报告",
                    "outcome_keys": ["lidar_cal"],
                    "depends_on": ["t_spec"],
                    "min_days": 3,
                    "max_days": 5,
                    "when_any": ["has_laser_radar"],
                },
                {
                    "key": "t_sys",
                    "title": "整机系统测试",
                    "stage": "dvt",
                    "discipline": "engineering",
                    "role": "test_engineering",
                    "deliverable": "整机报告",
                    "outcome_keys": ["sys_test"],
                    "depends_on": ["t_lidar"],
                    "min_days": 4,
                    "max_days": 6,
                },
            ],
        }
    )
    def spec_item(key: str, flag: bool) -> dict:
        return {"key": key, "availability": "known", "text": "true" if flag else "false"}

    all_false_specs = [spec_item(k, False) for k in (*PATH_FIELDS, "has_laser_radar")]
    facts_light = attributes({"specs": all_false_specs}, custom_fw)
    path_light = path_for(facts_light, extra_path_fields=custom_fw.extra_path_fields)
    assert path_light == "light"
    bps_light = applicable_blueprints(custom_fw, facts_light, path_light)
    assert [bp.key for bp in bps_light] == ["t_spec", "t_sys"]
    # Pruned t_lidar bridges directly to t_spec, and dvt remaps to prototype_validation
    assert bps_light[1].depends_on == ("t_spec",)
    assert bps_light[1].stage == "prototype_validation"

    facts_full = attributes(
        {
            "specs": [
                *[spec_item(k, False) for k in PATH_FIELDS],
                spec_item("has_laser_radar", True),
            ]
        },
        custom_fw,
    )
    assert path_for(facts_full, extra_path_fields=custom_fw.extra_path_fields) == "full"


def test_p153_deterministic_plan_compiler_passes_framework_check_and_stage_gating():
    from datetime import UTC, datetime

    from pdos_next.domain.projects.npi.execution import _allowed_stages
    from pdos_next.domain.projects.npi.rules import BUILTIN_ATTRIBUTES, blueprint_estimates
    from pdos_next.domain.projects.npi.spine import compile_standard_plan
    from pdos_next.domain.projects.npi.starter import presets
    from pdos_next.domain.projects.npi.task_details import fixed
    from pdos_next.domain.projects.planning.scheduling import schedule
    from pdos_next.domain.projects.team.roles import DEFAULT_ROLES
    from pdos_next.schemas.planning import Calendar, ScheduleInput, WorkInterval

    valid_roles = {key for key, _ in DEFAULT_ROLES}
    cal = Calendar(
        key="test",
        version="v1",
        timezone="Asia/Shanghai",
        working_weekdays=(0, 1, 2, 3, 4),
        intervals=(WorkInterval(start_minute=540, end_minute=1020),),
    )

    for entry in presets("new_product"):
        fw_id = uuid4()
        def_id = str(uuid4())
        fw = Framework.model_validate(entry["framework"])
        all_attr_keys = [k for k, _, _ in BUILTIN_ATTRIBUTES] + [
            a.key for a in fw.custom_attributes
        ]
        for spec_flag in (False, True):
            definition = {
                "id": def_id,
                "revision": 1,
                "specs": [
                    {
                        "key": k,
                        "availability": "known",
                        "text": "true" if spec_flag else "false",
                    }
                    for k in all_attr_keys
                ],
            }
            open_item_id = str(uuid4())
            compiled = compile_standard_plan(
                framework_id=fw_id,
                framework_revision=1,
                framework_doc=entry["framework"],
                definition=definition,
                g0_open_items=[{"id": open_item_id, "title": "核实关键器件交期", "note": None}]
                if spec_flag
                else [],
                start_at=datetime(2026, 11, 23, 1, 0, tzinfo=UTC),
            )
            basis = PlanBasis.model_validate(compiled["npi"])
            sched_in = ScheduleInput(
                start=datetime.fromisoformat(compiled["start_utc"]),
                calendar=cal,
                tasks=tuple(PlanTask.model_validate(t) for t in compiled["tasks"]),
            )
            forecast = schedule(sched_in).model_dump(mode="json")
            assert forecast["earliest_finish"] is not None
            assert forecast["latest_finish"] is not None

            facts = {k: spec_flag for k in all_attr_keys}
            stages, outcomes, _ = applicable(fw, facts, compiled["path"])
            sources = (
                {("framework_outcome", str(fw_id), 1, o.key) for o in outcomes}
                | {("definition", def_id, 1, None)}
                | ({("g0_open_item", open_item_id, 1, None)} if spec_flag else set())
            )
            issues = check(
                stages=stages,
                outcomes=outcomes,
                tasks=sched_in.tasks,
                basis=basis,
                sources=sources,
                role_keys=valid_roles,
                estimates=blueprint_estimates(fw, facts, compiled["path"]),
                allow_human_estimate=True,
            )
            assert issues == [], f"{entry['key']} ({compiled['path']}) failed: {issues}"

            # Verify stage-gated task assignment metadata & progressive unlocking
            checked = {
                "activation_mode": fw.activation_mode,
                "stages": [s.model_dump(mode="json") for s in stages],
                "outcomes": [o.model_dump(mode="json") for o in outcomes],
                "assignments": dict.fromkeys(basis.tasks, None),
            }
            details = fixed(
                SimpleNamespace(
                    input_snapshot={"npi": {"basis": compiled["npi"], "checked": checked}},
                    forecast=forecast,
                )
            )
            stage_0 = _allowed_stages(checked, 0)
            assert stage_0 == {"planning"}
            unlocked_0 = [k for k, row in details.items() if row["primary_stage"] in stage_0]
            assert len(unlocked_0) >= 1
            assert len(unlocked_0) < len(details)
            stage_1 = _allowed_stages(checked, 1)
            assert stages[1].key in stage_1
            assert _allowed_stages({**checked, "activation_mode": "all"}, 0) is None


def test_d684_cross_project_role_capacity_and_d681_g0_goal_constraints():
    from datetime import date

    from pdos_next.domain.projects.npi.continuation import GOAL
    from pdos_next.domain.projects.team.capacity import aggregate_role_capacity

    assert "UTC" in GOAL
    assert "framework_blueprint" in GOAL
    assert "687" in GOAL

    res = aggregate_role_capacity(
        role_labels={"electronics": "电子", "certification": "认证", "mechanical": "结构"},
        role_headcounts={"electronics": 1, "mechanical": 2},
        tasks=[
            {
                "project_id": "p1",
                "project_name": "车载充气泵 A1",
                "task_key": "pcb_a1",
                "task_title": "主板原理图与 PCB",
                "role": "electronics",
                "earliest_start": "2026-11-23T01:00:00Z",
                "latest_finish": "2026-11-28T09:00:00Z",
                "duration_max_minutes": 30 * 60,
            },
            {
                "project_id": "p2",
                "project_name": "便携气垫泵 B2",
                "task_key": "pcb_b2",
                "task_title": "射频与电源板改版",
                "role": "electronics",
                "earliest_start": "2026-11-24T01:00:00Z",
                "latest_finish": "2026-11-29T09:00:00Z",
                "duration_max_minutes": 25 * 60,
            },
            {
                "project_id": "p1",
                "project_name": "车载充气泵 A1",
                "task_key": "cert_a1",
                "task_title": "安规预扫送检",
                "role": "certification",
                "earliest_start": "2026-11-23T01:00:00Z",
                "latest_finish": "2026-11-27T09:00:00Z",
                "duration_max_minutes": 16 * 60,
            },
        ],
        anchor_day=date(2026, 11, 24),
        weeks=4,
    )
    assert len(res["weeks"]) == 4
    assert res["collision_count"] >= 2
    by_role = {row["role"]: row for row in res["roles"]}
    # Electronics: 1 person (40h/week) hit by 2 projects > 40h -> overloaded + collision
    elec_w0 = by_role["electronics"]["weeks"][0]
    assert elec_w0["multi_project_collision"] is True
    assert elec_w0["overloaded"] is True
    assert elec_w0["project_names"] == ["便携气垫泵 B2", "车载充气泵 A1"]
    # Certification: 0 staffed members with active planned work -> overloaded due to vacancy
    assert by_role["certification"]["headcount"] == 0
    assert by_role["certification"]["weeks"][0]["overloaded"] is True


def test_p171_category_freeze_points_omit_when_empty_and_remap_on_light_path():
    from pdos_next.domain.projects.npi.rules import applicable_freeze_points
    from pdos_next.domain.projects.npi.starter import presets

    legacy = Framework.model_validate(FRAMEWORK)
    assert "freeze_points" not in legacy.model_dump(mode="json")

    for entry in presets("new_product"):
        fw = Framework.model_validate(entry["framework"])
        assert len(fw.freeze_points) >= 2
        dumped = fw.model_dump(mode="json")
        assert len(dumped["freeze_points"]) == len(fw.freeze_points)

        light_fps = applicable_freeze_points(fw, dict.fromkeys(PATH_FIELDS, False), "light")
        assert all(fp.stage not in {"evt", "dvt"} for fp in light_fps)
        if any(stage.key == "evt" for stage in fw.stages):
            assert any(fp.stage == "prototype_validation" for fp in light_fps)
        else:
            # P227: a flow with its own 开模/试模 stages has no EVT/DVT to merge, so the
            # light path keeps every unconditional freeze point on the stage it names.
            assert {fp.stage for fp in light_fps} <= {stage.key for stage in fw.stages}
            assert {fp.key for fp in light_fps} == {
                fp.key for fp in fw.freeze_points if not fp.when_any
            }

    smart_deriv = next(
        entry["framework"]
        for entry in presets("derivative")
        if entry["key"] == "smart_appliance"
    )
    deriv_fw = Framework.model_validate(smart_deriv)
    assert len(deriv_fw.freeze_points) >= 1
    no_change_fps = applicable_freeze_points(
        deriv_fw,
        {"has_id_enclosure_change": False, "has_pcba_change": False},
        "light",
    )
    assert "deriv_change_freeze" not in {fp.key for fp in no_change_fps}
    pcba_fps = applicable_freeze_points(
        deriv_fw,
        {"has_id_enclosure_change": False, "has_pcba_change": True},
        "light",
    )
    assert "deriv_change_freeze" in {fp.key for fp in pcba_fps}


def test_p227_portable_inflator_preset_puts_tooling_and_trial_on_the_stage_path():
    from pdos_next.domain.projects.npi.rules import applicable, applicable_blueprints, path_for
    from pdos_next.domain.projects.npi.starter import presets

    entry = next(item for item in presets("new_product") if item["key"] == "portable_inflator")
    fw = Framework.model_validate(entry["framework"])
    assert [stage.name for stage in fw.stages] == [
        "立项规划", "设计", "开模", "试模", "认证", "试产", "量产",
    ]
    by_key = {outcome.key: outcome for outcome in fw.outcomes}
    # The T1 outcome keeps the key the tool-trial acceptance fact satisfies, now on 试模.
    assert by_key["mold_t1_samples"].stage == "tool_trial"
    assert by_key["mold_t0_samples"].stage == "tooling"
    assert by_key["certification_report"].stage == "certification"

    facts = dict.fromkeys(fw.known_attribute_keys, False)
    # A new mould keeps the whole tooling chain in order...
    with_mold = {**facts, "needs_new_mold": True}
    path = path_for(with_mold, extra_path_fields=fw.extra_path_fields)
    kept = {bp.key: bp for bp in applicable_blueprints(fw, with_mold, path)}
    for later, earlier in (
        ("inf_tool_design_review", "inf_tool_release"),
        ("inf_tool_build_t0", "inf_tool_design_review"),
        ("inf_trial_t1", "inf_tool_build_t0"),
        ("inf_trial_inspection", "inf_trial_t1"),
    ):
        assert earlier in kept[later].depends_on
    # ...and a model reusing an existing mould drops it, while sign-off still happens.
    reused = {bp.key for bp in applicable_blueprints(fw, facts, path_for(facts))}
    assert not {key for key in reused if key.startswith("inf_tool_")}
    assert "inf_trial_t1" not in reused and "inf_trial_signoff" in reused
    stages = applicable(fw, facts, path_for(facts))[0]
    assert [stage.key for stage in stages] == [stage.key for stage in fw.stages]



def test_p227_project_stage_path_names_tooling_and_trial_with_their_outcomes():
    """The stage bar is built from the adopted plan's checked framework (governance)."""
    from types import SimpleNamespace as NS
    from uuid import uuid4

    from pdos_next.domain.projects.governance.service import _framework_template
    from pdos_next.domain.projects.models import PlanProposal, PlanRevision
    from pdos_next.domain.projects.npi.rules import applicable, path_for
    from pdos_next.domain.projects.npi.starter import starter

    fw = Framework.model_validate(starter("new_product", "portable_inflator"))
    facts = {**dict.fromkeys(fw.known_attribute_keys, False), "needs_new_mold": True}
    path = path_for(facts, extra_path_fields=fw.extra_path_fields)
    stages, outcomes, metrics = applicable(fw, facts, path)
    checked = {
        "path": path,
        "framework": {"id": str(uuid4()), "revision": 1},
        "stages": [stage.model_dump(mode="json") for stage in stages],
        "outcomes": [outcome.model_dump(mode="json") for outcome in outcomes],
        "metrics": [metric.model_dump(mode="json") for metric in metrics],
    }
    plan = NS(id=uuid4(), proposal_id=uuid4())
    proposal = NS(
        base_plan_id=None,
        input_snapshot={
            "npi": {
                "checked": checked,
                "basis": {"milestones": {stage.key: f"gate-{stage.key}" for stage in stages}},
            }
        },
    )
    rows = {PlanRevision: plan, PlanProposal: proposal}
    session = NS(get=lambda model, _identity: rows[model])
    template = _framework_template(session, NS(current_plan_id=plan.id))

    assert [stage["name"] for stage in template["stages"]] == [
        "立项规划", "设计", "开模", "试模", "认证", "试产", "量产",
    ]
    by_key = {stage["key"]: stage for stage in template["stages"]}
    assert by_key["tooling"]["node"] == "T0 首样评审"
    assert {o["key"] for o in by_key["tooling"]["outcomes"]} == {
        "tooling_release", "mold_design_review", "mold_t0_samples",
    }
    assert "mold_t1_samples" in {o["key"] for o in by_key["tool_trial"]["outcomes"]}
    # P277 B-22: tooling, tool_trial, and certification are gated by the approved plan baseline
    # plus their own stage outcomes rather than requiring a formal engineering release package.
    assert (
        by_key["tooling"]["rules"]
        == by_key["tool_trial"]["rules"]
        == by_key["certification"]["rules"]
        == ["baseline"]
    )
    assert by_key["pvt"]["rules"] == ["engineering", "manufacturing", "delivery"]
    assert by_key["tool_trial"]["task_key"] == "gate-tool_trial"
