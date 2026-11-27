"""“交给小Pai 处理”: a task owner's bounded delegation (D395; design §7.3 第 7 项).

The owner's own @小Pai in the task comment thread starts one Run bound by the server
to the task's project, with a frozen WorkRequest (subject, outcome_spec, owner,
authorization without T2 execution, budget, stop condition) in its dynamic context.
Only the task owner can delegate, never on a closed task or a moved revision, and
thread readers see the delegation read-only.
"""

# ruff: noqa: F811 -- pytest imports fixtures by name
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.discussions import delegation
from pdos_next.domain.projects.discussions.models import DiscussionAgentRequest
from pdos_next.domain.projects.work.constants import ASSIGN
from projects.discussions_pg import helpers as h
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from tests.agent.kernel.test_generic_candidates_batch2_pg import _created


def _delegate(work, person, revision, *, instruction="", expect=201):
    setup = work.setup
    project = SimpleNamespace(product_id=setup.product, project_id=work.project_id)
    response = setup.client.post(
        h.project_root(setup, project) + f"/comments/work_task/{work.task_id}/delegate",
        headers=h.headers(setup, person),
        json={"task_revision": revision, "instruction": instruction, "request_key": str(uuid4())},
    )
    assert response.status_code == expect, response.text
    return response.json()


def test_owner_delegates_a_task_to_xiaopai_with_a_frozen_work_request(work):
    setup = work.setup
    verify_test_target(setup.admin)
    proposed = _created(work)
    flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work, task=proposed, assignee_id=str(setup.peer), recipient_id=str(setup.human)
        ),
    )
    assigned = flow.task(work, "assigned")

    # Not the owner: refused, nothing started.
    _delegate(work, setup.peer, assigned["revision"], expect=403)
    # A moved revision is refused, never silently applied to a newer task.
    _delegate(work, setup.human, assigned["revision"] - 1, expect=409)

    value = _delegate(work, setup.human, assigned["revision"], instruction="先核对报告缺什么")
    spec = value["delegation"]
    assert spec["kind"] == "work_task_delegation" and spec["version"] == 1
    assert spec["subject"] == {
        "type": "work_task",
        "title": "泵测报告",
        "revision": assigned["revision"],
        "state": "assigned",
        "goal": "交付可核对的泵测报告",
    }
    assert spec["outcome_spec"] == [{"key": "report", "text": "泵测报告", "required": True}]
    assert spec["accountable_owner"] == "Synthetic owner"
    assert "不执行" in spec["authorization"]["t2"]
    assert spec["budget"]["max_actions"] == delegation.MAX_ACTIONS

    thread = value["thread"]
    [message] = [m for m in thread["messages"] if delegation.PREFIX in m["body"]]
    assert message["body"].startswith(f"{delegation.XIAOPAI} {delegation.PREFIX}「泵测报告」")
    assert "先核对报告缺什么" in message["body"]
    with Session(setup.admin) as s:
        [row] = s.query(DiscussionAgentRequest).filter_by(message_id=message["id"]).all()
        run = s.get(AgentRun, row.run_id)
        # Requester = the owner; scope bound by the server from the task's project.
        assert row.requester_id == setup.human and run.requester_id == setup.human
        assert run.project_id == work.project_id and run.product_id == setup.product
        context = run.versions["discussion_thread"]
        assert context["delegation"] == spec
        assert run.versions["discussion_request"]["work_request"] == "work_task_delegation"

    # The assignee reads the thread and sees the delegation read-only.
    project = SimpleNamespace(product_id=setup.product, project_id=work.project_id)
    response = setup.client.get(
        h.project_root(setup, project) + f"/comments/work_task/{work.task_id}",
        headers=h.headers(setup, setup.peer),
    )
    assert response.status_code == 200, response.text
    [seen] = [m for m in response.json()["messages"] if m["id"] == message["id"]]
    card = seen["agent_request"]
    assert card["delegation"] is True and card["own"] is False
    assert "run_id" not in card  # another person's run stays theirs
