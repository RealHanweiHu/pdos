"""Actual owner proposals and assignee consent cannot bypass task versions or authority."""

from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from pdos_next.core.models import now
from pdos_next.domain.projects.work.change_schemas import DECIDE, PROPOSE
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, REVISE
from tests.projects.work_pg.test_workflow import (
    execute,
    headers,
    inputs,
    original_security_work,  # noqa: F401
    payload,
    preview,
    send,
    task,
    work,  # noqa: F401
    workspace,
)


def auxiliary(case, operation, declaration, *, actor=None):
    from projects.test_project_first_plan import cmd

    command = cmd(case.setup, operation, declaration)
    response = case.setup.client.post(
        f"/v1/categories/{case.setup.category}/products/{case.setup.product}/project-work/inputs",
        headers=headers(case, actor), json=command,
    )
    assert response.status_code == 200, response.text
    material = response.json()
    assert material["required_source_read_set"] == [
        {"artifact_id": identity, "expected_revision": revision}
        for identity, revision in sorted({(ref["id"], ref["revision"])
                                          for ref in declaration["sources"]})
    ]
    command.update(payload=material["payload"],
                   source_read_set=material["required_source_read_set"])
    prepared = preview(case, command, actor=actor)
    result = send(case, prepared, actor=actor)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["subject_type"] == "work_task_change"
    assert send(case, prepared, actor=actor).json() == receipt
    return receipt


def accepted_task(case, key, assignee, *, outcome_key=None):
    _, created = execute(
        case,
        CREATE,
        payload(
            case,
            title=key,
            goal="Traceable original case",
            outcomes=[{"key": outcome_key or key, "text": key + " report", "required": True}],
        ),
    )
    case.task_id = UUID(created["result"]["task_id"])
    execute(
        case,
        ASSIGN,
        payload(
            case,
            task=task(case, "proposed"),
            assignee_id=str(assignee),
            recipient_id=str(case.setup.human),
        ),
    )
    execute(
        case,
        ACCEPT,
        payload(
            case,
            task=task(case, "assigned"),
            promise={
                "promised_at": (now() + timedelta(days=2)).isoformat(),
                "original_timezone": "UTC",
            },
        ),
        actor=assignee,
    )
    return task(case, "accepted")


def propose(case, operation, change):
    receipt = auxiliary(
        case,
        PROPOSE,
        payload(
            case,
            request_key=str(uuid4()),
            operation=operation,
            change=change,
        ),
    )
    return {"id": receipt["subject_id"], "revision": 1}


def decide(case, request, revision, decision, actor):
    return auxiliary(
        case,
        DECIDE,
        payload(
            case,
            request=request,
            expected_change_revision=revision,
            decision=decision,
        ),
        actor=actor,
    )


def test_reassignment_requires_current_assignee_and_keeps_promise_history(work):  # noqa: F811
    setup = work.setup
    ref = accepted_task(work, "Reassignment scope", setup.peer)
    before = deepcopy(workspace(work)["commitments"][0])
    change = payload(work, task=ref, assignee_id=str(setup.human), recipient_id=str(setup.human))
    request = propose(work, ASSIGN, change)
    from tests.projects.cockpit_pg.test_cockpit import read_overview

    pending = read_overview(setup, setup.product, work.project_id, setup.human)
    change_actions = [item for item in pending["actions"]["items"] if item["type"] == "task_change"]
    assert len(change_actions) == 1
    assert change_actions[0]["responsible"]["id"] == str(setup.peer)
    assert change_actions[0]["target"]["view"] == "tasks"
    apply = {**change, "change_request": request}
    from projects.test_project_first_plan import cmd

    response = send(work, cmd(setup, ASSIGN, apply, source=work.source["id"]), preview=True)
    assert (
        response.status_code == 409
        and response.json()["detail"]["reason"] == "CONFIRMATION_REQUIRED"
    )
    # P241: the last affected assignee's acceptance applies the change as the owner.
    decide(work, request, 1, "accepted", setup.peer)
    current = task(work, "assigned")
    result = workspace(work)
    assert result["change_requests"][0]["state"] == "applied"
    receipt_id = result["change_requests"][0]["applied_receipt_id"]
    original = next(row for row in result["commitments"] if row["id"] == before["id"])
    assert original["status"] == "released_by_reassignment"
    assert original["promised_at"] == before["promised_at"]
    assert original["release"]["receipt_id"] == receipt_id
    assert not [item for item in read_overview(setup, setup.product, work.project_id, setup.human)
                ["actions"]["items"] if item["type"] == "task_change"]
    again = send(work, cmd(setup, ASSIGN, apply, source=work.source["id"]), preview=True)
    assert again.status_code == 409
    execute(work, ACCEPT, payload(work, task=current))
    assert len(workspace(work)["commitments"]) == 1


