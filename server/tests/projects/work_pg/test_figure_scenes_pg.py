# ruff: noqa: F811 -- pytest imports fixtures by name
"""业务数字登记表的任务场景与项目列表场景 (D901), on real PostgreSQL.

Each test builds the facts the figures count (an overdue task, a task held up by an external
wait, a project whose next node slips), reads every surface of the scene, and lets the registry
compare every registered figure: the page's JSON and the JSON 小Pai reads.
"""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from agent.kernel.test_personal_work_reads_pg import _open_run
from builds.test_builds import build_command, build_configuration

from pdos_next.agent.domain_bindings.project_work_reads import ProjectWorkReads, TaskReadInput
from pdos_next.core.models import Product, now
from pdos_next.core.safety import verify_test_target
from pdos_next.domain import figures
from pdos_next.domain.projects.cockpit.status import status
from pdos_next.domain.projects.work import owner
from projects.cockpit_pg.test_cockpit import read_cockpit, read_overview, row_for
from projects.cockpit_pg.test_project_status_pg import read_status
from projects.external_wait_pg.test_workflow import create_record
from projects.external_wait_pg.test_workflow import execute as record_wait
from projects.test_project_first_plan import (  # noqa: F401
    accepted,
    cmd,
    definition,
    post,
    project,
    proposal_command,
)
from projects.test_project_governance import command, get
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _assign, _create
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _get(work, path, **params):
    response = work.setup.client.get(path, params=params, headers=flow.headers(work))
    assert response.status_code == 200, response.text
    return response.json()


def _overview(work):
    return _get(work, flow.root(work) + f"/projects/{work.project_id}/overview")


def _xiaopai_tasks(work):
    with flow.scoped(work) as session:
        project = owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        product = session.get(Product, work.setup.product)
        return ProjectWorkReads._read_tasks(
            None, session, work.setup.ctx, project, product, TaskReadInput(page_size=100), True
        )


def test_task_page_overview_and_xiaopai_report_the_same_task_figures(work):
    verify_test_target(work.setup.admin)
    # One task ten days past its due date, assigned: overdue.
    _assign(work, _create(work, now() - timedelta(days=10)), work.setup.human)
    # One task held up by an open blocking external wait.
    held = _assign(work, _create(work, now() + timedelta(days=20)), work.setup.human)
    record_wait(work, {**create_record(), "task": {"id": held["id"], "revision": held["revision"]}})
    # One proposed task long past its date: not overdue until someone holds it.
    _create(work, now() - timedelta(days=5))

    read = figures.agree("tasks", {
        "page.project_overview": _overview(work),
        "page.project_work": flow.workspace(work),
        "xiaopai.work_tasks": _xiaopai_tasks(work),
    })
    assert read["work.overdue"]["xiaopai.work_tasks"] == 1
    assert read["work.blocked"]["page.project_work"] == 1
    assert read["work.tasks"]["xiaopai.work_tasks"] >= 3


def _xiaopai_status(work):
    with flow.scoped(work) as session:
        project = owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        product = session.get(Product, work.setup.product)
        return status(session, work.setup.ctx, product, project)


