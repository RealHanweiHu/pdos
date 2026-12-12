"""P277 D961c. Recovery commands use actual withdrawn originals in the command API."""

from hashlib import sha256

import pytest
from sqlalchemy import select

from pdos_next.core.models import OriginalSecurity
from pdos_next.domain.projects.work.constants import ASSIGN, REVISE, START, SUBMIT
from projects.test_project_first_plan import cmd
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _assign, _create
from projects.work_pg.test_workflow import original_security_work, work  # noqa: F401


@pytest.mark.parametrize("scenario", ["cancel", "reassign", "start", "submit"])
def test_withdrawn_task_source(work, scenario):  # noqa: F811
    setup = work.setup
    task = _assign(work, _create(work), setup.human)
    if scenario == "submit":
        task = flow.task_ref(
            flow.execute(work, START, flow.payload(work, task=task, **flow.clock_fields()))[1]
        )
    with flow.scoped(work) as s:
        epoch = s.scalar(select(OriginalSecurity.epoch).filter_by(original_id=work.original_id))
    withdraw = flow.withdraw_command(work.security, work.original_id, expected_epoch=epoch)
    saved = flow.send(work, flow.send(work, withdraw, preview=True).json()["command"])
    assert saved.status_code == 200, saved.text

    def act(op, **fields):
        request = cmd(setup, op, flow.payload(work, sources=[], task=task, **fields))
        return flow.send(work, flow.preview(work, request))

    if scenario == "cancel":
        response = act(REVISE, action="cancel")
        assert response.status_code == 200, response.text
        assert response.json()["result"]["state"] == "cancelled"
    elif scenario == "reassign":
        response = act(ASSIGN, assignee_id=str(setup.peer), recipient_id=str(setup.human))
        assert response.status_code == 200, response.text
        assert response.json()["result"]["state"] == "assigned"
    else:
        line = "Reviewed replacement for the withdrawn source"
        registered = flow.send(
            work,
            cmd(
                setup,
                "evidence.artifact.register",
                {
                    "title": line,
                    "content": line,
                    "source_label": line,
                    "visibility": "category",
                },
            ),
        )
        assert registered.status_code == 200, registered.text
        replacement = {
            **work.source,
            "id": registered.json()["subject_id"],
            "position": "line:1;quote_sha256:" + sha256(line.encode()).hexdigest(),
        }
        extra = (
            {
                "results": [
                    {"key": "report", "text": line, "status": "present", "sources": [replacement]}
                ]
            }
            if scenario == "submit"
            else {}
        )
        op = SUBMIT if scenario == "submit" else START
        request = cmd(
            setup, op, flow.payload(work, task=task, sources=[], **flow.clock_fields(), **extra)
        )
        url = flow.root(work) + "/project-work/inputs"
        refused = setup.client.post(url, headers=setup.headers, json=request)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["reason"] == "TASK_SOURCE_REPLACEMENT_REQUIRED"
        fresh = flow.execute(
            work,
            REVISE,
            flow.payload(
                work,
                task=task,
                sources=[replacement],
                action="replace_sources",
            ),
        )[1]
        task = flow.task_ref(fresh)
        assert (
            flow.execute(
                work,
                op,
                flow.payload(
                    work, task=task, sources=[replacement], **flow.clock_fields(), **extra
                ),
            )[1]["subject_revision"]
            == task["revision"] + 1
        )
