# ruff: noqa: F811 -- pytest imports fixtures by name
"""业务数字登记表的任务场景与项目列表场景 (D901), on real PostgreSQL.

Each test builds the facts the figures count (an overdue task, a task held up by an external
wait, a project whose next node slips), reads every surface of the scene, and lets the registry
compare every registered figure: the page's JSON and the JSON 小Pai reads.
"""

from datetime import timedelta
from types import SimpleNamespace

from agent.kernel.test_personal_work_reads_pg import _open_run

from pdos_next.agent.domain_bindings.project_work_reads import ProjectWorkReads, TaskReadInput
from pdos_next.core.models import Product, now
from pdos_next.core.safety import verify_test_target
from pdos_next.domain import figures
from pdos_next.domain.projects.work import owner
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
