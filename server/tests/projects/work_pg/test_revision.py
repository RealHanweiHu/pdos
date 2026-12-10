"""Real named task maintenance preserves acceptance and request history."""

from copy import deepcopy
from uuid import UUID

from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, REVISE
from projects.test_project_first_plan import cmd
from tests.projects.work_pg.test_workflow import (
    execute,
    inputs,
    original_security_work,  # noqa: F401
    payload,
    preview,
    refused,
    send,
    task,
    work,  # noqa: F401
    workspace,
)


def test_owner_revision_and_assignee_cancellation_retain_history(work):  # noqa: F811
    setup = work.setup
    _, created = execute(
        work,
        CREATE,
        payload(
            work,
            title="Synthetic manual task",
            goal="Deliver the reviewed report",
            outcomes=[{"key": "report", "text": "Actual report", "required": True}],
        ),
    )
    work.task_id = UUID(created["result"]["task_id"])
    ref = task(work, "proposed")
    refused(
        work, REVISE, payload(work, task=ref, action="edit", title="Other title"), actor=setup.peer
    )
    first = deepcopy(workspace(work)["tasks"][0])
    _, revision = execute(
        work,
        REVISE,
        payload(
            work,
            task=ref,
            action="edit",
            title="Named revised manual task",
        ),
    )
    current = task(work, "proposed")
    assert current["revision"] == 2
    assert workspace(work)["tasks"][0]["history"][0]["id"] == first["version_id"]
    assert revision["id"] != created["id"]
    execute(
        work,
        ASSIGN,
        payload(
            work,
            task=current,
            assignee_id=str(setup.peer),
            recipient_id=str(setup.human),
        ),
    )
    execute(work, ACCEPT, payload(work, task=task(work, "assigned")), actor=setup.peer)
    accepted = task(work, "accepted")
    # P251 item 7 (D821): the owner may now change a started task directly (covered in
    # test_owner_task_relief_pg); someone who is neither owner nor executor still may not.
    from projects.work_pg.test_owner_task_relief_pg import _person

    refused(
        work,
        REVISE,
        payload(work, task=accepted, action="cancel"),
        actor=_person(work, "Synthetic outsider"),
    )
    stale, _ = inputs(
        work,
        REVISE,
        payload(
            work,
            task=accepted,
            action="edit",
            goal="Old preview goal",
        ),
        actor=setup.peer,
    )
    stale = preview(work, stale, actor=setup.peer)
    execute(
        work,
        REVISE,
        payload(
            work,
            task=accepted,
            action="edit",
            goal="Assignee confirms a revised result",
        ),
        actor=setup.peer,
    )
    assert send(work, stale, actor=setup.peer).status_code == 409
    command, cancelled = execute(
        work,
        REVISE,
        payload(
            work,
            task=task(work, "accepted"),
            action="cancel",
        ),
        actor=setup.peer,
    )
    replay = send(work, command, actor=setup.peer)
    assert replay.status_code == 200 and replay.json()["id"] == cancelled["id"]
    result = workspace(work)
    assert result["tasks"][0]["state"] == "cancelled"
    assert result["tasks"][0]["cancellation"]["actor_id"] == str(setup.peer)
    refused(
        work,
        REVISE,
        payload(work, task=task(work, "cancelled"), action="edit", title="Reopen"),
        actor=setup.peer,
    )
    assert (
        send(work, cmd(setup, REVISE, payload(work, task=accepted, action="cancel"))).status_code
        == 409
    )


def test_unaccepted_merge_keeps_sources_supersession_and_atomic_recovery(work, monkeypatch):  # noqa: F811
    from hashlib import sha256

    from pdos_next.domain.projects.work import owner
    from pdos_next.errors import DomainError
    from tests.projects.work_pg.test_workflow import snapshots

    content = "Synthetic second merge evidence"
    registered = send(
        work,
        cmd(
            work.setup,
            "evidence.artifact.register",
            {
                "title": "Second merge source",
                "source_label": "Synthetic local source",
                "content": content,
                "visibility": "category",
            },
        ),
    )
    assert registered.status_code == 200, registered.text
    second = {
        "kind": "artifact",
        "id": registered.json()["subject_id"],
        "revision": 1,
        "position": "line:1;quote_sha256:" + sha256(content.encode()).hexdigest(),
    }
    _, target = execute(
        work,
        CREATE,
        payload(
            work,
            title="Retained delivery",
            goal="Keep the drawing output",
            outcomes=[{"key": "drawing", "text": "Drawing", "required": True}],
        ),
    )
    target_ref = {"id": target["result"]["task_id"], "revision": 1}
    _, source = execute(
        work,
        CREATE,
        payload(
            work,
            title="Inspection delivery",
            goal="Keep the inspection output",
            sources=[second],
            outcomes=[{"key": "inspection", "text": "Inspection", "required": True}],
        ),
    )
    source_ref = {"id": source["result"]["task_id"], "revision": 1}
    execute(
        work,
        ASSIGN,
        payload(
            work,
            task=source_ref,
            assignee_id=str(work.setup.peer),
            recipient_id=str(work.setup.human),
            sources=[second],
        ),
    )
    source_ref["revision"] = 2
    data = payload(
        work,
        task=target_ref,
        action="merge",
        merge_from=[source_ref],
        title="Combined drawing and inspection",
        sources=[work.source, second],
        outcomes=[
            {"key": "drawing", "text": "Drawing", "required": True},
            {"key": "inspection", "text": "Inspection", "required": True},
        ],
    )
    request, material = inputs(work, REVISE, data)
    assert material["review"]["merge_effects"][0]["task"] == source_ref
    prepared = preview(work, request)
    before = snapshots(work)
    actual_after = owner.after_fact

    def interrupted(s, ctx, operation, subject):
        actual_after(s, ctx, operation, subject)
        if operation == REVISE and str(subject.task_id) == source_ref["id"]:
            raise DomainError("INTEGRATION_REQUIRED", "Synthetic merge tail interruption", 503)

    with monkeypatch.context() as patch:
        patch.setattr(owner, "after_fact", interrupted)
        failed = send(work, prepared)
        assert failed.status_code == 503, failed.text
    assert snapshots(work) == before
    result = send(work, prepared)
    assert result.status_code == 200, result.text
    replay = send(work, prepared)
    assert replay.status_code == 200 and replay.json()["id"] == result.json()["id"]
    rows = {item["id"]: item for item in workspace(work)["tasks"]}
    kept, old = rows[target_ref["id"]], rows[source_ref["id"]]
    assert kept["revision"] == 2 and len(kept["sources"]) == 2
    assert kept["merged_from"] == [source_ref]
    assert old["state"] == "cancelled" and old["revision"] == 3
    assert old["cancellation"]["superseded_by"] == {"id": kept["id"], "revision": kept["revision"]}
    assert len(old["history"]) == 3 and len(kept["history"]) == 2
    assert old["history"][-1]["receipt_id"] != result.json()["id"]
    execute(
        work,
        REVISE,
        payload(
            work,
            task={"id": kept["id"], "revision": 2},
            action="edit",
            goal="Continue the combined scope with both fixed sources",
            sources=kept["sources"],
        ),
    )
    maintained = next(item for item in workspace(work)["tasks"] if item["id"] == kept["id"])
    assert maintained["merged_from"] == [source_ref] and len(maintained["sources"]) == 2
    refused(
        work,
        REVISE,
        {**data, "task": {"id": kept["id"], "revision": 3}},
        actor=work.setup.human,
        expected=(409,),
    )
