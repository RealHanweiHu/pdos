"""D757: one page check reads its proofs' inputs once and decides exactly like single checks.

Offline synthetic provider through the actual registered graph; root runs PG. Only the
isolated source withdrawal and run changes use the test administrator.
"""

import json
from dataclasses import replace

from sqlalchemy import event
from sqlalchemy.orm import Session

from pdos_next.agent.enterprise_search import assistant_answer
from pdos_next.agent.enterprise_search import assistant_ledger as ledger
from pdos_next.agent.governance.run_reconciliation import (
    completed_record,
    finalize,
    mark_required,
    required,
)
from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Artifact
from pdos_next.providers.types import ProviderError
from tests.agent.enterprise_search.test_assistant_pg import SyntheticClient, execute, fixture
from tests.agent.enterprise_search.test_citation_inheritance_pg import (
    FollowupClient,
    continuation,
)
from tests.agent.enterprise_search.test_retrieval_pg import index, register


class StopAfterCitations(FollowupClient):
    """Refuses once the round has read inherited citation metadata.

    The same refusals as the interrupted-citation test on the agy branches: never resent
    (P185), and with ``unknown`` the outcome stays unknown so reconciliation is required.
    """

    def __init__(self, *, selector, unknown=False):
        super().__init__(selector=selector)
        self.unknown = unknown

    def turn(self, route, **kwargs):
        values = [json.loads(row["content"]) for row in kwargs["messages"] if row["role"] == "tool"]
        if values and "items" in values[-1]:
            raise ProviderError("PROVIDER_REFUSED", unknown=self.unknown)
        return super().turn(route, **kwargs)


class PartialClient(SyntheticClient):
    """The same synthetic answer, closed as partial with one stated gap."""

    def turn(self, route, **kwargs):
        value = super().turn(route, **kwargs)
        if value.structured and value.structured.get("status") == "completed":
            return replace(value, structured={
                **value.structured, "status": "partial", "unfinished": ["还缺一条供应商依据。"],
            })
        return value


def source(setup, title):
    identity = register(setup, title, "更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)
    return identity


def answered(setup, client=None, status="completed"):
    owner, scope, host, _adapter = fixture(setup, client or SyntheticClient())
    assert execute(owner, scope, host)["status"] == status
    return owner, scope


def followed(setup, owner, scope):
    child_owner, child, host, _adapter = continuation(setup, owner, scope, FollowupClient())
    assert execute(child_owner, child, host)["status"] == "completed"
    return child_owner, child


def interrupted(setup, owner, scope, *, reconciled):
    """A later round stopped after reading metadata: failed, or technically reconciled."""
    from dataclasses import replace as changed

    with owner.store.transaction(scope) as (session, run):
        session_id = run.session_id
        cited = next(iter(ledger.search_issued(session, scope)))
    middle_owner, middle, host, _adapter = fixture(
        setup, StopAfterCitations(selector={"reference_id": cited}, unknown=reconciled),
        session_id=session_id, continued_from_id=scope.run_id,
    )
    # P101/graph_inline closes the interrupted round cleanly; then it is recorded failed,
    # or closed by technical reconciliation.
    stopped = execute(middle_owner, middle, host)
    if reconciled:
        with middle_owner.store.transaction(middle, lock=True) as (_session, run):
            manual = not required(run)
            if manual:  # As the main-line test does, where the refusal does not mark it.
                run.state, run.error_code = "waiting_input", "EXTERNAL_OUTCOME_UNKNOWN"
        if manual:
            mark_required(middle_owner.store, middle)
        finalize(setup.engine, changed(setup.ctx, category_id=None), middle.run_id,
                 automatic=True)
    else:
        # The refusal already closed it failed; its binding is now immutable (kernel_run_guard).
        assert stopped["status"] == "failed", stopped
    return middle_owner, middle, session_id


def resumed(setup, session_id, scope):
    """A later round after an interrupted one, as the interrupted-citation test starts it."""
    owner, child, host, _adapter = fixture(
        setup, FollowupClient(), session_id=session_id, continued_from_id=scope.run_id
    )
    assert execute(owner, child, host)["status"] == "completed"
    return owner, child


def withdraw(setup, identity):
    with Session(setup.admin) as session, session.begin():
        session.get(Artifact, identity).status = "withdrawn"


def reading(setup, **options):
    return tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                          requester_id=setup.human, category_id=None, **options)


