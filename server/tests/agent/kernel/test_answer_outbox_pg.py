"""D478. A committed answer survives both sides of the Temporal signal boundary."""

import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdos_next.core import models as _models  # noqa: F401 -- register the ORM before child modules

# isort: split
from pdos_next.agent.session.models import AgentAnswerOutbox, AgentInput
from pdos_next.agent.session.process_view import record_state
from pdos_next.agent.session.resolution_inputs import resolve
from pdos_next.agent.session.run_store import answer_wait, record_answers
from pdos_next.agent.session.temporal_port import dispatch_pending_answers
from pdos_next.core.service import digest
from pdos_next.errors import DomainError
from tests.agent.kernel import xiaopai_graph_plugin_harness as harness
from tests.agent.kernel.test_transactions import human_session, run
from tests.agent.kernel.test_worker_process_recovery import WorkerProcess


def open_question(setup):
    store, scope = run(setup)
    store.emit(scope, {"type": "needs_input", "questions": [{"id": "market"}]})
    with store.transaction(scope, lock=True) as (session, row):
        row.state = "waiting_input"
        record_state(session, row)
        session.flush()
        return scope, answer_wait(session, row).sequence


def test_competing_requests_share_one_wait_and_one_delivery(setup):
    scope, sequence = open_question(setup)
    barrier = Barrier(2)

    def submit(key):
        barrier.wait(timeout=10)
        try:
            with human_session(setup) as session:
                entry = record_answers(
                    session,
                    setup.ctx,
                    scope.run_id,
                    question_sequence=sequence,
                    answers={"market": "US"},
                    idempotency_key=key,
                )
                return entry.id
        except DomainError as error:
            return error.reason

    keys = ["answer-one", "answer-two"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, keys))
    assert results.count("VERSION_CONFLICT") == 1
    winner = next(i for i, value in enumerate(results) if isinstance(value, UUID))
    with human_session(setup) as session:
        assert (
            record_answers(
                session,
                setup.ctx,
                scope.run_id,
                question_sequence=sequence,
                answers={"market": "US"},
                idempotency_key=keys[winner],
            ).id
            == results[winner]
        )
    with Session(setup.admin) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AgentAnswerOutbox)
                .where(AgentAnswerOutbox.tenant_id == setup.tenant)
            )
            == 1
        )
        assert not session.scalar(
            text("""
            SELECT has_table_privilege('pdos_agent','agent_run_inputs','INSERT')
                OR has_table_privilege('pdos_agent','agent_answer_outbox','INSERT')
                OR has_table_privilege('pdos_next_dispatch','agent_run_inputs','SELECT')
                OR has_function_privilege('pdos_next_app',
                    'kernel_claim_answer_deliveries(uuid)','EXECUTE')
        """)
        )
    # Bypass the HTTP and application checks; the physical unique key is decisive.
    with pytest.raises(IntegrityError) as err, human_session(setup) as session:
        session.add(
            AgentInput(
                tenant_id=setup.tenant,
                run_id=scope.run_id,
                requester_id=setup.human,
                waiting_turn_id=sequence,
                idempotency_key="different-key",
                answers={},
                payload_digest=digest({}),
            )
        )
    assert err.value.orig.diag.constraint_name == "uq_agent_input_wait"
    with pytest.raises(IntegrityError) as err, human_session(setup) as session:
        session.add(
            AgentInput(
                tenant_id=setup.tenant,
                run_id=scope.run_id,
                requester_id=setup.human,
                idempotency_key="unbound-input",
                answers={},
                payload_digest=digest({}),
            )
        )
    assert err.value.orig.sqlstate == "23514"


