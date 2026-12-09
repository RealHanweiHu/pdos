# ruff: noqa: F811 -- pytest imports fixtures by name
"""项目任务进度 (D911) on real PostgreSQL: the overview chart and 小Pai read the same counts.

Two scheduled tasks, one depending on the other; the first is really finished. The overview's
`progress` and `project.status.read`'s `progress` must report the same total, done and behind
(the registered figures), and the series must end with the counts read now.
"""

from pdos_next.core.models import Product
from pdos_next.core.safety import verify_test_target
from pdos_next.domain import figures
from pdos_next.domain.projects.cockpit.status import status
from pdos_next.domain.projects.work import owner
from pdos_next.domain.projects.work.constants import ASSIGN, START, SUBMIT
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_figure_scenes_pg import _overview
from projects.work_pg.test_task_schedule_pg import _create
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _status(work):
    with flow.scoped(work) as session:
        project = owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        product = session.get(Product, work.setup.product)
        return status(session, work.setup.ctx, product, project, include_private=True)


def _finish(work, task):
    flow.execute(work, ASSIGN, flow.payload(
        work, task=task, assignee_id=str(work.setup.human),
        recipient_id=str(work.setup.human), reason="分派",
    ))
    flow.execute(
        work, START, flow.payload(work, task=flow.task(work, "assigned"), **flow.clock_fields())
    )
    flow.execute(work, SUBMIT, flow.payload(
        work, task=flow.task(work, "in_progress"), **flow.clock_fields(),
        results=[{"key": "report", "text": "评审记录", "status": "present",
                  "sources": [work.source]}],
    ))


def test_overview_and_xiaopai_report_the_same_task_progress(work):
    verify_test_target(work.setup.admin)
    empty_page, empty_tool = _overview(work)["progress"], _status(work)["progress"]
    assert (empty_page["total"], empty_page["done"], empty_page["behind"]) == (0, 0, 0)
    assert empty_tool["total"] == 0

    schedule = {"duration_min_minutes": 480, "duration_max_minutes": 960,
                "estimate_source": "人工估计：合成"}
    first = _create(work, "结构评审", schedule)
    first_id = work.task_id
    _create(work, "样机组装", {**schedule, "depends_on": [str(first_id)]})
    work.task_id = first_id
    _finish(work, first)

    page, tool = _overview(work), _status(work)
    progress = page["progress"]
    assert progress["available"] is True and progress["scope"]["kind"] == "project"
    assert (progress["total"], progress["done"]) == (2, 1)
    assert progress["without_plan_dates"] == 0
    assert progress["behind"] == max(progress["planned_by_now"] - progress["done"], 0)
    assert progress["points"] and progress["points"][-1]["planned"] == 2
    actual = [point for point in progress["points"] if point["done"] is not None]
    assert actual and actual[-1]["done"] == 1

    for key in ("total", "done", "behind"):
        figure = next(f for f in figures.FIGURES if f.key == f"project.progress.{key}")
        values = {surface: figures.value_at({"page.project_overview": page,
                                             "xiaopai.project_status": tool}[surface], path)
                  for surface, path in figure.readings}
        assert len(set(values.values())) == 1, (figure.key, values)
