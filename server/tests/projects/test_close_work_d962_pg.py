# ruff: noqa: F811 -- pytest resolves fixtures by name.

from originals.test_original_security import security_work as original_security_work  # noqa: F401

from projects.external_wait_pg.test_workflow import create_record
from projects.external_wait_pg.test_workflow import execute as wait_execute
from projects.test_lifecycle_d962_pg import lifecycle, path
from projects.test_project_first_plan import accepted, post
from projects.work_pg.test_workflow import ASSIGN, CREATE, execute, payload, work  # noqa: F401


def create_task(work, title):
    _, receipt = execute(
        work,
        CREATE,
        payload(
            work,
            title=title,
            goal="Follow actual customer return",
            outcomes=[{"key": "report", "text": "Traceable findings", "required": True}],
            plan_task=None,
        ),
    )
    return receipt["result"]["task_id"]


def test_transfer_existing_open_task_can_still_be_assigned(work):
    task = create_task(work, "Open task before owner change")
    setup = work.setup
    accepted(
        setup,
        lifecycle(
            setup,
            "project.owner.transfer",
            project_id=str(work.project_id),
            expected_project_revision=1,
            new_owner_id=str(setup.peer),
        ),
    )
    execute(
        work,
        ASSIGN,
        payload(
            work,
            task={"id": task, "revision": 1},
            assignee_id=str(setup.peer),
            recipient_id=str(setup.peer),
        ),
        actor=setup.peer,
    )


def test_close_wait_task_all_dispositions_and_knowledge_flow(work):
    setup = work.setup
    task = create_task(work, "Reasoned cancellation")
    carried = create_task(work, "Named follow-up")
    _, wait = wait_execute(work, create_record())
    endpoint = path(setup) + f"/projects/{work.project_id}/close-review"
    review = setup.client.get(endpoint, headers=setup.headers).json()
    items = review["items"]
    assert {(x["kind"], x["id"]) for x in items} == {
        ("task", task),
        ("task", carried),
        ("wait", wait["result"]["wait_id"]),
    }

    def close(rows):
        return lifecycle(
            setup,
            "project.close",
            project_id=str(work.project_id),
            expected_project_revision=1,
            dispositions=rows,
        )

    assert post(setup, close([]), True).status_code == 409
    dispositions = []
    for x in items:
        d = {k: x[k] for k in ("kind", "id", "revision")}
        if x["id"] == task:
            d.update(action="cancel", reason="Closed after a separate investigation")
        elif x["id"] == carried:
            d.update(action="follow_up", follow_up_owner_id=str(setup.peer))
        else:
            d["action"] = "sustaining"
        dispositions.append(d)
    no_reason = [{k: v for k, v in r.items() if k != "reason"} for r in dispositions]
    assert post(setup, close(no_reason), True).status_code == 422
    command = close(dispositions)
    command["payload"]["lessons"] = ["Verify air leakage after long storage"]
    command["payload"]["lesson_sources"] = [work.source]
    command["source_read_set"] = [{"artifact_id": work.source["id"], "expected_revision": 1}]
    saved, _ = accepted(setup, command)
    assert saved["result"]["status"] == "closed"
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from pdos_next.domain.my_work.notifications.models import Notification

    with Session(setup.admin) as db:
        recipient = db.scalar(
            select(Notification.recipient_id).where(
                Notification.subject_id == work.project_id,
                Notification.reason == "project.close.follow_up",
            )
        )
        assert recipient == setup.peer
    data = setup.client.get(path(setup) + "/sustaining", headers=setup.headers).json()
    assert {x["id"] for x in data["items"]} == {carried, wait["result"]["wait_id"]}
    from projects.test_project_first_plan import cmd

    refused = setup.client.post(
        path(setup) + "/project-work/inputs",
        headers=setup.headers,
        json=cmd(
            setup,
            ASSIGN,
            payload(
                work,
                task={"id": task, "revision": 1},
                assignee_id=str(setup.peer),
                recipient_id=str(setup.peer),
            ),
        ),
    )
    assert refused.status_code == 409, refused.text
    from projects.work_pg.test_workflow import workspace

    native = {t["id"]: t for t in workspace(work)["tasks"]}
    assert native[task]["state"] == "cancelled"
    assert native[task]["project_close"]["receipt_id"] == saved["id"]
    assert native[carried]["project_close"]["follow_up_owner_id"] == str(setup.peer)
    wait_execute(
        work,
        {"action": "close", "result": "Customer replied"},
        wait={"id": wait["result"]["wait_id"], "revision": 1},
    )
    refreshed = setup.client.get(path(setup) + "/sustaining", headers=setup.headers).json()
    assert {x["id"] for x in refreshed["items"]} == {carried}
    offers = setup.client.get(endpoint, headers=setup.headers).json()["knowledge_candidates"]
    assert len(offers) == 1
    from knowledge.pg.test_publication import command as knowledge_command
    from knowledge.pg.test_publication import prepare, send

    candidate = prepare(
        work,
        knowledge_command(work, offers[0]["operation"], offers[0]["payload"], category_only=True),
    )
    stored = send(work, candidate)
    assert stored.status_code == 200, stored.text
    assert stored.json()["result"]["status"] == "draft"
    assert stored.json()["product_id"] is None