def test_overview_cockpit_and_xiaopai_report_the_same_due_soon_and_overdue_waits(work):
    """D981: 七天内到期 and 外部等待超期 come from one definition (cockpit/deadlines.py)."""
    verify_test_target(work.setup.admin)
    # Held and due in three days: due soon. Due in twenty days, or not yet held: not.
    soon = _assign(work, _create(work, now() + timedelta(days=3)), work.setup.human)
    _assign(work, _create(work, now() + timedelta(days=20)), work.setup.human)
    _create(work, now() + timedelta(days=2))
    # The internal check point passed yesterday: overdue. Next week's check: not yet.
    record_wait(work, {**create_record(), "title": "图纸回复已过检查点",
                       "next_check_at": (now() - timedelta(days=1)).isoformat()})
    record_wait(work, {**create_record(), "title": "图纸回复下周检查",
                       "next_check_at": (now() + timedelta(days=7)).isoformat()})

    page = _overview(work)
    result = _xiaopai_status(work)
    read = figures.agree("project", {
        "page.project_overview": page,
        "page.project_cockpit": row_for(read_cockpit(work.setup, work.setup.human),
                                        work.project_id),
        "xiaopai.project_status": result,
    })
    assert read["project.overdue_waits"]["xiaopai.project_status"] == 1
    assert read["project.due_soon"]["page.project_overview"] >= 1
    assert [w["title"] for w in result["overdue_waits"]["items"]] == ["图纸回复已过检查点"]
    assert result["due_soon"]["items"] == page["risks"]["due_soon"]
    assert soon["id"] in {item["id"] for item in result["due_soon"]["items"]}
    assert all(item["kind"] != "task" or item["id"] == soon["id"]
               for item in result["due_soon"]["items"])


def test_overview_cockpit_and_xiaopai_report_the_same_next_trial_build(
    setup, definition, project
):
    """D981: the next trial Build and the stage review metrics, page and 小Pai alike."""
    verify_test_target(setup.admin)
    # The fixture's sources are private, so are its Builds: 小Pai reads them in a run bound to
    # this private project context, and an unbound read leaves them out.
    config = build_configuration(setup, definition, project, visibility="private")
    later, sooner = (now() + timedelta(days=days) for days in (20, 5))
    accepted(setup, build_command(setup, config, name="T1 试制", planned_start=later.isoformat()))
    accepted(setup, build_command(
        setup, config, name="EVT 首轮试制", planned_quantity="12",
        planned_start=sooner.isoformat(), planned_end=later.isoformat(),
    ))

    page = read_overview(setup, setup.product, project, setup.human)
    result = read_status(setup, setup.product, project, setup.human, include_private=True)
    read = figures.agree("project", {
        "page.project_overview": page,
        "page.project_cockpit": row_for(read_cockpit(setup, setup.human), project),
        "xiaopai.project_status": result,
    })
    build = read["project.next_build"]["xiaopai.project_status"]
    assert build["name"] == "EVT 首轮试制" and Decimal(build["planned_quantity"]) == 12
    assert read["project.builds_unavailable"]["page.project_overview"] == 0
    assert read["project.review_metrics"]["page.project_overview"] is not None
    unbound = read_status(setup, setup.product, project, setup.human)
    assert unbound["next_build"]["build"] is None


def test_issue_page_governance_page_and_xiaopai_report_the_same_counts(setup):
    """D981: 未关闭 N · 已关闭 M per type, and 出口项 X/Y 就绪 · 指标 X/Y 达标."""
    from uuid import uuid4

    from tests.projects.npi.test_automatic_pg import planning
    from tests.projects.test_project_first_plan import cmd

    verify_test_target(setup.admin)
    created, root, _ = planning(setup)
    accepted(setup, cmd(setup, "work.stage.adopt", {
        "project_id": created.project_id, "expected_project_revision": 2,
        "expected_governance_revision": 0, "template": "framework",
        "reason": "Synthetic named framework adoption",
    }))

    def post(body):
        response = setup.client.post(
            root + "/tracking", json=body | {"request_key": str(uuid4())}, headers=setup.headers
        )
        assert response.status_code == 201, response.text
        return response.json()

    post({"kind": "issue", "source": "tool_trial", "description": "T1 泵筒合模线需复核"})
    closed = post({"kind": "issue", "source": "supplier", "description": "来料批次标签错误"})
    post({"kind": "issue", "type": "risk", "severity": "high", "source": "supplier",
          "description": "电机供应商交期可能推迟两周"})
    post({"kind": "close", "issue_id": closed["id"], "resolution": "供方已换标签"})

    def read(path):
        response = setup.client.get(root + path, headers=setup.headers)
        assert response.status_code == 200, response.text
        return response.json()

    tracking, governance = read("/tracking"), read("/governance")
    status = read_status(setup, setup.product, created.project_id, setup.human)
    counted = figures.agree("issues_gate", {
        "page.tracking": tracking, "page.governance": governance,
        "xiaopai.project_status": status,
    })
    assert counted["issues.issue"]["xiaopai.project_status"] == {"open": 1, "closed": 1}
    assert counted["issues.risk"]["page.tracking"]["open"] >= 1
    assert counted["issues.all"]["page.tracking"]["closed"] == 1
    gate = governance["gate"]
    assert counted["gate.checks_total"]["page.governance"] == len(gate["checks"]) > 0
    assert counted["gate.metrics_total"]["xiaopai.project_status"] == len(
        gate.get("review_metrics", [])
    )


