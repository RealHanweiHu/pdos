"""P253 step 3 on real PostgreSQL: an external wait can name the task it holds up.

The task then shows as blocked, and the database refuses a wait that names a task version
outside its project. (D853 removed internal commitments from the code; the tests that read
an old promise as a task's due date went with them.)
"""

from datetime import timedelta

from my_work.attention_pg.test_work import page
from sqlalchemy import event
from sqlalchemy.engine import Engine

from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.external_wait import service as wait_service
from projects.external_wait_pg.test_workflow import create_record
from projects.external_wait_pg.test_workflow import execute as record_wait
from projects.external_wait_pg.test_workflow import inputs as wait_inputs
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _assign, _create, _row
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _kinds(work, queue, actor=None):
    return {item["kind"]: item for item in page(work, queue, actor=actor)["items"]}


def _governance(work):
    setup = work.setup
    response = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}"
        f"/projects/{work.project_id}/governance",
        headers=flow.headers(work),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_wait_naming_a_task_shows_it_blocked_until_it_closes(work):
    verify_test_target(work.setup.admin)
    proposed = _create(work)
    task = _assign(work, proposed, work.setup.human)
    record = {**create_record(), "task": {"id": task["id"], "revision": task["revision"]}}
    _, receipt = record_wait(work, record)
    row = _row(work)
    assert row["blocked"]["wait_id"] == receipt["result"]["wait_id"]
    assert row["blocked"]["title"] == record["title"]
    # A wait that is not blocking does not hold the task up.
    other = _create(work, now() + timedelta(days=20))
    _assign(work, other, work.setup.human)
    record_wait(work, {
        **create_record(), "title": "不阻塞的外部等待", "blocking": False,
        "task": {"id": str(work.task_id), "revision": flow.task(work, "assigned")["revision"]},
    })
    assert _row(work)["blocked"] is None


def test_wait_cannot_name_a_task_version_that_does_not_exist(work, monkeypatch):
    verify_test_target(work.setup.admin)
    proposed = _create(work)
    task = _assign(work, proposed, work.setup.human)
    wrong = {**create_record(), "task": {"id": task["id"], "revision": task["revision"] + 5}}
    wait_inputs(work, wrong, expected=409)
    # With the service check bypassed, the database still refuses it.
    original = wait_service._anchors

    def lenient(s, ctx, pid, project_id, plan):
        return original(s, ctx, pid, project_id, plan.model_copy(update={"task": None}))

    monkeypatch.setattr(wait_service, "_anchors", lenient)
    command = wait_inputs(work, wrong)
    raised = []

    def capture(context):
        raised.append(str(context.original_exception))

    event.listen(Engine, "handle_error", capture)
    try:
        response = flow.send(work, command)
    finally:
        event.remove(Engine, "handle_error", capture)
    assert response.status_code == 422, response.text
    assert any("Waiting task must bind" in message for message in raised), raised
