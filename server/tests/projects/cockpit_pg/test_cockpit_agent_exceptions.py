"""小Pai 自动化规则例外接入概览与驾驶舱（D401）。

The same two always-on deterministic templates the owner sees in “要我决定”
(承诺到期提醒, 外部等待升级) are counted per project under each reader's own
access: the owner and a project member see the count, an outsider sees no row,
and the overview lists the item with its rule label. Nothing is written and no
model is called.
"""

# ruff: noqa: F811 -- pytest imports fixtures by name
from datetime import timedelta
from uuid import UUID

from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from projects.cockpit_pg.test_cockpit import read_cockpit, read_overview, row_for
from projects.work_pg.test_workflow import (  # noqa: F401
    ACCEPT,
    ASSIGN,
    COMMIT,
    CREATE,
    TIMEZONE,
    execute,
    original_security_work,
    payload,
    task,
    work,
)


def _promised_task(work, promised_at):
    setup = work.setup
    created = execute(
        work,
        CREATE,
        payload(
            work,
            title="Synthetic pump drawing",
            goal="Deliver a reviewable pump drawing",
            outcomes=[{"key": "drawing", "text": "Fixed drawing outcome", "required": True}],
            plan_task=None,
        ),
    )[1]
    work.task_id = UUID(created["result"]["task_id"])
    execute(
        work,
        ASSIGN,
        payload(
            work,
            task=task(work, "proposed"),
            assignee_id=str(setup.peer),
            recipient_id=str(setup.human),
        ),
    )
    execute(work, ACCEPT, payload(work, task=task(work, "assigned")), actor=setup.peer)
    execute(
        work,
        COMMIT,
        payload(
            work,
            task=task(work, "accepted"),
            recipient_id=str(setup.human),
            outcome_keys=["drawing"],
            promised_at=promised_at.isoformat(),
            original_timezone=TIMEZONE,
            calendar_id=None,
            replaces=None,
        ),
        actor=setup.peer,
    )


def test_due_commitment_is_counted_as_a_rule_exception_per_reader(work):
    setup = work.setup
    verify_test_target(setup.admin)
    before = read_cockpit(setup, setup.human)
    assert before["summary"]["agent_exceptions"]["available"] is True
    assert row_for(before, work.project_id)["agent_exceptions"] == 0

    # The assignee promised the drawing within the hour; the outcome is not submitted.
    _promised_task(work, now() + timedelta(hours=1))

    owner = read_cockpit(setup, setup.human)
    row = row_for(owner, work.project_id)
    assert row["agent_exceptions"] == 1
    summary = owner["summary"]["agent_exceptions"]
    assert summary["count"] == 1 and summary["project_count"] == 1
    assert "未经模型" in summary["source"]

    # A project member reads the same project and so the same count (not owner-only).
    peer = read_cockpit(setup, setup.peer)
    assert row_for(peer, work.project_id)["agent_exceptions"] == 1

    # Someone outside the tenant never sees the project, so it adds nothing for them.
    outsider = read_cockpit(setup, setup.other_human)
    assert row_for(outsider, work.project_id) is None
    assert outsider["summary"]["agent_exceptions"]["count"] == 0

    view = read_overview(setup, setup.product, work.project_id, setup.human)
    exceptions = view["agent_exceptions"]
    assert exceptions["available"] is True and exceptions["count"] == 1
    assert exceptions["counts_as_todo"] is False
    [item] = exceptions["items"]
    # P253 step 3: the once-promised date is the task's due date; the rule is task_due.
    assert item["rule"] == "task_due" and item["rule_label"] == "任务到期"
    assert item["phase"] == "due_soon" and item["title"] == "Synthetic pump drawing"
    assert item["rule_owner_id"] == str(setup.human)
