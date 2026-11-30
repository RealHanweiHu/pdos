"""D806 B3 / P232: waits on the mold maker show in the tooling progress view."""

# ruff: noqa: F811 - pytest fixtures are imported by name

from datetime import timedelta
from uuid import UUID

from pdos_next.core.models import now
from projects.external_wait_pg.test_workflow import (
    TIMEZONE,
    create_record,
    execute,
    reference,
    waiting,
    workspace,
)
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def progress(work):
    before = flow.snapshots(work)
    response = work.setup.client.get(
        flow.root(work) + f"/projects/{work.project_id}/tooling-progress",
        headers=flow.headers(work),
    )
    assert response.status_code == 200, response.text
    assert flow.snapshots(work) == before  # read-only
    return response.json()


def test_mold_waits_are_grouped_by_what_they_say_and_feed_the_headline(work):
    def save(record, row=None):
        _, receipt = execute(work, record, wait=reference(row) if row else None)
        return waiting(work, receipt["result"]["wait_id"])

    empty = progress(work)
    assert empty["waits"] == [] and empty["other_open_waits"] == 0

    other = save(create_record())
    mold = save({
        **create_record(),
        "title": "T1 样品到样",
        "target": "合成模具厂 王工",
        "request_content": "按 T0 问题清单修模后寄出 T1 样品",
    })
    sent_at, promised_at = now() - timedelta(days=2), now() + timedelta(days=5)
    mold = save(
        {
            "action": "initiate",
            "at": sent_at.isoformat(),
            "text": "已把修模清单发给模具厂",
            "original_timezone": TIMEZONE,
        },
        mold,
    )
    mold = save(
        {
            "action": "commitment",
            "promised_at": promised_at.isoformat(),
            "text": "模具厂答复的到样日期",
            "original_timezone": TIMEZONE,
        },
        mold,
    )

    view = progress(work)
    (row,) = view["waits"]
    assert row["id"] == mold["id"] and row["matched_by"] == "text"
    assert (row["title"], row["target"], row["state"]) == ("T1 样品到样", "合成模具厂 王工", "open")
    assert row["responsible"]["id"] == str(work.setup.human) and row["blocking"] is True
    assert row["promise_due"] is False and row["closed_at"] is None
    # The unrelated wait is counted, not listed.
    assert view["other_open_waits"] == 1 and other["id"] != row["id"]
    summary = view["summary"]
    assert summary["award"]["basis"] == "wait"
    assert summary["award"]["at"] == row["initiated_at"] is not None
    assert summary["expected_arrival"] == row["promised_at"] is not None
    assert summary["arrival_overdue"] is False
    # No tooling record yet: reworks are "not recorded", never zero.
    assert view["molds"] == [] and summary["rework_count"] is None

    # A task made by hand for the mold maker is a milestone too, with who carries it.
    created = flow.execute(
        work,
        flow.CREATE,
        flow.payload(
            work,
            title="跟模具厂要 T0 首样",
            goal="拿到 T0 首样并核对外观",
            outcomes=[{"key": "samples", "text": "T0 首样到样", "required": True}],
            plan_task=None,
        ),
    )[1]
    work.task_id = UUID(created["result"]["task_id"])
    flow.execute(
        work,
        flow.ASSIGN,
        flow.payload(
            work,
            task=flow.task(work, "proposed"),
            assignee_id=str(work.setup.peer),
            recipient_id=str(work.setup.human),
        ),
    )
    by_hand = [row for row in progress(work)["milestones"] if row["key"] is None]
    assert [(row["title"], row["step"]) for row in by_hand] == [("跟模具厂要 T0 首样", "t0")]
    assert by_hand[0]["task"] == {
        "id": str(work.task_id),
        "state": "assigned",
        "assignee": by_hand[0]["task"]["assignee"],
        "promised_at": None,
        "submitted_at": None,
        "accepted_at": None,
    }
    assert by_hand[0]["task"]["assignee"]["id"] == str(work.setup.peer)

    # P232: the next wait can pick a target this category already named.
    assert workspace(work)["target_suggestions"][:2] == [
        "合成模具厂 王工",
        "Synthetic supplier drawing contact",
    ]