def test_page_cache_lives_for_one_check_only(setup):
    identity = source(setup, "漏气处理记录")
    _owner, scope = answered(setup)
    with reading(setup, read_snapshot=True) as session:
        run = session.get(AgentRun, scope.run_id)
        assert assistant_answer.hidden_runs(session, [run]) == set()
        assert ledger.page_memo(session) is None and ledger._PASS not in session.info
        with ledger.one_pass(session):
            outer = session.info[ledger._PASS]
            before = {part: dict(values) for part, values in outer.items()}
            assert assistant_answer.hidden_runs(session, [run]) == set()
            # An outer pass gets back exactly the memo it had: nothing of the page stays.
            assert session.info[ledger._PASS] is outer and "page" not in outer
            assert {part: dict(values) for part, values in outer.items()} == before
    with reading(setup) as session:
        run = session.get(AgentRun, scope.run_id)
        assert assistant_answer.hidden_runs(session, [run]) == set()
        withdraw(setup, identity)
        # The second call in the same session is a new check of current state.
        assert assistant_answer.hidden_runs(session, [run]) == {run.id}
        assert ledger.page_memo(session) is None


def decided(setup, monkeypatch, ids, category_id=None):
    """The hidden set of one page check, and of every run checked alone without the cache."""
    def reader():
        return tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                              requester_id=setup.human, category_id=category_id,
                              read_snapshot=True)

    with reader() as session:
        rows = [session.get(AgentRun, i) for i in ids]
        # A row ordinary RLS already hides is never in a page check; lists show its goal.
        invisible = {i for i, row in zip(ids, rows, strict=True) if row is None}
        page = assistant_answer.hidden_runs(session, [row for row in rows if row is not None])
    with monkeypatch.context() as patched:
        # Without the page cache: every run checked alone, in its own pass, as before D757.
        patched.setattr(ledger, "page_pass", lambda session, _runs: ledger.one_pass(session))
        with reader() as session:
            alone = {identity for identity in ids if identity not in invisible
                     and assistant_answer.hidden_runs(session, [session.get(AgentRun, identity)])}
    return page, alone, invisible


def test_personal_page_decides_each_run_exactly_as_its_own_check(setup, monkeypatch):
    first = source(setup, "漏气早期记录")
    _owner, withdrawn = answered(setup)
    withdraw(setup, first)  # The cited source is withdrawn: that answer is hidden.
    source(setup, "漏气处理记录")
    _owner, kept = answered(setup)
    owner, chain = answered(setup)
    _owner, chained = followed(setup, owner, chain)
    _owner, partial = answered(setup, PartialClient(), "partial")
    owner, root = answered(setup)
    # An earlier round that failed and never got a run_reconciled event, and one that
    # technical reconciliation closed with that event; each with a later round after it.
    _owner, failed, session_id = interrupted(setup, owner, root, reconciled=False)
    _owner, after_failed = resumed(setup, session_id, failed)
    owner, other_root = answered(setup)
    _owner, reconciled, session_id = interrupted(setup, owner, other_root, reconciled=True)
    _owner, after_reconciled = resumed(setup, session_id, reconciled)
    with Session(setup.admin) as session:
        states = {scope.run_id: session.get(AgentRun, scope.run_id).state
                  for scope in (partial, failed, reconciled)}
        recorded = {run_id for run_id, in session.query(AgentEvent.run_id).filter(
            AgentEvent.run_id.in_([failed.run_id, reconciled.run_id]),
            AgentEvent.body["type"].astext == "run_reconciled",
        )}
    assert states == {partial.run_id: "partial", failed.run_id: "failed",
                      reconciled.run_id: "failed"}
    assert recorded == {reconciled.run_id}
    ids = [scope.run_id for scope in (
        withdrawn, kept, chain, chained, partial, root, failed, after_failed,
        other_root, reconciled, after_reconciled,
    )]
    page, alone, invisible = decided(setup, monkeypatch, ids)
    assert page == alone and not invisible
    assert withdrawn.run_id in page
    assert not {kept.run_id, chain.run_id, chained.run_id, partial.run_id} & page
    assert not {after_failed.run_id, after_reconciled.run_id} & page


