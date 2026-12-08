"""D397: a thread @小Pai run end to end — the real graph workflow, then the reply delivered.

The run is started by posting in the thread through the app, executed node by node by the
production 小Pai graph on a local Temporal server with a scripted provider (no real model),
and its reply is delivered by the production delivery code. Nothing is stood in for.
"""

# ruff: noqa: F811 -- imported marked database fixtures
from uuid import uuid4

import pytest
from g0_fixture import create_g0_project

from projects.discussions_pg import helpers as h
from projects.discussions_pg.test_agent_thread import XIAOPAI, deliver, requests
from tests.agent.kernel import xiaopai_graph_plugin_harness as harness
from tests.agent.kernel.xiaopai_graph_plugin_harness import final, prepare, serve

pytestmark = pytest.mark.skipif(
    not harness.BINARY.is_file(), reason="Inspected local Temporal binary required"
)


def test_thread_run_completes_on_the_graph_and_its_reply_is_delivered(setup, monkeypatch):
    stack = prepare(setup, monkeypatch, [final()])
    project = create_g0_project(setup, visibility="private")

    async def body(context):
        posted = await context.http.post(
            h.project_root(setup, project) + "/discussions",
            headers=h.headers(setup, setup.human),
            json={"title": "样机评审", "body": f"{XIAOPAI} 总结一下", "request_key": str(uuid4())},
        )
        assert posted.status_code == 201, posted.text
        thread_id = posted.json()["thread"]["id"]
        [request] = requests(setup, thread_id)
        result = await context.result(request.run_id)
        assert result == {"run_id": str(request.run_id), "status": "completed"}
        (history,) = await context.histories(request.run_id)
        return thread_id, request, history

    thread_id, request, history = serve(stack, body)
    assert stack.client.calls == 1
    assert harness.scheduled(history)[0] == "open_xiaopai_graph_run"
    saved = harness.row(setup, request.run_id)
    assert saved.state == "completed"

    deliver(setup, request.id)
    view = h.thread(setup, project, setup.human, thread_id)
    replies = [m for m in view["messages"] if "Synthetic verified actual fact" in (m["body"] or "")]
    assert replies, view["messages"]
