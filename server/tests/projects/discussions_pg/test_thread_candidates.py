"""Confirmation cards in a shared thread by the reader's own access (D394, P64).

Over a real project, task and generic durable candidate (D712) on the isolated
pdos_test, with no model call: 小Pai, asked by the project owner in a shared thread,
prepares the assignee's 承接 card. The card shows in the thread to every reader who
can read the run's sources, only the named assignee can confirm it, and confirming
it under the assignee's own access records both people. A run in a personal 小Pai
session stays its requester's own.
"""

# ruff: noqa: F811 -- pytest imports fixtures by name
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.discussions.models import DiscussionAgentRequest
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN
from projects.discussions_pg import helpers as h
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from tests.agent.kernel.test_generic_candidates_batch2_pg import _created, _feed, _prepare, _run


def _project(work):
    return SimpleNamespace(product_id=work.setup.product, project_id=work.project_id)


def _bind_thread(work, f, *, private_only=False):
    """Test-only stand-in for `agent.invoke`: the run was asked in a shared thread."""
    setup = work.setup
    topic = h.start_topic(setup, _project(work), setup.human, "泵测报告分派", "谁来接泵测报告？")
    thread_id = UUID(topic["thread"]["id"]) if "thread" in topic else UUID(topic["id"])
    message_id = UUID(topic["messages"][0]["id"])
    with Session(setup.admin) as s, s.begin():
        run = s.get(AgentRun, f.scope.run_id)
        s.execute(text("SET LOCAL session_replication_role = replica"))
        row = DiscussionAgentRequest(
            tenant_id=setup.tenant,
            category_id=setup.category,
            product_id=setup.product,
            project_id=work.project_id,
            thread_id=thread_id,
            message_id=message_id,
            requester_id=setup.human,
            writer_id=run.writer_id,
            session_id=run.session_id,
            run_id=run.id,
            private_only=private_only,
            delivery="public",
            change_seq=0,
            updated_at=now(),
            settled_at=now(),
            manifest={"dependencies": [], "citations": []},
        )
        s.add(row)
        s.flush()
        return thread_id, row.id


def _cards(work, thread_id, request_id, person, *, expect=200):
    setup = work.setup
    response = setup.client.get(
        h.project_root(setup, _project(work))
        + f"/discussions/{thread_id}/agent-requests/{request_id}/candidates",
        headers=h.headers(setup, person),
    )
    assert response.status_code == expect, response.text
    return response.json()


def _assigned(work):
    setup = work.setup
    proposed = _created(work)
    flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work, task=proposed, assignee_id=str(setup.peer), recipient_id=str(setup.human)
        ),
    )
    return flow.task(work, "assigned")


def test_assignee_confirms_the_owners_thread_card_and_the_receipt_names_both(work):
    setup = work.setup
    verify_test_target(setup.admin)
    assigned = _assigned(work)
    f = _run(work, ACCEPT)
    thread_id, request_id = _bind_thread(work, f)
    # 小Pai prepares the assignee's 承接 card in the owner's thread run (P64 第 1 项).
    prepared = _prepare(work, f, ACCEPT, flow.payload(work, task=assigned, reason="按讨论承接"))
    assert prepared["state"] == "candidate" and prepared["requires_human"] is True
    command = prepared["command"]

    # The assignee sees the card in the thread and is the one who may confirm it.
    peer_view = _cards(work, thread_id, request_id, setup.peer)
    assert peer_view["own"] is False and peer_view["covered"] is True
    assert peer_view["run_id"] is None  # another person's run row is never exposed
    [card] = peer_view["items"]
    assert card["state"] == "pending" and card["operation"] == ACCEPT
    assert card["handler"] == "assignee" and card["handler_id"] == str(setup.peer)
    assert card["can_confirm"] is True and card["command"] == command
    assert card["requested_by"] == "Synthetic owner"

    # The owner who asked sees the same card, but only the assignee can confirm.
    owner_view = _cards(work, thread_id, request_id, setup.human)
    [owner_card] = owner_view["items"]
    assert owner_view["own"] is True and owner_card["can_confirm"] is False
    assert owner_card["blocked_reason"] == "由受派人本人确认。"
    assert owner_card["handler_name"] == "Synthetic peer"

    # Confirming runs the ordinary command path as the assignee (P64: rechecked as theirs).
    confirmed = flow.preview(work, command, actor=setup.peer)
    response = flow.send(work, confirmed, actor=setup.peer)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["operation"] == ACCEPT
    assert flow.task(work, "accepted")["revision"] > assigned["revision"]

    # Requester and confirmer are both visible afterwards (P64 第 2 项).
    [after] = _cards(work, thread_id, request_id, setup.human)["items"]
    assert after["state"] == "adopted" and after["receipt"]["id"] == receipt["id"]
    assert after["confirmed_by"] == str(setup.peer) and after["confirmed_by_other"] is True
    assert after["confirmed_by_name"] == "Synthetic peer"
    assert after["requested_by"] == "Synthetic owner"
    # The requester's own 小Pai feed also reads it as adopted, not as a fresh pending card.
    [feed] = _feed(work, f)
    assert feed["state"] == "adopted" and feed["confirmed_by"] == str(setup.peer)

    # Another tenant's person cannot read the thread or its cards.
    _cards(work, thread_id, request_id, setup.other_human, expect=403)


def test_personal_run_candidate_stays_the_requesters_own(work):
    setup = work.setup
    verify_test_target(setup.admin)
    assigned = _assigned(work)
    f = _run(work, "work.task.review")
    # No shared thread: preparing a card the owner cannot do is refused at preparation…
    refused = _prepare_or_error(work, f, ACCEPT, flow.payload(work, task=assigned))
    assert refused is not None
    # …and an owner-only change prepared in a personal run is refused for anyone else:
    # the confirmer's own command path rechecks it as theirs (here: not the owner).
    g = _run(work, ASSIGN)
    proposed_command = _prepare(
        work,
        g,
        "work.task.revise",
        flow.payload(
            work,
            task=assigned,
            action="edit",
            title="泵测报告（含噪音）",
            goal="交付可核对的泵测报告和噪音数据",
            outcomes=[{"key": "report", "text": "泵测报告", "required": True}],
            reason="补充噪音数据要求",
        ),
    )["command"]
    response = flow.send(work, proposed_command, actor=setup.peer, preview=True)
    assert response.status_code == 403, response.text


def test_private_only_thread_cards_are_hidden_from_other_readers(work):
    setup = work.setup
    verify_test_target(setup.admin)
    assigned = _assigned(work)
    f = _run(work, ACCEPT)
    thread_id, request_id = _bind_thread(work, f, private_only=True)
    refused = _prepare_or_error(work, f, ACCEPT, flow.payload(work, task=assigned))
    assert refused is not None  # 只给自己看 is personal: no card for somebody else
    _cards(work, thread_id, request_id, setup.peer, expect=403)
    own = _cards(work, thread_id, request_id, setup.human)
    assert own["own"] is True and own["items"] == []


def _prepare_or_error(work, f, operation, arguments):
    from pdos_next.errors import DomainError

    try:
        result = _prepare(work, f, operation, arguments)
    except DomainError as error:
        return error
    return None if result.get("state") == "candidate" else result


def test_unknown_request_is_refused(work):
    setup = work.setup
    _cards(work, uuid4(), uuid4(), setup.human, expect=403)