def test_category_page_with_rebinding_and_broken_chain_decides_as_single_checks(
    setup, monkeypatch
):
    from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
    from tests.agent.kernel.test_material_candidate_edits_pg import proposal_command
    from tests.agent.kernel.test_owner_history_pg import shared_source
    from tests.agent.kernel.test_owner_history_pg import withdraw as revoke
    from tests.agent.kernel.test_run_continuation import finish, start
    from tests.agent.kernel.test_run_continuation import scope as bound_scope
    from tests.categories.products.test_definition_item_commands_pg import confirmed

    # A session rebound to the proposal saved in it, then continued under that binding.
    fixture, command = proposal_command(setup)
    confirmed(setup, command)
    with Session(setup.admin) as session, session.begin():
        session.get(AgentRun, fixture.scope.run_id).state = "completed"
    bound_child, _ = start(setup, goal="继续修订刚保存的提案",
                           continue_from_run_id=str(fixture.scope.run_id))
    # A chain whose earlier round read a source shared only through an audience grant;
    # revoking the grant hides that round, so the later round's chain no longer resolves.
    identity, audience = shared_source(setup)
    parent, _ = start(setup, sources=[{"artifact_id": str(identity), "expected_revision": 1}])
    finish(setup, parent)
    broken_child, _ = start(setup, continue_from_run_id=str(parent))
    plain, _ = start(setup)
    finish(setup, plain)
    plain_child, _ = start(setup, continue_from_run_id=str(plain))
    host = Bootstrap(setup.engine)
    host.adapters()
    for child in (bound_child, broken_child, plain_child):
        # Freeze each later round's history as its execution does, before the revocation.
        assert host.project_context(bound_scope(setup, child), "继续")["conversation"]["turns"]
    revoke(setup, audience)
    ids = [fixture.scope.run_id, bound_child, broken_child, plain, plain_child]
    page, alone, invisible = decided(setup, monkeypatch, ids, setup.category)
    assert page == alone
    assert parent not in ids and broken_child in page | invisible
    assert not {fixture.scope.run_id, bound_child, plain, plain_child} & (page | invisible)


def test_reconciliation_events_come_only_from_rows_read(setup):
    source(setup, "漏气处理记录")
    owner, root = answered(setup)
    _owner, failed, _session_id = interrupted(setup, owner, root, reconciled=False)
    owner, other_root = answered(setup)
    _owner, reconciled, _session_id = interrupted(setup, owner, other_root, reconciled=True)
    _owner, outside = answered(setup, PartialClient(), "partial")
    statements = []

    def observed(*_args, **_kwargs):
        statements.append(1)

    with reading(setup, read_snapshot=True) as session:
        rows = {scope.run_id: session.get(AgentRun, scope.run_id)
                for scope in (failed, reconciled, outside)}
        plain = {identity: completed_record(session, row) for identity, row in rows.items()}
        assert plain[failed.run_id] is None and plain[outside.run_id] is None
        assert plain[reconciled.run_id]["original_cancel_epoch"] == 0
        with ledger.page_pass(session, [rows[failed.run_id], rows[reconciled.run_id]]):
            event.listen(setup.engine, "before_cursor_execute", observed)
            try:
                statements.clear()
                assert completed_record(session, rows[failed.run_id]) is None
                assert completed_record(session, rows[reconciled.run_id]) == plain[
                    reconciled.run_id]
                assert len(statements) == 1  # One read for every covered run.
                cached = ledger.page_memo(session)["reconciled"]["events"]
                assert set(cached) == {reconciled.run_id}
                assert all(isinstance(row, AgentEvent) for row in cached.values())
                statements.clear()
                # A run the page did not cover is read exactly as before.
                assert completed_record(session, rows[outside.run_id]) is None
                assert len(statements) == 1
            finally:
                event.remove(setup.engine, "before_cursor_execute", observed)


def test_list_statements_do_not_grow_with_the_page(setup):
    source(setup, "漏气处理记录")
    owner, root = answered(setup)
    with owner.store.transaction(root) as (_session, run):
        session_id = run.session_id
    answered(setup)
    owner, tail = followed(setup, owner, root)
    routes = (
        "/v1/personal/agent-sessions",
        f"/v1/personal/agent-sessions/{session_id}/runs",
        "/v1/personal/agent-runs",
    )
    statements = []

    def counted():
        result = {}
        for route in routes:
            statements.clear()
            response = setup.client.get(route, headers=setup.headers)
            assert response.status_code == 200, response.text
            assert all(item.get("status") != "hidden" for item in response.json()["items"])
            result[route] = len(statements)
        return result

    def observed(*_args, **_kwargs):
        statements.append(1)

    event.listen(setup.engine, "before_cursor_execute", observed)
    try:
        small = counted()
        for _ in range(2):
            answered(setup)
            owner, tail = followed(setup, owner, tail)
        assert counted() == small
    finally:
        event.remove(setup.engine, "before_cursor_execute", observed)