def test_retried_route_keeps_its_turn_after_activity_completion_was_lost(setup):
    store, scope = run(setup)
    question = {"type": "needs_input", "questions": [{"id": "repeated"}]}
    store.emit(scope, {"type": "model_started", "turn": 1})
    store.emit(scope, question)  # An attempt stopped before committing waiting_input.
    opening_id = store.emit(scope, question)
    with store.transaction(scope, lock=True) as (session, row):
        row.state = "waiting_input"
        record_state(session, row)
        session.flush()
        opening = answer_wait(session, row)
        assert opening.id == opening_id
        first = opening.sequence
    with human_session(setup) as session:
        ref = record_answers(
            session,
            setup.ctx,
            scope.run_id,
            question_sequence=first,
            answers={"repeated": "first"},
            idempotency_key="retry-route",
        ).id
    # Normal resume emits the question again and commits running. Lose the Activity
    # result here, before Temporal advances to the model node.
    store.emit(scope, question)
    with store.transaction(scope, lock=True) as (session, row):
        row.state = "running"
        record_state(session, row)
    store.emit(scope, question)
    with store.transaction(scope, lock=True) as (session, row):
        row.state = "waiting_input"
        record_state(session, row)
    assert resolve(setup.engine, scope, ref, {}) == {"repeated": "first"}


def test_dispatch_lease_retries_the_same_ref_and_ack_stops_resend(setup):
    scope, sequence = open_question(setup)
    with human_session(setup) as session:
        ref = record_answers(
            session,
            setup.ctx,
            scope.run_id,
            question_sequence=sequence,
            answers={"market": "US"},
            idempotency_key="leased-answer",
        ).id
    sent = []

    async def signal(*ids):
        sent.append(ids)
        if len(sent) == 1:
            raise TimeoutError("signal accepted, acknowledgement lost")

    def dispatch(tenant):
        return asyncio.run(
            dispatch_pending_answers(setup.dispatch, tenant, SimpleNamespace(signal=signal))
        )

    assert dispatch(setup.other_tenant) == {"delivered": 0, "unavailable": 0}
    assert dispatch(setup.tenant) == {"delivered": 0, "unavailable": 1}
    assert dispatch(setup.tenant) == {"delivered": 0, "unavailable": 0}
    with Session(setup.admin) as session, session.begin():
        # Advance only this synthetic lease. Production uses the database clock.
        session.get(AgentAnswerOutbox, ref).next_attempt_at = func.now()
    assert dispatch(setup.tenant) == {"delivered": 1, "unavailable": 0}
    assert sent == [(setup.tenant, scope.run_id, ref)] * 2
    assert dispatch(setup.tenant) == {"delivered": 0, "unavailable": 0}


def commit_then_exit(scope, sequence):
    """Child uses a fresh DB connection; process exits between commit and signal."""
    from pdos_next.core.database import engine_for, tenant_session
    from pdos_next.core.safety import verify_test_target
    from pdos_next.core.service import Context

    run_id, tenant, human, category = map(UUID, scope)
    engine = engine_for(os.environ["DATABASE_URL"])
    verify_test_target(engine)
    ctx = Context(tenant, human, human, category_id=category)
    with tenant_session(engine, tenant, actor_id=human, category_id=category) as session:
        record_answers(
            session,
            ctx,
            run_id,
            question_sequence=sequence,
            answers={"market": "US"},
            idempotency_key="crashed-answer",
        )
    os._exit(47)