def test_closed_project_cadence_stops_before_admission(work):
    from automations.pg.test_manual_workflow import reading
    from automations.pg.test_status_cadence_pg import _activate, _cadence, _enable, _ready, _spec

    from pdos_next.domain.automations.service_runtime import tick

    setup = work.setup
    rule_id, grant = _activate(setup, _spec(work, _ready(setup), _enable(setup, "work_management")))
    assert _cadence(work)["cadence"]["rule_id"] == rule_id
    accepted(
        setup,
        lifecycle(
            setup,
            "project.close",
            project_id=str(work.project_id),
            expected_project_revision=1,
            dispositions=[],
        ),
    )
    assert tick(setup.engine, grant) == {"state": "stopped", "wake_at": None, "reason": "PAUSED"}
    rule = reading(setup, rule_id)["rule"]
    assert rule["state"] == rule["service_grant"]["state"] == "paused"
    assert rule["admitted_count"] == 0
    assert _cadence(work)["cadence"] is None


def test_review_uses_open_issue_and_offers_resolved_issue_for_category(work):
    from uuid import uuid4

    setup = work.setup
    root = path(setup) + f"/projects/{work.project_id}"

    def track(**body):
        saved = setup.client.post(
            root + "/tracking",
            headers=setup.headers,
            json={**body, "request_key": str(uuid4())},
        )
        assert saved.status_code == 201, saved.text
        return saved.json()["id"]

    opened = track(
        kind="issue", source="customer", description="Nozzle should tolerate cold storage"
    )
    closed = track(kind="issue", source="review", description="Gauge drift after shipping")
    track(kind="close", issue_id=closed, resolution="Use the calibrated transit fixture")
    review = setup.client.get(root + "/close-review", headers=setup.headers).json()
    assert [(v["kind"], v["id"]) for v in review["items"]] == [("issue", opened)]
    item = review["items"][0]
    choice = {k: item[k] for k in ("id", "revision", "kind")} | {
        "action": "sustaining",
        "reason": "Retain the cold storage investigation",
    }
    receipt, _ = accepted(
        setup,
        lifecycle(
            setup,
            "project.close",
            project_id=str(work.project_id),
            expected_project_revision=review["revision"],
            dispositions=[choice],
        ),
    )
    review = setup.client.get(root + "/close-review", headers=setup.headers).json()
    assert review["closure"]["receipt_id"] == receipt["id"]
    offers = review["knowledge_candidates"]
    assert [v["payload"]["lesson"] for v in offers] == ["Use the calibrated transit fixture"]
    from knowledge.pg.test_publication import command as knowledge_command
    from knowledge.pg.test_publication import prepare, send

    offered = {**offers[0]["payload"], "sources": [work.source]}
    draft = send(
        work,
        prepare(work, knowledge_command(work, offers[0]["operation"], offered, category_only=True)),
    )
    assert draft.status_code == 200, draft.text
    assert draft.json()["product_id"] is None
    track(kind="close", issue_id=opened, resolution="Recovered through sustaining")
    assert (
        setup.client.get(path(setup) + "/sustaining", headers=setup.headers).json()["items"] == []
    )
