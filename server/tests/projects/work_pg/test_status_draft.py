"""D812 / P239: the drafted status update reads real work facts and publishes unchanged."""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

from uuid import UUID, uuid4

from pdos_next.domain.projects.work.constants import (
    ACCEPT,
    ASSIGN,
    COMMIT,
    CREATE,
    START,
    STATUS,
    SUBMIT,
)
from projects.fulfillment_pg import test_workflow as fulfillment
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import (
    original_security_work,  # noqa: F401
    work,  # noqa: F401
)


def draft(work, *, actor=None, project=None, status=200):
    before = flow.snapshots(work)
    response = work.setup.client.get(
        flow.root(work) + "/project-work/status-draft",
        params={"project_id": str(project or work.project_id)},
        headers=flow.headers(work, actor),
    )
    assert response.status_code == status, response.text
    assert flow.snapshots(work) == before  # read-only
    return response.json()


def test_draft_states_the_period_and_publishes_through_the_owner_s_own_command(work):
    def step(operation, *, actor=None, **fields):
        return flow.execute(work, operation, flow.payload(work, **fields), actor=actor)[1]

    def create(title):
        return step(
            CREATE,
            title=title,
            goal="Deliver a traceable outcome",
            outcomes=[{"key": "drawing", "text": "Actual drawing", "required": True}],
            plan_task=None,
        )

    quiet = draft(work)
    assert quiet["version"] == "status-draft/v1" and quiet["first"] is True
    assert quiet["can_publish"] is True and quiet["task_refs"] == []
    assert "本期没有任务状态变化。" in quiet["fact_summary"]

    handed = step(
        ASSIGN,
        task=fulfillment._task_ref(create("合成结构 3D 设计")),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    handed = step(ACCEPT, task=fulfillment._task_ref(handed), actor=work.setup.peer)
    step(
        COMMIT,
        task=fulfillment._task_ref(handed),
        actor=work.setup.peer,
        recipient_id=str(work.setup.human),
        outcome_keys=["drawing"],
        promised_at=None,
        original_timezone="Asia/Shanghai",
        calendar_id=None,
        replaces=None,
    )
    handed = step(
        START, task=fulfillment._task_ref(handed), actor=work.setup.peer, **flow.clock_fields()
    )
    handed = step(
        SUBMIT,
        task=fulfillment._task_ref(handed),
        actor=work.setup.peer,
        **flow.clock_fields(),
        results=[
            {"key": "drawing", "text": "Actual drawing", "status": "present",
             "sources": [work.source]}
        ],
    )
    waiting = step(
        ASSIGN,
        task=fulfillment._task_ref(create("合成模具 T1 样品")),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )

    value = draft(work)
    lines = value["fact_summary"].split("\n")
    assert lines[0].startswith("本期（") and lines[0].endswith("）")
    assert any(
        line.startswith("已提交、等验收 1 项：合成结构 3D 设计（等 ") and line.endswith(" 验收）。")
        for line in lines
    )
    assert any(line.startswith("已分派、待接受 1 项：合成模具 T1 样品（分派给 ") for line in lines)
    assert value["next_steps"].split("\n")[:2] == [
        next(line for line in lines if line.startswith("已提交")).replace(
            "已提交、等验收 1 项：", "待验收："
        ),
        next(line for line in lines if line.startswith("已分派")).replace(
            "已分派、待接受 1 项：", "待接受："
        ),
    ]
    # The tasks named are referenced at the revision just read, and their own sources are offered.
    assert value["task_refs"] == [fulfillment._task_ref(handed), fulfillment._task_ref(waiting)]
    assert value["sources"] == [work.source]
    assert "没有经过模型" in value["basis"]

    # A member who is not the owner can read the same facts but is told they cannot publish.
    assert draft(work, actor=work.setup.peer)["can_publish"] is False
    assert draft(work, project=uuid4(), status=403)["code"] == "FORBIDDEN_SCOPE"

    # The owner publishes the draft as it stands, through the ordinary confirmed command.
    receipt = step(
        STATUS,
        fact_summary=value["fact_summary"],
        next_steps=value["next_steps"],
        task_refs=value["task_refs"],
    )
    assert UUID(receipt["subject_id"])
    saved = flow.workspace(work)["updates"][0]
    assert saved["fact_summary"] == value["fact_summary"]
    assert saved["task_refs"] == value["task_refs"]

    # The next draft starts from that update; work still waiting is still stated.
    following = draft(work)
    assert following["first"] is False and following["since"] > value["since"]
    facts, steps = following["fact_summary"].split("\n"), following["next_steps"].split("\n")
    assert any(line.startswith("已提交、等验收 1 项") for line in facts)
    assert any(line.startswith("待接受：合成模具 T1 样品") for line in steps)
