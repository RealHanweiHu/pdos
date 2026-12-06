"""D687 round 4, PD-01: the requester's own task start was refused before it ran.

The model copied the task's ``version_id`` from ``work.task.read`` where the task id belongs
(the read row carries id, task_id, version_id and receipt_id side by side). The same
arguments with the task's own id are a valid candidate; skill 0.1.8 says which field to use.
"""

from copy import deepcopy
from uuid import uuid4

import pytest
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401

from pdos_next.agent.domain_bindings import intake_candidates as intake
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.core.safety import verify_test_target
from pdos_next.errors import DomainError
from tests.agent.kernel.test_progress_intake_pg import intake_run
from tests.agent.kernel.test_snapshot_proof_transactions import model_for

OPERATION = "work.task.start"


def accepted_task(work):
    created = flow.execute(work, flow.CREATE, flow.payload(
        work, title="底座图纸修改", goal="底座图纸修改，交付可核对的图纸",
        outcomes=[{"key": "drawing", "text": "图纸", "required": True}], plan_task=None,
    ))[1]
    work.task_id = created["result"]["task_id"]
    flow.execute(work, flow.ASSIGN, flow.payload(
        work, task=flow.task(work, "proposed"), assignee_id=str(work.setup.human),
        recipient_id=str(work.setup.human)))
    flow.execute(work, flow.ACCEPT, flow.payload(work, task=flow.task(work, "assigned")))
    flow.task(work, "accepted")
    # The read row the model saw: its own id and, beside it, the version it is at.
    return next(row for row in flow.workspace(work)["tasks"] if row["id"] == str(work.task_id))


def started_row(f, quote):
    identity, _ = f.store.claim(
        f.scope, "extract:" + str(uuid4()), "evidence.extract", {"fixture": True},
    )
    f.store.settle(f.scope, identity, result={
        "row_schema": intake.ROW_SCHEMA, "proposal_id": "None",
        "project_id": str(f.scope.project_id),
        "rows": [{"artifact_id": f.artifact, "revision": 1, "locator": "line:1", "quote": quote,
                  "fields": {"kind": "task_progress", "assertion": "actual",
                             "statement": "本人今天开始改底座图纸"}}],
        "rejected": [], "coverage": [], "failures": [],
    })


def test_pd01_task_start_needs_the_task_id_not_its_version_id(work):
    verify_test_target(work.setup.admin)
    task = accepted_task(work)
    f = intake_run(work, groups=("task",))
    started_row(f, "exact source")

    def attempt(task_ref):
        arguments = {
            "task": task_ref,
            "reason": "讨论摘录第3行：登记摘录的本人自述今天开始修改底座图纸。",
            "sources": [{"id": f.artifact, "kind": "artifact", "position": "line:1",
                         "revision": 1}],
            "actual_at": "2026-11-24T00:00:00+08:00",
            "project_id": str(work.project_id),
            "original_timezone": "Asia/Shanghai",
        }
        source = model_for(f, OPERATION, arguments)
        bootstrap = Bootstrap(work.setup.engine)
        bootstrap.route = lambda *_: f.route
        key = execution_key(f.scope.run_id, source.model_call_id, 0)
        return bootstrap.prepare_candidate(
            f.scope, f.registry.get(OPERATION), deepcopy(arguments), key)

    # PD-01's exact shape: the version id where the task id belongs. Since W12 (11-30)
    # the domain adapter's _project_work_task_refs maps a same-run, same-revision version
    # id to its task id, so the card targets the task itself.
    card = attempt({"id": task["version_id"], "revision": task["revision"]})
    assert card["command"]["payload"]["task"] == {"id": task["id"], "revision": task["revision"]}
    # A second start of the same task revision is the same target: one card only.
    with pytest.raises(DomainError):
        attempt({"id": task["id"], "revision": task["revision"]})
