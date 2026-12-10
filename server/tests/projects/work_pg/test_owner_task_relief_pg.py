"""P270 (simplified D821 / P251 items 7 and 9) on real PostgreSQL.

- The project owner edits or cancels a started task directly; its executor is told via
  ``task.owner_changed`` notification (no separate objection table or workflow).
- The project owner can always review/accept any submitted task of their project directly,
  even while the designated recipient is active; unrelated people are still refused.
- Any active project team member (besides the owner) can publish a weekly status update
  directly (no delegation table); someone who is not on the team is refused.
"""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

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


def _started(work):
    peer = work.setup.peer
    assigned = _assign(work, _create(work, now() + timedelta(days=6)), peer)
    flow.execute(work, START, flow.payload(work, task=assigned, **flow.clock_fields()), actor=peer)
    return flow.task(work, "in_progress")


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


def test_owner_edits_and_cancels_started_task_directly_and_notifies_executor(work):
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
    assert "objection" not in change
    told = _notes(work, setup.peer, "task.owner_changed")
    assert len(told) == 1 and told[0]["category"] == "assigned"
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
    cancelled = _row(work)
    assert cancelled["state"] == "cancelled" and cancelled["owner_change"]["action"] == "cancel"


def test_owner_can_always_review_submitted_task_directly(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    receiver = _person(work, "Synthetic receiver")
    outsider = _person(work, "Synthetic outsider")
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
    # Unrelated outsider is still refused.
    flow.refused(work, REVIEW, review, actor=outsider)
    # Project owner can review/accept directly even while recipient is active.
    flow.execute(work, REVIEW, review)
    row = _row(work)
    assert row["state"] == "completed"
    assert row["review"]["actor_id"] == str(setup.human)
    assert "on_behalf_of" not in row["review"]


def test_any_active_project_member_may_publish_weekly_report(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    project = SimpleNamespace(product_id=setup.product, project_id=work.project_id)
    joined, _ = team_change(setup, project, [{"action": "add", "principal_id": str(setup.peer)}])
    assert joined.status_code == 200 or "already_member" in joined.text, joined.text
    update_payload = flow.payload(
        work, fact_summary="本周完成泵测", next_steps="下周出报告", task_refs=[]
    )
    # Active project team member can publish directly without a delegation table.
    space = flow.workspace(work, actor=setup.peer)
    assert space["can_publish_status"] is True
    flow.execute(work, STATUS, update_payload, actor=setup.peer)
    [published] = flow.workspace(work)["updates"]
    assert published["actor_id"] == str(setup.peer)
    # Someone who is not on the project team cannot publish.
    outsider = _person(work, "Synthetic outsider")
    assert flow.workspace(work, actor=outsider)["can_publish_status"] is False
    flow.refused(work, STATUS, update_payload, actor=outsider)
