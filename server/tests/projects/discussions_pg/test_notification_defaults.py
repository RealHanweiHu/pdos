"""D391 / D414: the tenant's notification defaults and working days from its own calendar.

An administrator changes the merge window and 小Pai's mention cooldown; every member
reads them; the cooldown counts the tenant's factory calendar, and the spot-check
weeks begin in that calendar's time zone.
"""

from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from g0_fixture import create_g0_project
from sqlalchemy import text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.my_work.notifications import agent_mentions
from projects.discussions_pg import helpers as h

PATH = "/v1/notification-defaults"
BERLIN = ZoneInfo("Europe/Berlin")


def headers(setup, person):
    return {"Authorization": f"Bearer {setup.tokens[person]}"}


def save(setup, person, *, expected, window=30, days=2, key=None, reason="试点期间放宽"):
    return setup.client.post(
        PATH,
        headers=headers(setup, person),
        json={
            "merge_window_minutes": window,
            "mention_cooldown_days": days,
            "reason": reason,
            "expected_revision": expected,
            "request_key": key or str(uuid4()),
        },
    )


def mention(setup, project):
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.agent,
        requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        ctx = Context(setup.tenant, setup.agent, setup.human, category_id=setup.category)
        return agent_mentions.notify(
            s,
            ctx,
            setup.peer,
            "agent.needs_info",
            project_id=project.project_id,
            kind="project",
            subject_id=project.project_id,
        )


def work_timezone(setup):
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.peer) as s:
        return s.scalar(text("SELECT tenant_work_timezone(:t)"), {"t": setup.tenant})


def test_administrator_sets_the_defaults_and_every_member_reads_them(setup):
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
    first = setup.client.get(PATH, headers=headers(setup, setup.peer)).json()
    assert (first["merge_window_minutes"], first["mention_cooldown_days"]) == (10, 1)
    assert first["revision"] == 0 and first["is_default"] and first["can_manage"] is False
    # Only the administrator saves; the database refuses everyone else as well.
    refused = save(setup, setup.peer, expected=0)
    assert refused.status_code == 403
    assert refused.json()["detail"]["reason"] == "ADMINISTRATOR_REQUIRED"
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.peer) as s:
        assert s.scalar(text("SELECT public.tenant_notification_defaults_next_revision(:t)"),
                        {"t": setup.tenant}) == 1

    key = str(uuid4())
    saved = save(setup, setup.human, expected=0, key=key)
    assert saved.status_code == 200, saved.text
    value = saved.json()
    assert (value["merge_window_minutes"], value["mention_cooldown_days"]) == (30, 2)
    assert value["revision"] == 1 and value["updated_by"]["name"] == "Synthetic owner"
    # A retried save returns what it wrote; the same key with another body is refused.
    assert save(setup, setup.human, expected=0, key=key).json()["revision"] == 1
    assert save(setup, setup.human, expected=0, key=key, window=45).status_code == 409
    # A save against an older revision is refused; values out of range never reach it.
    assert save(setup, setup.human, expected=0).status_code == 409
    assert save(setup, setup.human, expected=1, window=0).status_code == 422
    assert save(setup, setup.human, expected=1, days=6).status_code == 422
    # Members read the tenant's values, and the inbox reports the merge window it uses.
    assert setup.client.get(PATH, headers=headers(setup, setup.peer)).json()["revision"] == 1
    assert h.notes(setup, setup.peer)["merge_window_minutes"] == 30
    # Another tenant reads only its own defaults.
    other = setup.client.get(PATH, headers=headers(setup, setup.other_human)).json()
    assert other["revision"] == 0


def test_the_mention_cooldown_counts_the_tenant_calendar(setup):
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
    project = create_g0_project(setup, visibility="private")
    assert work_timezone(setup) == "Asia/Shanghai"
    assert save(setup, setup.human, expected=0, days=2).status_code == 200

    # The factory is stopped from ten days ago to ten days ahead, in its own zone.
    today = datetime.now(BERLIN).date()
    created = setup.client.post(
        "/v1/work-calendars",
        headers=setup.headers,
        json={
            "kind": "factory",
            "timezone": "Europe/Berlin",
            "working_weekdays": [1, 2, 3, 4, 5],
            "entries": [
                {
                    "kind": "shutdown",
                    "start": (today - timedelta(days=10)).isoformat(),
                    "end": (today + timedelta(days=10)).isoformat(),
                    "label": "合成停线",
                }
            ],
            "reason": "登记合成停线",
            "request_key": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text
    assert work_timezone(setup) == "Europe/Berlin"

    assert mention(setup, project) is not None
    # Four calendar days later it is still inside the stop, so no working day has passed.
    h.age_notifications(setup, setup.peer, minutes=60 * 24 * 4)
    assert mention(setup, project) is None
    # A month back the stop is over and two working days after it have passed.
    h.age_notifications(setup, setup.peer, minutes=60 * 24 * 30)
    assert mention(setup, project) is not None


def test_spot_check_weeks_begin_in_the_calendar_time_zone(setup):
    """The sample's week of a run at Sunday 23:30 UTC is that Monday's in Shanghai."""
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
    sunday_late = datetime(2026, 11, 8, 23, 30, tzinfo=ZoneInfo("UTC"))
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.peer) as s:
        week = s.scalar(
            text("SELECT date_trunc('week', CAST(:at AS timestamptz) AT TIME ZONE "
                 "tenant_work_timezone(:t))::date"),
            {"at": sunday_late, "t": setup.tenant},
        )
    assert week == date(2026, 11, 9)
    # Another tenant's session never reads this tenant's zone.
    with tenant_session(setup.engine, setup.other_tenant, actor_id=setup.other_human) as s:
        assert s.scalar(text("SELECT tenant_work_timezone(:t)"), {"t": setup.tenant}) == (
            "Asia/Shanghai"
        )
