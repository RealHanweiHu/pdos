"""P292 on real PostgreSQL: “记个问题” is done at once on the requester's instruction and
taken back by its reporter in the issue's own state (no side table, P276 item 2).

- In the requester's own conversation ``work.issue.record`` is adopted without a card; the
  issue is then in the project list, the open counts and the project-close inventory.
- The chat's one undo (``work.issue.withdraw``, candidate-undo.tsx) removes it from all three:
  the page and 小Pai read the same fold, and the database close check agrees.
- A withdraw is refused once anyone has followed the issue up, for anyone but the reporter,
  and nothing more can be appended to a withdrawn issue — in Python and in the database.
- A page-triggered Run keeps the card; confirming it once records the same issue.
"""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context
from pdos_next.domain.projects import tracking
from pdos_next.domain.projects.models import ProjectTrackingEntry
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_generic_candidates_batch2_pg import _feed, _prepare

RECORD, WITHDRAW = "work.issue.record", "work.issue.withdraw"


def _run(work, trigger="conversation"):
    f = fixture(
        work.setup,
        project_id=work.project_id,
        skill_key="work_management",
        tool_groups=("issues",),
        trigger=trigger,
    )
    f.store = KernelStore(work.setup.engine)
    return f


def _arguments(work, description="样件外壳有划伤，待查来料"):
    return {
        "project_id": str(work.project_id),
        "type": "issue",
        "source": "incoming",
        "description": description,
        "severity": "medium",
    }


def _tracking_path(work):
    return flow.root(work) + f"/projects/{work.project_id}/tracking"


def _listed(work, actor=None):
    response = work.setup.client.get(_tracking_path(work), headers=flow.headers(work, actor))
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"] if item["origin"] == "logged"}


def _open_counts(work):
    ctx = Context(
        work.setup.tenant, work.setup.human, work.setup.human, category_id=work.setup.category
    )
    with flow.scoped(work) as session:
        return tracking.open_counts(session, ctx, [work.project_id]).get(
            work.project_id, {"issue": 0, "risk": 0}
        )


def _close_inventory(work):
    with Session(work.setup.admin) as session:
        return {
            row.id
            for row in session.execute(
                text("SELECT id FROM project_open_close_items(:p) WHERE kind='issue'"),
                {"p": work.project_id},
            )
        }


def _withdraw(work, issue_id, revision=1, *, actor=None):
    return flow.send(
        work,
        {
            "command_id": str(uuid4()),
            "idempotency_key": str(uuid4()),
            "category_id": str(work.setup.category),
            "product_id": str(work.setup.product),
            "operation": WITHDRAW,
            "expected_revision": 1,
            "source_read_set": [],
            "payload": {
                "project_id": str(work.project_id),
                "issue": {"id": str(issue_id), "revision": revision},
                "reason": "保存后本人就地撤回",
            },
        },
        actor=actor,
    )


