"""D368 (design §7.1 “被提及于”): where a task is @-referenced, from threads one can open."""

# ruff: noqa: F811 -- imported marked database fixtures
from uuid import uuid4

from g0_fixture import add_category_human

from projects.discussions_pg import helpers as h
from projects.discussions_pg.test_handover_and_tasks import _task, private_work  # noqa: F401
from projects.work_pg.test_workflow import original_security_work  # noqa: F401


def backlinks(setup, project, task, person, *, expect=200):
    response = setup.client.get(
        h.project_root(setup, project) + f"/tasks/{task}/mentioned-in",
        headers=h.headers(setup, person),
    )
    assert response.status_code == expect, response.text
    return response.json()


def test_a_task_lists_where_it_is_mentioned_and_only_what_the_reader_may_open(private_work):
    work, setup = private_work, private_work.setup
    project = work.g0
    task = _task(work)
    other = _task(work, "合成测试计划")
    token = f"@[合成样机图纸](task:{task})"

    topic = h.start_topic(setup, project, setup.human, "图纸评审", f"先看 {token} 再定")
    h.comment(setup, project, setup.peer, "work_task", other, f"依赖 {token}")
    # A mention in the task's own comments is not a backlink.
    h.comment(setup, project, setup.human, "work_task", task, f"见 {token}")

    found = backlinks(setup, project, task, setup.peer)
    assert [item["thread_kind"] for item in found["items"]] == ["work_task", "project"]
    assert found["items"][1]["title"] == "图纸评审"
    assert found["items"][1]["excerpt"] == "先看 @合成样机图纸 再定"
    assert found["items"][0]["title"] == "任务「合成测试计划」的评论"
    assert found["items"][0]["author_name"]

    # A category member outside the private project's audience reads nothing.
    newcomer = add_category_human(setup, name="合成新成员")
    backlinks(setup, project, task, newcomer, expect=403)

    # A retracted message no longer links back.
    message = topic["messages"][0] if "messages" in topic else topic["message"]
    retracted = setup.client.post(
        h.project_root(setup, project)
        + f"/discussions/{topic['thread']['id']}/messages/{message['id']}/retract",
        headers=h.headers(setup, setup.human),
        json={"expected_revision": message["revision"], "request_key": str(uuid4())},
    )
    assert retracted.status_code == 200, retracted.text
    assert [i["thread_kind"] for i in backlinks(setup, project, task, setup.human)["items"]] == [
        "work_task"
    ]