@pytest.mark.skipif(not harness.BINARY.is_file(), reason="Local Temporal binary required")
def test_committed_answers_survive_process_exit_and_api_signal_failure(
    setup, monkeypatch, tmp_path
):
    stack = harness.prepare(
        setup,
        monkeypatch,
        [
            harness.question("market"),
            harness.question("market"),
            harness.final(),
        ],
    )
    original = stack.bootstrap.api_ports

    async def offline(*_ids):
        raise ConnectionError("API cannot reach Temporal")

    monkeypatch.setattr(
        stack.bootstrap, "api_ports", lambda port: replace(original(port), signal_workflow=offline)
    )

    async def check(runtime):
        run_id = await runtime.start()
        path = f"{runtime.path}/{run_id}"
        await runtime.waiting(run_id)

        async def sequence():
            response = await runtime.http.get(path + "/events", headers=setup.headers)
            response.raise_for_status()
            return response.json()["question_sequence"]

        async def submit(body):
            return await runtime.http.post(path + "/answers", headers=setup.headers, json=body)

        first = await sequence()
        ids = (run_id, setup.tenant, setup.human, setup.category)
        process = await asyncio.to_thread(
            subprocess.run,
            [
                sys.executable,
                "-m",
                "tests.agent.kernel.test_answer_outbox_pg",
                *map(str, ids),
                str(first),
            ],
            timeout=45,
            check=False,
        )
        assert process.returncode == 47
        with human_session(setup) as session:
            entry = session.scalars(select(AgentInput).where(AgentInput.run_id == run_id)).one()
            ref = entry.id
        assert stack.client.calls == 1
        assert await dispatch_pending_answers(setup.dispatch, setup.tenant, runtime.port) == {
            "delivered": 1,
            "unavailable": 0,
        }
        while stack.client.calls < 2:
            await asyncio.sleep(0.1)
        await runtime.waiting(run_id)
        second = await sequence()
        assert second is not None and second > first
        assert stack.client.calls == 2
        scope = stack.bootstrap.store.scope(
            tenant_id=setup.tenant,
            requester_id=setup.human,
            writer_id=setup.agent,
            category_id=setup.category,
            run_id=run_id,
        )
        # The Activity-side reader checks the bound turn even when the question ID repeats.
        with pytest.raises(DomainError) as err:
            resolve(setup.engine, scope, ref, {})
        assert err.value.reason == "VERSION_CONFLICT"
        body = {"answers": {"market": "EU"}, "idempotency_key": "second-market"}
        for stale in (body, {**body, "question_sequence": first}):
            response = await submit(stale)
            assert (response.status_code, response.json()["code"]) == (409, "VERSION_CONFLICT")
        changed = await submit(
            {
                "answers": {"market": "US"},
                "idempotency_key": "crashed-answer",
                "question_sequence": second,
            }
        )
        assert (changed.status_code, changed.json()["code"]) == (409, "DUPLICATE_INTENT_CONFLICT")
        body["question_sequence"] = second
        response = await submit(body)
        assert response.status_code == 202
        assert (await submit(body)).json() == response.json()
        assert (await submit({**body, "idempotency_key": "another-answer"})).status_code == 409
        assert stack.client.calls == 2
        # Bring up the production delivery loop after the HTTP client is gone. The
        # graph itself runs on the harness's own queue in the same Temporal namespace.
        directory = tmp_path / "answer-worker"
        directory.mkdir(mode=0o700)
        (directory / "objects").mkdir(mode=0o700)
        worker = WorkerProcess(setup, directory, stack.runtime_ports, stack.f.arguments)
        worker.environment.update(
            PDOS_TEMPORAL_ADDRESS=runtime.environment.client.service_client.config.target_host,
            PDOS_TEMPORAL_NAMESPACE=runtime.environment.client.namespace,
        )
        try:
            worker.start()
            assert (await runtime.result(run_id))["status"] == "completed"
        finally:
            await asyncio.to_thread(worker.close)
        assert stack.client.calls == 3
        assert '"market": "US"' in stack.client.requests[1][-1]["content"]
        assert '"market": "EU"' in stack.client.requests[2][-1]["content"]
        (history,) = await runtime.histories(run_id)
        await runtime.replay(history)
        signals = [
            e.workflow_execution_signaled_event_attributes
            for e in history.events
            if e.HasField("workflow_execution_signaled_event_attributes")
        ]
        assert [json.loads(s.input.payloads[0].data) for s in signals] == [
            str(ref),
            response.json()["answer_ref"],
        ]
        assert harness.SECRET not in harness.payloads(history)

    harness.serve(stack, check, timeout=150)


if __name__ == "__main__":
    commit_then_exit(sys.argv[1:5], int(sys.argv[5]))
