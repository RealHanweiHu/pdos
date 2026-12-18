"""Business-flow review 12-16, gap 3: an ECN handed over at project closure stays workable.

The close receipt hands an open engineering change to sustaining engineering or to a named
follow-up owner. Before this fix the original change became read-only (``project_closed``) the
moment the project closed, so the person who took it over could only look at it. Now the same
change keeps its normal actions; a change the close cancelled stays history.
"""

# ruff: noqa: F811 -- named pytest fixtures are resolved by pytest.

import pytest

from projects import test_sustaining_quality_d962_pg as flow
from projects.test_lifecycle_d962_pg import path
from projects.test_sustaining_quality_d962_pg import configuration, knowledge_work  # noqa: F401


@pytest.mark.parametrize("handoff", ["sustaining", "follow_up", "cancel"])
def test_closed_project_ecn_continues_only_when_handed_over(knowledge_work, monkeypatch, handoff):
    work = knowledge_work
    actor = work.setup
    original = flow.accepted
    facts = {}

    def read(endpoint, change_id):
        response = actor.client.get(
            path(actor) + "/change-execution/" + endpoint,
            headers=actor.headers,
            params={"change_id": change_id},
        )
        assert response.status_code == 200, (endpoint, response.text)
        return response.json()

    def observe(setup, command, *a, **kw):
        if command["operation"] != "project.close":
            return original(setup, command, *a, **kw)
        ecn = next(i for i in command["payload"]["dispositions"] if i["kind"] == "ecn")
        if handoff == "follow_up":
            ecn.update(action="follow_up", follow_up_owner_id=str(actor.human))
        elif handoff == "cancel":
            ecn.update(action="cancel", reason="结项时决定不再办理这张变更")
        before = read("order-context", ecn["id"])

        def preview():
            return flow.send(
                work,
                flow.command(
                    work,
                    "change.request.withdraw",
                    {
                        "change_id": ecn["id"],
                        "visibility": before["change"]["visibility"],
                        "expected_change_revision": ecn["revision"],
                        "reason": "核对结项移交后的办理入口",
                    },
                ),
                preview=True,
            )

        facts["before_preview"] = preview().status_code
        result = original(setup, command, *a, **kw)
        after = read("order-context", ecn["id"])
        facts.update(
            after_preview=preview().status_code,
            read_only=after.get("read_only"),
            handover=after.get("handover"),
            change_id=ecn["id"],
            same=after["change"] == before["change"],
        )
        return result

    monkeypatch.setattr(flow, "accepted", observe)
    if handoff == "cancel":
        # The reused flow ends by expecting the ECN in the sustaining list; a cancelled one is not.
        with pytest.raises(AssertionError):
            flow.test_located_complaint_in_sustaining_without_test_run(work, False)
    else:
        flow.test_located_complaint_in_sustaining_without_test_run(work, False)

    assert facts["before_preview"] == 200
    assert facts["same"]
    if handoff == "cancel":
        assert facts["after_preview"] == 409
        assert facts["read_only"]["reason"] == "project_closed"
        assert facts["handover"] is None
        return
    assert facts["after_preview"] == 200, facts
    assert facts["read_only"] is None
    assert facts["handover"]["action"] == handoff
    home = actor.client.get(path(actor) + "/sustaining", headers=actor.headers).json()
    item = next(i for i in home["items"] if i["kind"] == "ecn" and i["id"] == facts["change_id"])
    assert item["action"] == handoff
