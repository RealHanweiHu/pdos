"""The business-figure registry is complete and every scene is checked (D901 业务数字登记表)."""

import ast
from pathlib import Path

from pdos_next.domain import figures

TESTS = Path(__file__).resolve().parents[1]
# Each scene's parity test: it reads every surface of the scene on real data and calls agree.
# A scene may list several tests when its figures need different facts built.
SCENE_TESTS = {
    "project": (
        (
            "projects/cockpit_pg/test_project_status_pg.py",
            "test_status_read_matches_the_overview_page_and_cockpit_row",
        ),
        # D981: 七天内到期 and 外部等待超期 need tasks and waits the first test does not build.
        (
            "projects/work_pg/test_figure_scenes_pg.py",
            "test_overview_cockpit_and_xiaopai_report_the_same_due_soon_and_overdue_waits",
        ),
        # D981: trial Builds, and the stage review metrics once a framework is adopted.
        (
            "projects/work_pg/test_figure_scenes_pg.py",
            "test_overview_cockpit_and_xiaopai_report_the_same_next_trial_build",
        ),
        (
            "projects/cockpit_pg/test_cockpit.py",
            "test_npi_exit_outcomes_use_the_same_current_gate_in_overview_and_cockpit",
        ),
    ),
    "my_work": (
        "agent/kernel/test_personal_work_reads_pg.py",
        "test_personal_work_read_aggregates_tasks_attention_and_isolates_peers",
    ),
    "tasks": (
        "projects/work_pg/test_figure_scenes_pg.py",
        "test_task_page_overview_and_xiaopai_report_the_same_task_figures",
    ),
    "portfolio": (
        "projects/work_pg/test_figure_scenes_pg.py",
        "test_cockpit_weekly_and_xiaopai_report_the_same_delayed_projects",
    ),
    "tooling": (
        "manufacturing/test_tooling_progress_agent_pg.py",
        "test_a_bound_run_reads_the_page_and_an_unbound_read_leaves_private_rows_out",
    ),
    "issues_gate": (
        "projects/work_pg/test_figure_scenes_pg.py",
        "test_issue_page_governance_page_and_xiaopai_report_the_same_counts",
    ),
    "build": (
        "ui/test_figure_build_scene_pg.py",
        "test_build_pages_and_xiaopai_report_the_same_build_figures",
    ),
    "proposal": (
        "agent/kernel/test_proposal_context_pg.py",
        "test_proposal_page_and_xiaopai_report_the_same_economics",
    ),
}


def test_counting_items_with_a_field_set():
    rows = {"tasks": [{"blocked": {"wait_id": "w"}}, {"blocked": None}, {}]}
    assert figures.value_at(rows, "#tasks") == 3
    assert figures.value_at(rows, "#tasks[blocked]") == 1


def test_an_optional_section_absent_everywhere_agrees_but_absent_on_one_side_differs():
    assert figures.value_at({}, "?next_build.build") == figures.ABSENT
    assert figures.value_at({"next_build": {"build": None}}, "?next_build.build") is None
    try:
        figures.value_at({}, "next_build.build")
    except KeyError:
        pass
    else:
        raise AssertionError("a required section that is absent passed")
    # Reported on the page, left out by 小Pai: the two readings differ, so agree would fail.
    page = {"next_build": {"build": {"name": "EVT"}}}
    assert figures.value_at(page, "?next_build.build") != figures.value_at({}, "?next_build.build")


def test_every_figure_is_read_by_a_page_and_by_xiaopai_in_one_scene():
    keys = [figure.key for figure in figures.FIGURES]
    assert len(keys) == len(set(keys))
    for figure in figures.FIGURES:
        surfaces = [surface for surface, _ in figure.readings]
        assert set(surfaces) <= set(figures.SURFACES), figure.key
        assert any(s.startswith("page.") for s in surfaces), f"{figure.key}: no page reading"
        assert any(s.startswith("xiaopai.") for s in surfaces), f"{figure.key}: no 小Pai reading"
        assert figure.name and figure.meaning and figure.rule
        scenes = [scene for scene in figures.SCENES if figure in figures.scene_figures(scene)]
        assert scenes, f"{figure.key}: its surfaces are in no one scene"


def test_every_scene_has_a_parity_test_that_calls_agree():
    assert set(SCENE_TESTS) == set(figures.SCENES)
    for scene, path, name in (
        (scene, *test)
        for scene, tests in SCENE_TESTS.items()
        for test in (tests if isinstance(tests[0], tuple) else (tests,))
    ):
        tree = ast.parse((TESTS / path).read_text(encoding="utf-8"))
        [function] = [
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name
        ]
        calls = [
            node for node in ast.walk(function)
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "agree"
            and node.args and getattr(node.args[0], "value", None) == scene
        ]
        assert calls, f"{path}::{name} does not call figures.agree({scene!r}, ...)"


def test_agree_names_the_figure_that_differs():
    queues = ("tasks", "decide", "receive", "verify", "external")
    payloads = {
        "page.my_work": {
            "counts": {"decide": 1, "do": 2, "wait": 0, "late": 1}, "kinds": {},
            "project_work": {"tasks": {"total_records": 45}},
            "attention": {q: {"total_records": 0} for q in queues[1:]},
        },
        "xiaopai.personal_work": {
            "overview": {"counts": {"decide": 1, "do": 3, "wait": 0, "late": 1}, "kinds": {}},
            "summary": {q: 45 if q == "tasks" else 0 for q in queues},
        },
    }
    try:
        figures.agree("my_work", payloads)
    except AssertionError as error:
        assert "my_work.do（待我办理）" in str(error) and "my_work.decide" not in str(error)
    else:
        raise AssertionError("a differing figure passed")
