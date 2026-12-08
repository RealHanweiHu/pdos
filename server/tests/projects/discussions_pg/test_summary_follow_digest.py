"""D370: unread follow changes held for the daily digest reach the personal summary.

The summary reads them through the person's own notification list: once read in the
inbox they are gone from it, and another person's digest never appears.
"""

from g0_fixture import create_g0_project

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.my_work import summary as personal_summary
from pdos_next.domain.my_work.summary_schemas import Selection
from projects.discussions_pg import helpers as h


def _digest_on(setup, project):
    saved = setup.client.post(
        "/v1/personal/notification-preferences",
        headers=h.headers(setup, setup.human),
        json={
            "project_id": project.project_id,
            "level": "all",
            "muted": False,
            "digest": True,
            "expected_revision": 0,
        },
    )
    assert saved.status_code == 200, saved.text


def _summary(setup, person, **selection):
    with tenant_session(
        setup.engine, setup.tenant, actor_id=person, requester_id=person, read_snapshot=True
    ) as session:
        return personal_summary.read(
            session, Context(setup.tenant, person, person), Selection(**selection)
        ).model_dump(mode="json")


def _follow_items(value):
    return [
        item
        for group in value["groups"]
        for item in group["items"]
        if item["kind"] == "follow_change"
    ]


def test_unread_follow_digest_is_in_the_personal_summary(setup):
    project = create_g0_project(setup, visibility="private")
    topic = h.start_topic(setup, project, setup.human, "供应商沟通", "开始")
    _digest_on(setup, project)
    h.reply(setup, project, setup.peer, topic["thread"]["id"], "收到，周五前回复")
    [note] = h.notes(setup, setup.human, view="digest", channel="following")["items"]

    value = _summary(setup, setup.human)
    [item] = _follow_items(value)
    assert item["id"] == "follow_change:" + note["id"] and item["group"] == "following"
    assert item["object"]["project_id"] == str(project.project_id)
    assert "供应商沟通" in item["title"] and item["state_as_recorded"] == "unread_follow_change"
    assert any(c["source"] == "follow_digest" and c["returned"] == 1 for c in value["coverage"])
    # Not subscribed to the following group: not read at all.
    assert _follow_items(_summary(setup, setup.human, groups=("action", "waiting"))) == []
    # The peer's own summary never shows the owner's digest.
    assert _follow_items(_summary(setup, setup.peer)) == []
    # Read in the inbox, gone from the next summary.
    h.note_state(setup, setup.human, "read", [note["id"]])
    assert _follow_items(_summary(setup, setup.human)) == []