def _page_issue(work, actor=None, description="装配间隙偏大"):
    response = work.setup.client.post(
        _tracking_path(work),
        headers=flow.headers(work, actor),
        json={
            "kind": "issue",
            "request_key": str(uuid4()),
            "source": "review",
            "description": description,
        },
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def test_issue_asked_for_in_conversation_is_recorded_at_once_and_withdrawn(work):
    verify_test_target(work.setup.admin)
    before = _open_counts(work)
    f = _run(work)
    done = _prepare(work, f, RECORD, _arguments(work))
    assert done["state"] == "adopted" and done["requires_human"] is False
    assert done["adopted_by_instruction"] is True and done["operation"] == RECORD
    assert "撤回这一项" in done["undo"]
    [item] = _feed(work, f)
    assert item["state"] == "adopted" and item["receipt"]["id"] == done["receipt"]["id"]
    receipt = item["receipt"]
    assert receipt["subject_type"] == "project_issue" and receipt["subject_revision"] == 1
    issue_id = UUID(receipt["subject_id"])
    # The page, 小Pai's counts and the database close check all see it.
    listed = _listed(work)
    assert listed[str(issue_id)]["description"] == "样件外壳有划伤，待查来料"
    assert listed[str(issue_id)]["reporter"]["id"] == str(work.setup.human)
    assert _open_counts(work)["issue"] == before["issue"] + 1
    assert issue_id in _close_inventory(work)
    # The chat's “撤回这一项”: one click as the reporter.
    response = _withdraw(work, issue_id)
    assert response.status_code == 200, response.text
    assert response.json()["operation"] == WITHDRAW
    assert response.json()["result"]["status"] == "withdrawn"
    assert str(issue_id) not in _listed(work)
    assert _open_counts(work) == before
    assert issue_id not in _close_inventory(work)
    # The record and the reason stay in the log.
    with Session(work.setup.admin) as session:
        kinds = session.scalars(
            select(ProjectTrackingEntry.kind).where(
                (ProjectTrackingEntry.id == issue_id) | (ProjectTrackingEntry.issue_id == issue_id)
            )
        ).all()
    assert sorted(kinds) == ["issue", "withdraw"]
    # Terminal: the same withdraw replays its receipt; a follow-up finds nothing to act on.
    again = _withdraw(work, issue_id)
    assert again.status_code == 200 and again.json()["id"] == response.json()["id"]
    follow = work.setup.client.post(
        _tracking_path(work),
        headers=flow.headers(work),
        json={
            "kind": "close",
            "request_key": str(uuid4()),
            "issue_id": str(issue_id),
            "resolution": "已处理",
        },
    )
    assert follow.status_code == 404, follow.text


def test_withdraw_is_refused_once_the_issue_was_followed_up(work):
    verify_test_target(work.setup.admin)
    issue_id = _page_issue(work)
    updated = work.setup.client.post(
        _tracking_path(work),
        headers=flow.headers(work),
        json={
            "kind": "update",
            "request_key": str(uuid4()),
            "issue_id": str(issue_id),
            "severity": "high",
        },
    )
    assert updated.status_code == 201, updated.text
    response = _withdraw(work, issue_id, revision=2)
    assert response.status_code == 409, response.text
    assert str(issue_id) in _listed(work)
    # Same rule on the page's own route.
    page = work.setup.client.post(
        _tracking_path(work),
        headers=flow.headers(work),
        json={
            "kind": "withdraw",
            "request_key": str(uuid4()),
            "issue_id": str(issue_id),
            "reason": "记错了",
        },
    )
    assert page.status_code == 409, page.text


def test_a_stale_revision_is_refused(work):
    verify_test_target(work.setup.admin)
    issue_id = _page_issue(work)
    assert _withdraw(work, issue_id, revision=2).status_code == 409
    assert _withdraw(work, issue_id, revision=1).status_code == 200


def test_the_database_holds_the_same_rule_when_python_is_bypassed(work):
    verify_test_target(work.setup.admin)
    issue_id = _page_issue(work)
    with Session(work.setup.admin) as session:
        issue = session.get(ProjectTrackingEntry, issue_id)
        base = SimpleNamespace(
            tenant_id=issue.tenant_id,
            category_id=issue.category_id,
            product_id=issue.product_id,
            project_id=issue.project_id,
        )

    def insert(kind, actor_id, body):
        # Through the app role with the actor's own scope: the guard reads under row security.
        with flow.scoped(work, actor_id) as session:
            session.add(
                ProjectTrackingEntry(
                    tenant_id=base.tenant_id,
                    category_id=base.category_id,
                    product_id=base.product_id,
                    project_id=base.project_id,
                    actor_id=actor_id,
                    kind=kind,
                    body=body,
                    request_key=uuid4(),
                    issue_id=issue_id,
                )
            )

    # Someone other than the reporter.
    with pytest.raises(DBAPIError):
        insert("withdraw", work.setup.peer, {"reason": "不是我登记的"})
    # Without a reason.
    with pytest.raises(DBAPIError, match="Only the reporter"):
        insert("withdraw", work.setup.human, {"reason": " "})
    insert("withdraw", work.setup.human, {"reason": "记错了"})
    # Nothing more after a withdraw.
    with pytest.raises(DBAPIError, match="withdrawn issue"):
        insert("reopen", work.setup.human, {"reason": "又出现了"})
    # A followed-up issue cannot be withdrawn either.
    other = _page_issue(work, description="密封圈渗漏")
    issue_id = other
    insert("update", work.setup.human, {"severity": "high"})
    with pytest.raises(DBAPIError, match="Only the reporter"):
        insert("withdraw", work.setup.human, {"reason": "记错了"})


def test_only_the_reporter_may_withdraw(work):
    verify_test_target(work.setup.admin)
    issue_id = _page_issue(work)
    response = _withdraw(work, issue_id, actor=work.setup.peer)
    assert response.status_code in (403, 409), response.text
    assert str(issue_id) in _listed(work)


def test_a_page_run_keeps_the_card_and_one_confirmation_records_it(work):
    verify_test_target(work.setup.admin)
    f = _run(work, trigger="page")
    prepared = _prepare(work, f, RECORD, _arguments(work, "首件尺寸超差"))
    assert prepared["state"] == "candidate" and prepared["requires_human"] is True
    command = flow.preview(work, prepared["command"])
    response = flow.send(work, command)
    assert response.status_code == 200, response.text
    issue_id = response.json()["subject_id"]
    assert _listed(work)[issue_id]["description"] == "首件尺寸超差"
    [after] = _feed(work, f)
    assert after["state"] == "adopted"


# --- agy's P292 review: cases the first round missed -------------------------------------


def _record_command(work, arguments):
    return {
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "category_id": str(work.setup.category),
        "product_id": str(work.setup.product),
        "operation": RECORD,
        "expected_revision": 1,
        "source_read_set": [],
        "payload": arguments,
    }


def test_a_member_who_is_not_the_owner_withdraws_their_own_issue(work):
    """B.1: the guard runs as the table owner; it must see a non-owner reporter's rows."""
    verify_test_target(work.setup.admin)
    peer = work.setup.peer
    issue_id = _page_issue(work, actor=peer, description="外协件交期可能延误")
    response = _withdraw(work, issue_id, actor=peer)
    assert response.status_code == 200, response.text
    assert str(issue_id) not in _listed(work)
    # Nothing more after the withdraw, even through the app role bypassing Python.
    with Session(work.setup.admin) as session:
        issue = session.get(ProjectTrackingEntry, issue_id)
        values = dict(
            tenant_id=issue.tenant_id,
            category_id=issue.category_id,
            product_id=issue.product_id,
            project_id=issue.project_id,
        )
    with pytest.raises(DBAPIError, match="withdrawn issue"):
        with flow.scoped(work, peer) as session:
            session.add(
                ProjectTrackingEntry(
                    **values,
                    actor_id=peer,
                    kind="update",
                    body={"severity": "high"},
                    request_key=uuid4(),
                    issue_id=issue_id,
                )
            )


def test_a_risk_is_recorded_and_withdrawn_in_every_reader(work):
    """D.5 and A: type risk, the weekly page and search agree with the list."""
    from datetime import UTC, datetime, timedelta

    from pdos_next.domain.my_work.search import search
    from pdos_next.domain.projects.cockpit.weekly import _issue_changes

    verify_test_target(work.setup.admin)
    ctx = Context(
        work.setup.tenant, work.setup.human, work.setup.human, category_id=work.setup.category
    )
    since = datetime.now(UTC) - timedelta(minutes=5)

    def weekly():
        with flow.scoped(work) as session:
            return _issue_changes(session, ctx, [work.project_id], since)[0].get(
                work.project_id, 0
            )

    def found(text_):
        with flow.scoped(work) as session:
            return {item["id"] for item in search(session, ctx, text_, kind="issue")["items"]}

    before, risks = weekly(), _open_counts(work)["risk"]
    risk = {**_arguments(work, "关键供应商产能不足风险甲"), "type": "risk", "source": "supplier"}
    response = flow.send(work, _record_command(work, risk))
    assert response.status_code == 200, response.text
    issue_id = response.json()["subject_id"]
    assert _listed(work)[issue_id]["type"] == "risk"
    assert _open_counts(work)["risk"] == risks + 1
    assert weekly() == before + 1 and issue_id in found("产能不足风险甲")
    assert _withdraw(work, UUID(issue_id)).status_code == 200
    assert _open_counts(work)["risk"] == risks
    assert weekly() == before and issue_id not in found("产能不足风险甲")


def test_recording_the_same_text_again_after_a_withdraw_is_a_new_issue(work):
    """D.2: intent replay must not hand back the withdrawn issue's receipt."""
    verify_test_target(work.setup.admin)
    arguments = _arguments(work, "同一句话再登记一次")
    first = flow.send(work, _record_command(work, arguments))
    assert first.status_code == 200, first.text
    assert _withdraw(work, UUID(first.json()["subject_id"])).status_code == 200
    second = flow.send(work, _record_command(work, arguments))
    assert second.status_code == 200, second.text
    assert second.json()["id"] != first.json()["id"]
    assert second.json()["subject_id"] in _listed(work)
    # A resend of the very same command is still idempotent (request key).
    command = _record_command(work, _arguments(work, "重发同一条命令"))
    once, twice = flow.send(work, command), flow.send(work, command)
    assert once.status_code == twice.status_code == 200
    assert once.json()["id"] == twice.json()["id"]


def test_an_inactive_person_cannot_be_the_assignee(work):
    """D.4: the assignee must be an active human, not only a member row."""
    from pdos_next.core.models import Principal

    verify_test_target(work.setup.admin)
    with Session(work.setup.admin) as session, session.begin():
        session.get(Principal, work.setup.peer).active = False
    try:
        arguments = {**_arguments(work, "指给已停用的人"), "assignee_id": str(work.setup.peer)}
        response = flow.send(work, _record_command(work, arguments))
        assert response.status_code == 403, response.text
    finally:
        with Session(work.setup.admin) as session, session.begin():
            session.get(Principal, work.setup.peer).active = True


def test_whitespace_only_text_is_refused_before_anything_is_saved(work):
    """D.6: a blank description or reason is refused at the payload, not by the database."""
    verify_test_target(work.setup.admin)
    response = flow.send(work, _record_command(work, _arguments(work, "   ")))
    assert response.status_code == 422, response.text
    issue_id = _page_issue(work)
    command = {
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "category_id": str(work.setup.category),
        "product_id": str(work.setup.product),
        "operation": WITHDRAW,
        "expected_revision": 1,
        "source_read_set": [],
        "payload": {
            "project_id": str(work.project_id),
            "issue": {"id": str(issue_id), "revision": 1},
            "reason": "  ",
        },
    }
    assert flow.send(work, command).status_code == 422
    assert str(issue_id) in _listed(work)