@pytest.mark.parametrize("shared_key", [False, True])
def test_merge_requires_both_accepted_scopes_and_atomic_source_cancellation(work, shared_key):  # noqa: F811
    setup = work.setup
    target = accepted_task(work, "Target", setup.human)
    source = accepted_task(work, "Source", setup.peer, outcome_key="Target" if shared_key else None)
    change = payload(
        work,
        task=target,
        action="merge",
        merge_from=[source],
        outcomes=[
            {"key": key, "text": key + " report", "required": True} for key in ("Target", "Source")
        ],
    )
    if shared_key:
        change["outcome_links"] = [{"task": source, "source_key": "Target", "target_key": "Source"}]
    request = propose(work, REVISE, change)
    decide(work, request, 1, "accepted", setup.human)
    assert workspace(work)["change_requests"][0]["state"] == "pending"
    decide(work, request, 2, "accepted", setup.peer)  # P241: applied by the owner here
    result = workspace(work)
    retained = next(row for row in result["tasks"] if row["id"] == target["id"])
    cancelled = next(row for row in result["tasks"] if row["id"] == source["id"])
    assert retained["state"] == "accepted" and len(retained["outcomes"]) == 2
    assert {item["text"] for item in retained["outcomes"]} == {"Target report", "Source report"}
    assert retained["merged_outcome_links"] == change.get("outcome_links", [])
    assert cancelled["state"] == "cancelled"
    assert cancelled["cancellation"]["superseded_by"]["id"] == target["id"]
    assert any(row["status"] == "released_by_cancellation" for row in result["commitments"])
    assert result["change_requests"][0]["state"] == "applied"
    assert result["change_requests"][0]["applied_receipt_id"]


@pytest.mark.parametrize("decision", ["returned", "withdrawn", "changed_task"])
def test_return_withdrawal_or_task_change_invalidates_consent(work, decision):  # noqa: F811
    setup = work.setup
    ref = accepted_task(work, "Fixed revision", setup.peer)
    change = payload(work, task=ref, assignee_id=str(setup.human), recipient_id=str(setup.human))
    request = propose(work, ASSIGN, change)
    if decision == "changed_task":
        execute(
            work,
            REVISE,
            payload(work, task=ref, action="edit", goal="Named new scope"),
            actor=setup.peer,
        )
        assert workspace(work)["change_requests"][0]["state"] == "invalid"
    else:
        decide(work, request, 1, decision, setup.peer if decision == "returned" else setup.human)
        assert workspace(work)["change_requests"][0]["state"] == decision
    from projects.test_project_first_plan import cmd

    denied = send(
        work,
        cmd(setup, ASSIGN, {**change, "change_request": request}, source=work.source["id"]),
        preview=True,
    )
    assert denied.status_code == 409


def test_owner_reassignment_no_longer_waits_for_a_pending_request(work, monkeypatch):  # noqa: F811
    """P253 step 4: the project owner reassigns a started task directly.

    Even with the consent check forced, a pending request is not what lets it through: the
    owner's own act is (database guard `s0_0976`); a non-owner stays refused, see
    `test_direct_reassignment_pg`.
    """
    from pdos_next.domain.projects.work import changes

    setup = work.setup
    ref = accepted_task(work, "Pending consent SQL guard", setup.peer)
    change = payload(work, task=ref, assignee_id=str(setup.human), recipient_id=str(setup.human))
    request = propose(work, ASSIGN, change)
    with monkeypatch.context() as patch:
        patch.setattr(changes, "authorize", lambda *_args: True)
        command, _ = inputs(work, ASSIGN, {**change, "change_request": request})
        prepared = preview(work, command)
        applied = send(work, prepared)
        assert applied.status_code == 200, applied.text
    assert task(work, "assigned")


def test_revoked_assignee_permission_invalidates_an_accepted_request(work, monkeypatch):  # noqa: F811
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from pdos_next.core.models import Grant
    from pdos_next.domain.projects.work import changes
    from projects.test_project_first_plan import cmd

    setup = work.setup
    ref = accepted_task(work, "Current consent authority", setup.peer)
    change = payload(work, task=ref, assignee_id=str(setup.human), recipient_id=str(setup.human))
    request = propose(work, ASSIGN, change)
    # P241 auto-apply can fail and leave the request ready; the owner's later apply must
    # still re-check the assignee's current authority.
    monkeypatch.setattr(changes, "auto_apply_ready", lambda *_args: None)
    decide(work, request, 1, "accepted", setup.peer)
    assert workspace(work)["change_requests"][0]["state"] == "ready"
    with Session(setup.admin) as session, session.begin():
        grant = session.scalar(
            select(Grant).where(
                Grant.tenant_id == setup.tenant,
                Grant.category_id == setup.category,
                Grant.principal_id == setup.peer,
            )
        )
        grant.can_write = False
    denied = send(
        work,
        cmd(setup, ASSIGN, {**change, "change_request": request}, source=work.source["id"]),
        preview=True,
    )
    assert denied.status_code == 403, denied.text
    assert task(work, "accepted") == ref


def test_owner_can_withdraw_request_after_its_original_source_is_withdrawn(work):  # noqa: F811
    from originals.test_original_security import withdraw_command
    from sqlalchemy import select

    from pdos_next.core.models import OriginalSecurity
    from tests.projects.work_pg.test_workflow import scoped

    setup = work.setup
    ref = accepted_task(work, "Withdrawn proposal source", setup.peer)
    change = payload(work, task=ref, assignee_id=str(setup.human), recipient_id=str(setup.human))
    request = propose(work, ASSIGN, change)
    with scoped(work) as session:
        epoch = session.scalar(select(OriginalSecurity.epoch).where(
            OriginalSecurity.original_id == work.original_id,
        ))
    command = withdraw_command(work.security, work.original_id, expected_epoch=epoch)
    prepared = send(work, command, preview=True)
    assert prepared.status_code == 200, prepared.text
    withdrawn = send(work, prepared.json()["command"])
    assert withdrawn.status_code == 200, withdrawn.text
    auxiliary(work, DECIDE, payload(work, sources=[], request=request,
                                   expected_change_revision=1, decision="withdrawn"))
    assert workspace(work)["change_requests"][0]["state"] == "withdrawn"
