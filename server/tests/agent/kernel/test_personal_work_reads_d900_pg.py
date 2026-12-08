"""D900: a name filter in a bound conversation is set aside, not refused."""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import (
    original_security_work,  # noqa: F401
    work,  # noqa: F401
)

from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, START

from .test_personal_work_reads_pg import _open_run


def test_project_query_in_a_category_conversation_returns_the_unfiltered_read(work):
    def step(operation, *, actor=None, **fields):
        return flow.execute(work, operation, flow.payload(work, **fields), actor=actor)[1]

    peer = work.setup.peer
    created = step(
        CREATE, title="EVT 结构件图纸冻结", goal="冻结 EVT 外壳图纸", plan_task=None,
        outcomes=[{"key": "cad", "text": "3D 图纸", "required": True}],
    )
    assigned = step(ASSIGN, task=flow.task_ref(created), assignee_id=str(peer),
                    recipient_id=str(work.setup.human))
    accepted = step(ACCEPT, task=flow.task_ref(assigned), actor=peer)
    step(START, task=flow.task_ref(accepted), actor=peer, **flow.clock_fields())

    scope, port = _open_run(work, requester_id=peer, category_id=work.setup.category)
    plain = port.call(scope, {})
    # The model took a task name for a project name (D832 A/B); it used to get
    # FORBIDDEN_SCOPE and no read at all.
    named = port.call(scope, {"project_query": "EVT"})

    assert "按项目名称筛选只在个人对话中可用" in named.pop("project_query_note")
    assert "project_query_note" not in plain and "matched_projects" not in named
    plain.pop("as_of")
    named.pop("as_of")
    # Nothing is widened: the same scope, the same items, as the call without the filter.
    assert named == plain
    assert plain["summary"]["tasks"] == 1
    assert plain["buckets"]["tasks"]["items"][0]["task"]["title"] == "EVT 结构件图纸冻结"
