"""P251 items 7 and 9 (D821) on real PostgreSQL.

- The project owner edits or cancels a started task directly; its executor is told and may
  object once; the objection waits in the owner's "要我决定" until the owner changes the task
  again or keeps the change, which the executor hears about. Nobody else may object.
- A submitted task whose recipient has been deactivated can be reviewed by the owner on
  their behalf; the review records it, and before that the owner is refused.
- The owner names a team member as weekly-report delegate, who may then publish it; clearing
  the delegate takes that back, and only the owner may name one.
"""

from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from pdos_next.core.models import Grant, LoginSession, Principal, now
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import digest
from pdos_next.domain.projects.work.constants import REVIEW, REVISE, START, STATUS, SUBMIT
from projects.team_pg.test_project_team import change as team_change
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _assign, _create, _row
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _notes(work, person, reason):
    response = work.setup.client.get(
        "/v1/personal/notifications", headers=flow.headers(work, person)
    )
    assert response.status_code == 200, response.text
    return [
        item
        for item in response.json()["items"]
        if item["subject_id"] == str(work.task_id) and item["reason"] == reason
    ]


def _attention(work, person, kind):
    response = work.setup.client.get(
        "/v1/personal/attention?queue=decide", headers=flow.headers(work, person)
    )
    assert response.status_code == 200, response.text
    return [item for item in response.json()["items"] if item["kind"] == kind]


def _started(work):
    peer = work.setup.peer
    assigned = _assign(work, _create(work, now() + timedelta(days=6)), peer)
    flow.execute(work, START, flow.payload(work, task=assigned, **flow.clock_fields()), actor=peer)
    return flow.task(work, "in_progress")


def _object(work, person, task, reason="这个期限做不完，样件下周才到"):
    return work.setup.client.post(
        flow.root(work) + f"/project-work/objections?project_id={work.project_id}",
        headers=flow.headers(work, person),
        json={
            "task_id": task["id"],
            "task_revision": task["revision"],
            "reason": reason,
            "request_key": str(uuid4()),
        },
    )


def _person(work, name):
    """A third active member of the tenant with a write grant and a login."""
    setup = work.setup
    identity, token = uuid4(), f"relief-{uuid4().hex}"
    with Session(setup.admin) as s, s.begin():
        s.add(Principal(id=identity, tenant_id=setup.tenant, name=name, kind="human"))
        s.flush()
        s.add(
            Grant(
                tenant_id=setup.tenant,
                category_id=setup.category,
                principal_id=identity,
                can_write=True,
                expires_at=now() + timedelta(hours=1),
            )
        )
        s.add(
            LoginSession(
                tenant_id=setup.tenant,
                principal_id=identity,
                token_hash=digest(token),
                expires_at=now() + timedelta(hours=1),
            )
        )
    setup.tokens[identity] = token
    return identity


