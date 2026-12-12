"""Waiting turns stay scoped to their owner and category snapshot across the board reads."""

from copy import copy
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from pdos_next.agent.session.process_view import record_state
from pdos_next.agent.session.run_store import answer_wait, cancel_run, record_answers
from pdos_next.core.models import Grant, now
from pdos_next.domain.my_work import run_decisions
from tests.agent.kernel.test_candidate_package_pg import decisions, headers
from tests.agent.kernel.test_public_run_revert import preview
from tests.agent.kernel.test_transactions import human_session, run


def caller(setup, person, category):
    owner = copy(setup)
    owner.human, owner.category = person, category
    owner.ctx = replace(setup.ctx, actor_id=person, requester_id=person, category_id=category)
    owner.headers = headers(setup, person)
    return owner


def question(owner):
    store, scope = run(owner)
    store.emit(
        scope, {"type": "needs_input", "questions": [{"id": "market", "question": "Where?"}]}
    )
    with store.transaction(scope, lock=True) as (session, row):
        row.state = "waiting_input"
        record_state(session, row)
        session.flush()
        return scope, answer_wait(session, row).sequence


def pending(owner, expected):
    ids = {str(scope.run_id) for scope in expected}
    result = decisions(owner)
    assert {r["run_id"] for r in result["runs"]} == ids
    assert result["question_count"] == len(ids)
    for path in ("run-activity?waiting=true", "boards", "boards?only=reminder"):
        response = owner.client.get("/v1/personal/" + path, headers=owner.headers)
        assert response.status_code == 200, response.text
        page = response.json()
        if "items" in page:
            assert {r["run_id"] for r in page["items"]} == ids
        else:
            assert page["counts"]["reminder"] == len(ids)
            if "waiting_runs" in page:
                assert {r["run_id"] for r in page["waiting_runs"]["items"]} == ids
                assert page["kinds"]["pai"] == len(ids)


def test_run_decisions_statement_count_is_flat_with_more_waits_in_the_same_scopes(
    setup, record_property
):
    personal = caller(setup, setup.human, None)
    scopes = [question(owner)[0] for owner in (personal, setup)]
    sql = []

    def count(_conn, _cursor, statement, *_args):
        sql.append(statement)

    def measure():
        sql.clear()
        page = decisions(setup)
        assert {r["run_id"] for r in page["runs"] if r["questions"]} == {
            str(scope.run_id) for scope in scopes
        }
        return len(sql)

    event.listen(setup.engine, "before_cursor_execute", count)
    try:
        first = measure()
        scopes.extend(question(owner)[0] for owner in (setup, personal, setup, personal))
        expanded = measure()
        record_property("sql_two_waits", first)
        record_property("sql_six_waits", expanded)
        assert expanded == first
    finally:
        event.remove(setup.engine, "before_cursor_execute", count)


def test_pending_turns_observe_each_category_snapshot_and_hide_revoked_or_foreign_runs(
    setup, monkeypatch
):
    peer = caller(setup, setup.peer, setup.category)
    personal = caller(setup, setup.peer, None)
    category_run, _ = question(peer)
    private_run, _ = question(personal)
    someone_else, _ = question(caller(setup, setup.human, None))
    assert str(someone_else.run_id) in {row["run_id"] for row in decisions(setup)["runs"]}
    scopes = {}
    original = run_decisions.wait_events

    def observe(session, tenant, ids):
        category, isolation, readonly = session.execute(
            text(
                "SELECT current_setting('pdos.category_id'),"
                " current_setting('transaction_isolation'),"
                " current_setting('transaction_read_only')"
            )
        ).one()
        assert (isolation, readonly) == ("repeatable read", "on")
        scopes[category] = set(ids)
        return original(session, tenant, ids)

    monkeypatch.setattr(run_decisions, "wait_events", observe)
    pending(peer, [category_run, private_run])
    assert scopes == {"": {private_run.run_id}, str(setup.category): {category_run.run_id}}
    with Session(setup.admin) as session, session.begin():
        grant = session.scalar(
            select(Grant).where(
                Grant.tenant_id == setup.tenant,
                Grant.category_id == setup.category,
                Grant.principal_id == setup.peer,
            )
        )
        grant.expires_at = now() - timedelta(seconds=1)
    scopes.clear()
    pending(peer, [private_run])
    assert scopes == {"": {private_run.run_id}}


def test_answer_cancellation_and_whole_run_revert_remove_the_pending_turn(setup):
    still_open, _ = question(setup)
    answered, sequence = question(setup)
    cancelled, _ = question(setup)
    reverted, _ = question(setup)
    pending(setup, [still_open, answered, cancelled, reverted])
    with human_session(setup) as session:
        record_answers(
            session,
            setup.ctx,
            answered.run_id,
            answers={"market": "US"},
            question_sequence=sequence,
            idempotency_key="one-answer",
        )
        cancel_run(session, setup.ctx, cancelled.run_id)
    review = preview(setup, reverted)
    assert review.status_code == 200, review.text
    receipt = setup.client.post(
        f"/v1/categories/{setup.category}/commands",
        headers=setup.headers,
        json=review.json()["command"],
    )
    assert receipt.status_code == 200, receipt.text
    pending(setup, [still_open])


def test_answer_hides_only_its_turn_and_retains_an_independent_candidate(setup):
    from tests.agent.kernel.test_candidate_package_pg import ask, group
    from tests.agent.kernel.test_domain_candidates_pg import fixture, prepare

    prepared = fixture(setup)
    candidate = prepare(prepared)
    sequence = ask(setup, prepared)
    with human_session(setup) as session:
        record_answers(
            session,
            setup.ctx,
            prepared.scope.run_id,
            answers={"q1": "all"},
            question_sequence=sequence,
            idempotency_key="first-turn",
        )
    card = group(decisions(setup), prepared.scope.run_id)
    assert card["questions"] == [] and not card["needs_review"]
    assert [entry["event_id"] for entry in card["candidates"]] == [candidate["event_id"]]
    next_sequence = ask(setup, prepared)
    assert next_sequence > sequence
    updated = group(decisions(setup), prepared.scope.run_id)
    assert updated["question_sequence"] == next_sequence
    assert updated["questions"][0]["id"] == "q1"