def _late_project(setup, definition, project):
    """A project whose next node is forecast after its baseline (the governance test's steps).

    The plan starts in the past; with the stage template adopted, the milestone bound to the
    engineering task and the baseline approved, lengthening that task moves the forecast on and
    leaves the baseline where it was.
    """
    proposed = proposal_command(setup, definition, project)
    for task in proposed["payload"]["schedule"]["tasks"]:
        task.update(
            duration_min_minutes=60, duration_max_minutes=120,
            estimate_source="Synthetic bounded estimate",
        )
    candidate = post(setup, proposed)
    assert candidate.status_code == 200, candidate.text
    plan, _ = accepted(setup, cmd(setup, "work.plan.apply", {
        "project_id": project, "proposal_id": candidate.json()["subject_id"],
        "expected_project_revision": 1,
    }, definition[0]))

    def change(op, rev, **fields):
        value = command(setup, definition, project, op, rev, **fields)
        value["payload"]["expected_project_revision"] = 2
        return value

    accepted(setup, change("work.stage.adopt", 0, template="small-change@1"))
    stage = get(setup, project)["current_stage"]["id"]
    accepted(setup, change("work.stage.milestone.bind", 1, stage_id=stage, task_key="eng"))
    accepted(setup, change(
        "work.baseline.approve", 2, plan={"id": plan["subject_id"], "revision": 1}
    ))
    tasks = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/project-work",
        params={"project_id": project}, headers=setup.headers,
    ).json()["tasks"]
    eng = next(task for task in tasks if task["title"] == "Engineering verification")
    accepted(setup, cmd(setup, "work.task.revise", {
        "project_id": project, "sources": [], "reason": "工程验证延长",
        "task": {"id": eng["id"], "revision": eng["revision"]}, "action": "edit",
        "schedule": {
            "discipline": "engineering", "duration_min_minutes": 6000,
            "duration_max_minutes": 9600, "estimate_source": "Synthetic longer estimate",
        },
    }, definition[0]))


def test_cockpit_weekly_and_xiaopai_report_the_same_delayed_projects(setup, definition, project):
    verify_test_target(setup.admin)
    _late_project(setup, definition, project)

    def read(path):
        response = setup.client.get(path, headers=setup.headers)
        assert response.status_code == 200, response.text
        return response.json()

    scope, port = _open_run(SimpleNamespace(setup=setup), requester_id=setup.human)
    read_by = figures.agree("portfolio", {
        "page.cockpit_board": read("/v1/personal/project-cockpit"),
        "page.weekly": read("/v1/personal/project-cockpit/weekly"),
        "xiaopai.personal_projects": port.call(scope, {"queue": "projects"}),
        "xiaopai.weekly": (week := port.call(scope, {"queue": "weekly"})),
    })
    assert read_by["portfolio.delayed"]["page.cockpit_board"] == 1
    assert read_by["weekly.new_projects"]["xiaopai.weekly"] == 1
    # The manager sees which project is late, and a resumed run reads the same result back.
    assert [row["id"] for row in week["weekly"]["delayed"]] == [str(project)]
    assert port.restore(scope, {"queue": "weekly"}, week) == week
