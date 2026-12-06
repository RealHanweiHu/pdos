"""Personal inbox reads real deadlines under the current person's access."""

# ruff: noqa: F811 -- imported fixtures supply the real work command environment.
from datetime import timedelta
from uuid import uuid4

from projects.external_wait_pg import test_workflow as waits
from projects.fulfillment_pg.test_workflow import _task_ref
from projects.work_pg.test_followup_pg import step
from projects.work_pg.test_workflow import clock_fields, original_security_work, work  # noqa: F401

from pdos_next.core.models import now
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, COMMIT, CREATE, START, SUBMIT

ROOT = "/v1/personal/inbox"


def headers(case, person):
    return {"Authorization": f"Bearer {case.setup.tokens[person]}"}


def reminders(case, person):
    r = case.setup.client.get(ROOT + "/reminders", headers=headers(case, person))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_promise_is_private_readable_once_and_retires_on_submission(work):
    s = work.setup
    item = step(
        work,
        CREATE,
        title="合成图纸",
        goal="交付图纸",
        outcomes=[{"key": "drawing", "text": "图纸", "required": True}],
        plan_task=None,
    )
    assigned = step(
        work, ASSIGN, task=_task_ref(item), assignee_id=str(s.peer), recipient_id=str(s.human)
    )
    accepted = step(work, ACCEPT, task=_task_ref(assigned), actor=s.peer)
    assert reminders(work, s.peer) == []
    promise = step(
        work,
        COMMIT,
        task=_task_ref(accepted),
        actor=s.peer,
        recipient_id=str(s.human),
        outcome_keys=["drawing"],
        promised_at=(now() + timedelta(hours=2)).isoformat(),
        original_timezone="Asia/Shanghai",
        calendar_id=None,
        replaces=None,
    )
    [row] = reminders(work, s.peer)
    assert (row["kind"], row["phase"], row["task_id"]) == (
        "commitment",
        "due_soon",
        item["result"]["task_id"],
    )
    assert not reminders(work, s.human) and not reminders(work, s.other_human)
    state = dict(
        kind="reminder",
        target_id=row["id"],
        expected_revision=0,
        observed_token=row["reading_token"],
        mark_read=True,
        archived=True,
        followed=False,
        request_key=str(uuid4()),
    )

    def save(body, person=s.peer):
        return s.client.post(ROOT + "/states", headers=headers(work, person), json=body)

    assert save(state, s.human).status_code == 409
    saved = save(state)
    assert saved.status_code == 200, saved.text
    assert save(state).json() == saved.json()
    assert reminders(work, s.peer) == [row]
    step(
        work,
        COMMIT,
        task=_task_ref(accepted),
        actor=s.peer,
        recipient_id=str(s.human),
        outcome_keys=["drawing"],
        promised_at=(now() - timedelta(hours=2)).isoformat(),
        original_timezone="Asia/Shanghai",
        calendar_id=None,
        replaces={"id": promise["subject_id"], "revision": promise["subject_revision"]},
    )
    [changed] = reminders(work, s.peer)
    assert changed["id"] == row["id"] and changed["phase"] == "overdue"
    assert changed["reading_token"] != row["reading_token"]
    assert save({**state, "expected_revision": 1, "request_key": str(uuid4())}).status_code == 409
    started = step(work, START, task=_task_ref(accepted), actor=s.peer, **clock_fields())
    step(
        work,
        SUBMIT,
        task=_task_ref(started),
        actor=s.peer,
        **clock_fields(),
        results=[
            {"key": "drawing", "text": "图纸已提交", "status": "present", "sources": [work.source]}
        ],
    )
    assert reminders(work, s.peer) == []


def test_follow_up_is_for_responsible_person_and_stops_on_reply(work):
    s = work.setup
    record = {**waits.create_record(), "next_check_at": (now() - timedelta(minutes=10)).isoformat()}
    _, receipt = waits.execute(work, record, actor=s.peer)
    [row] = reminders(work, s.peer)
    assert (row["kind"], row["phase"], row["id"]) == (
        "external_check",
        "check",
        receipt["result"]["wait_id"],
    )
    assert not reminders(work, s.human)
    wait = waits.waiting(work, row["id"], actor=s.peer)
    waits.execute(
        work,
        {
            "action": "reply",
            "status": "received",
            "at": now().isoformat(),
            "text": "已收到回复",
            "original_timezone": waits.TIMEZONE,
        },
        wait=waits.reference(wait),
        actor=s.peer,
    )
    assert reminders(work, s.peer) == []


def test_reassigned_commitment_leaves_original_assignees_inbox(work):
    from projects.work_pg import test_changes as changes
    from projects.work_pg import test_workflow as flow

    s = work.setup
    ref = changes.accepted_task(work, "drawing", s.peer)
    initial = flow.workspace(work)["commitments"][0]
    step(
        work,
        COMMIT,
        task=ref,
        actor=s.peer,
        recipient_id=str(s.human),
        outcome_keys=["drawing"],
        promised_at=(now() + timedelta(minutes=20)).isoformat(),
        original_timezone="UTC",
        calendar_id=None,
        replaces={"id": initial["id"], "revision": initial["revision"]},
    )
    assert len(reminders(work, s.peer)) == 1
    change = flow.payload(work, task=ref, assignee_id=str(s.human), recipient_id=str(s.human))
    request = changes.propose(work, ASSIGN, change)
    changes.decide(work, request, 1, "accepted", s.peer)  # P241: auto-applied by the owner
    assert flow.workspace(work)["change_requests"][0]["state"] == "applied"
    assert not reminders(work, s.peer) and not reminders(work, s.human)
