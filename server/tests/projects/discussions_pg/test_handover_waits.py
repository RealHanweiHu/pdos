"""D372: a removed member hands over their own open external wait from the handover view."""

# ruff: noqa: F811 -- imported marked database fixtures
from team_fixture import remove_member

from projects.discussions_pg import helpers as h
from projects.discussions_pg.test_handover_and_tasks import private_work  # noqa: F401
from projects.external_wait_pg.test_workflow import create_record, execute, inputs
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401


def test_handover_lists_own_waits_and_hands_one_to_the_owner(private_work):
    work, setup = private_work, private_work.setup
    owner, peer = setup.human, setup.peer
    _, created = execute(work, create_record(), actor=peer)
    wait_id = created["result"]["wait_id"]

    departed = remove_member(setup, work.project_id, peer)
    assert departed["pending"]["external_waits"] == 1

    mine = setup.client.get("/v1/personal/handover", headers=h.headers(setup, peer))
    assert mine.status_code == 200, mine.text
    [entry] = mine.json()["items"]
    [wait] = entry["waits"]
    assert wait["id"] == wait_id and wait["revision"] == 1 and wait["state"] == "open"
    assert wait["title"] == "Synthetic supplier drawing response" and wait["sources"]

    # The handover view's action: hand the wait to the project owner, citing its own sources.
    command = inputs(
        work,
        {"action": "transfer_request", "to_id": str(owner)},
        wait={"id": wait_id, "revision": wait["revision"]},
        actor=peer,
    )
    assert command["payload"]["sources"]
    sent = flow.send(work, command, actor=peer)
    assert sent.status_code == 200, sent.text
    assert sent.json()["result"]["wait_id"] == wait_id