def test_owner_changes_a_started_task_directly_and_the_executor_may_object(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    started = _started(work)
    later = (now() + timedelta(days=9)).replace(microsecond=0)
    flow.execute(
        work,
        REVISE,
        flow.payload(
            work, task=started, action="edit", due_at=later.isoformat(), reason="客户提前评审"
        ),
    )
    row = _row(work)
    assert row["state"] == "in_progress"
    change = row["owner_change"]
    assert change["action"] == "edit" and change["revision"] == row["revision"]
    assert change["objection"] is None
    told = _notes(work, setup.peer, "task.owner_changed")
    assert len(told) == 1 and told[0]["category"] == "assigned"
    changed = {"id": row["id"], "revision": row["revision"]}
    # Only the executor objects; the owner cannot object to their own change.
    assert _object(work, setup.human, changed).status_code == 403
    objected = _object(work, setup.peer, changed)
    assert objected.status_code == 201, objected.text
    assert _object(work, setup.peer, changed).status_code == 409
    [item] = _attention(work, setup.human, "task_objection")
    assert "样件下周才到" in item["title"]
    [note] = _notes(work, setup.human, "task.objection")
    assert note["category"] == "decide" and note["snippet"] == "这个期限做不完，样件下周才到"
    assert _row(work)["owner_change"]["objection"]["reason"] == "这个期限做不完，样件下周才到"
    # The peer cannot answer it; the owner keeps the change, and the executor hears it.
    objection_id = objected.json()["id"]
    keep = flow.root(work) + (
        f"/project-work/objections/{objection_id}/keep?project_id={work.project_id}"
    )
    body = {"reason": "客户评审定了，不能再晚", "request_key": str(uuid4())}
    assert (
        setup.client.post(keep, headers=flow.headers(work, setup.peer), json=body).status_code
        == 403
    )
    kept = setup.client.post(keep, headers=flow.headers(work), json=body)
    assert kept.status_code == 201, kept.text
    assert setup.client.post(keep, headers=flow.headers(work), json=body).json()["replayed"]
    assert not _attention(work, setup.human, "task_objection")
    [answer] = _notes(work, setup.peer, "task.change_kept")
    assert answer["snippet"] == "客户评审定了，不能再晚"
    assert _row(work)["owner_change"]["objection"]["kept"]["reason"] == "客户评审定了，不能再晚"


def test_changing_the_task_again_answers_the_objection_and_cancel_is_direct(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    started = _started(work)
    flow.execute(
        work,
        REVISE,
        flow.payload(
            work, task=started, action="edit", goal="交付可核对的泵测报告和原始数据", reason="补充"
        ),
    )
    row = _row(work)
    assert (
        _object(work, setup.peer, {"id": row["id"], "revision": row["revision"]}).status_code == 201
    )
    assert _attention(work, setup.human, "task_objection")
    flow.execute(
        work,
        REVISE,
        flow.payload(
            work,
            task={"id": row["id"], "revision": row["revision"]},
            action="cancel",
            reason="客户取消了这项测试",
        ),
    )
    assert not _attention(work, setup.human, "task_objection")
    cancelled = _row(work)
    assert cancelled["state"] == "cancelled" and cancelled["owner_change"]["action"] == "cancel"
    assert len(_notes(work, setup.peer, "task.owner_changed")) >= 1
    # The executor's own edit of their started task is not an owner change: no objection.
    assert cancelled["owner_change"]["objection"] is None


def test_owner_reviews_for_a_deactivated_recipient(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    receiver = _person(work, "Synthetic receiver")
    proposed = _create(work, now() + timedelta(days=6))
    flow.execute(
        work,
        "work.task.assign",
        flow.payload(
            work,
            task=proposed,
            assignee_id=str(setup.peer),
            recipient_id=str(receiver),
            reason="分派",
        ),
    )
    assigned = flow.task(work, "assigned")
    flow.execute(
        work, START, flow.payload(work, task=assigned, **flow.clock_fields()), actor=setup.peer
    )
    in_progress = flow.task(work, "in_progress")
    results = [{"key": "report", "text": "报告见附件", "status": "present"}]
    flow.execute(
        work,
        SUBMIT,
        flow.payload(work, task=in_progress, results=results, **flow.clock_fields()),
        actor=setup.peer,
    )
    submitted = flow.task(work, "submitted")
    review = flow.payload(
        work,
        task=submitted,
        decision="accepted",
        checks=flow.checks("report"),
        **flow.clock_fields(),
    )
    # While the recipient can still act, the owner cannot review for them.
    flow.refused(work, REVIEW, review, actor=setup.human)
    assert not _attention(work, setup.human, "task_recipient_unavailable")
    assert _row(work).get("recipient_unavailable") is False
    with Session(setup.admin) as s, s.begin():
        s.execute(update(Principal).where(Principal.id == receiver).values(active=False))
    [item] = _attention(work, setup.human, "task_recipient_unavailable")
    assert item["source"]["id"] == str(work.task_id)
    assert _row(work)["recipient_unavailable"] is True
    flow.execute(work, REVIEW, review)
    row = _row(work)
    assert row["state"] == "completed"
    assert row["review"]["on_behalf_of"] == str(receiver)
    assert row["review"]["actor_id"] == str(setup.human)
    assert not _attention(work, setup.human, "task_recipient_unavailable")


def test_owner_names_a_weekly_report_delegate_who_may_then_publish(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    project = SimpleNamespace(product_id=setup.product, project_id=work.project_id)
    joined, _ = team_change(setup, project, [{"action": "add", "principal_id": str(setup.peer)}])
    # The G0 fixture may already have put the peer on the team.
    assert joined.status_code == 200 or "already_member" in joined.text, joined.text
    path = flow.root(work) + f"/project-work/status-delegate?project_id={work.project_id}"
    update_payload = flow.payload(
        work, fact_summary="本周完成泵测", next_steps="下周出报告", task_refs=[]
    )
    flow.refused(work, STATUS, update_payload, actor=setup.peer)
    name = {"delegate_id": str(setup.peer), "request_key": str(uuid4())}
    assert (
        setup.client.post(path, headers=flow.headers(work, setup.peer), json=name).status_code
        == 403
    )
    named = setup.client.post(path, headers=flow.headers(work), json=name)
    assert named.status_code == 200, named.text
    assert named.json()["delegate_id"] == str(setup.peer)
    space = flow.workspace(work, actor=setup.peer)
    assert space["status_delegation"] == {"delegate_id": str(setup.peer), "can_publish": True}
    flow.execute(work, STATUS, update_payload, actor=setup.peer)
    [published] = flow.workspace(work)["updates"]
    assert published["actor_id"] == str(setup.peer)
    cleared = setup.client.post(
        path, headers=flow.headers(work), json={"delegate_id": None, "request_key": str(uuid4())}
    )
    assert cleared.status_code == 200 and cleared.json()["delegate_id"] is None
    flow.refused(work, STATUS, update_payload, actor=setup.peer)
    # Someone who is not on the team cannot be named.
    outsider = _person(work, "Synthetic outsider")
    refused = setup.client.post(
        path,
        headers=flow.headers(work),
        json={"delegate_id": str(outsider), "request_key": str(uuid4())},
    )
    assert refused.status_code == 422, refused.text
    assert UUID(str(setup.peer))
