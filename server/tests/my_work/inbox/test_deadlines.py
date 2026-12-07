"""Personal inbox reads real deadlines under the current person's access."""

# ruff: noqa: F811 -- imported fixtures supply the real work command environment.
from datetime import timedelta

from projects.external_wait_pg import test_workflow as waits
from projects.work_pg.test_workflow import clock_fields, original_security_work, work  # noqa: F401

from pdos_next.core.models import now

ROOT = "/v1/personal/inbox"


def headers(case, person):
    return {"Authorization": f"Bearer {case.setup.tokens[person]}"}


def reminders(case, person):
    r = case.setup.client.get(ROOT + "/reminders", headers=headers(case, person))
    assert r.status_code == 200, r.text
    return r.json()["items"]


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
