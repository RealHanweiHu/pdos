"""D484: a deleted personal note's copies in the tool-call ledger are cleared (P94 口径).

Real roles, real row-level security and the real kernel guards of the isolated
pdos_test database. The ledger rows are written the way the host writes them: a
completed model row, then read rows bound to it, with what ``memory.search`` actually
returned. No model or embedding calls.

"""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.enterprise_search.assistant_adapter import AssistantReadAdapter
from pdos_next.agent.kernel.bindings import ReadSource, execution_key
from pdos_next.agent.memory.assemble import frozen
from pdos_next.agent.memory.tool import memory_search
from pdos_next.agent.memory.tool_call_copies import clear
from pdos_next.agent.session.model_binding import ModelBinding
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.agent.session.read_execution import build_read_binding
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.agent.subtasks.result_continuation import handle_for, page_view
from pdos_next.core.database import tenant_session
from pdos_next.core.service import digest
from tests.agent.memory.support import finish, scope, start

BASE = "/v1/personal/memory"
RECEIPT = "工具调用记录里的副本 30 天内清除，已经给出的回答不改。"
OPEN = "Read provenance requires current active Run|Kernel call immutable"


def add(setup, text_value, *, headers=None, **extra):
    response = setup.client.post(f"{BASE}/notes", headers=headers or setup.headers, json={
        "request_key": str(uuid4()),
        "note": {"kind": "convention", "text": text_value, "scope": {"kind": "global"}, **extra},
    })
    assert response.status_code == 200, response.text
    return response.json()["note"]


def delete(setup, note, *, headers=None):
    response = setup.client.post(
        f"{BASE}/notes/{note['note_id']}/deletion", headers=headers or setup.headers,
        json={"request_key": str(uuid4()), "expected_revision": 1})
    assert response.status_code == 200, response.text
    return response.json()


def ledger(setup, run_id, *, requester=None):
    """Fix the Run's model facts, as its first model call does, and return a binding."""
    store = KernelStore(setup.engine)
    bound = scope(setup, run_id, requester=requester)
    binding = ModelBinding(
        model_version="synthetic-model", model_route_digest="a" * 64,
        tool_definitions_digest="b" * 64, prompt_digest="c" * 64, isolation="main",
        cancel_epoch=0,
    )
    with store.transaction(bound, lock=True) as (session, run):
        frozen(session, run)  # The Run takes the owner's aliases at its first assembly.
        run.versions = {
            **run.versions, "model_version": binding.model_version,
            "model_route_digest": binding.model_route_digest,
            "tool_definitions": {"main": binding.tool_definitions_digest},
            "prompt_prefixes": {"main": binding.prompt_digest},
        }
    return store, bound, binding


def read_row(store, bound, binding, tool, arguments, produce):
    """One completed model row asking for ``tool``, then the read row bound to it."""
    model_id, _ = store.claim(
        bound, f"synthetic-model:{uuid4()}", "model", {"synthetic": True},
        execution_binding=binding.model_dump(mode="json"),
    )
    store.settle(bound, model_id, result={"calls": [{"name": tool, "arguments": arguments}]})
    source = ReadSource(model_call_id=model_id, response_index=0)
    with store.transaction(bound) as (_, run):
        read_binding = build_read_binding(
            bound, run, default_registry().get(tool), source, binding,
        ).model_dump(mode="json")
    call_id, _ = store.claim(
        bound, execution_key(bound.run_id, model_id, 0), tool, arguments,
        execution_binding=read_binding,
    )
    result = produce(execution_key(bound.run_id, model_id, 0))
    store.settle(bound, call_id, result=result)
    return call_id, result


def searched(setup, store, bound, binding, query):
    arguments = {"query": query, "kinds": ["note"]}
    return read_row(store, bound, binding, "memory.search", arguments,
                    lambda _: memory_search(store)(bound, arguments))


def enterprise_searched(store, bound, binding, query):
    arguments = {"query": query}
    adapter = AssistantReadAdapter(store, commands=None)
    return read_row(store, bound, binding, "assistant.search", arguments,
                    lambda key: adapter.search(bound, arguments, intent_key=key))


def page_of(store, bound, binding, parent_id, parent_result):
    handle = handle_for(parent_id, parent_result)
    arguments = {"handle": handle, "page": 1}
    return read_row(store, bound, binding, "result.read", arguments,
                    lambda _: page_view(parent_result, handle, 1, 3_936))


def row(setup, call_id):
    with Session(setup.admin) as session:
        found = session.execute(text(
            "SELECT to_jsonb(c) AS body FROM agent_tool_calls c WHERE c.id=:id"),
            {"id": call_id}).scalar_one()
    return found


def words(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def test_receipt_says_ledger_copies_go_within_30_days_and_answers_stay(setup):
    receipt = delete(setup, add(setup, "气泵报价按含税价比较"))
    assert receipt["note"].endswith(RECEIPT)
    assert "最迟 30 天内随检查点清除" in receipt["note"]  # P94 第 4 项 is unchanged.


def test_deleted_note_leaves_the_ledger_and_everything_else_stays(setup):
    kept = add(setup, "质检报告先看气密性结果")
    gone = add(setup, "气泵报价按含税价比较")
    alias = add(setup, "", kind="alias", alias_term="气嘴", alias_canonical="气门嘴 VX-4319")
    run_id, _ = start(setup, goal="气嘴报价和质检")
    store, bound, binding = ledger(setup, run_id)
    search_id, found = searched(setup, store, bound, binding, "气嘴 气泵报价 气密性")
    assert {card["note_id"] for card in found["notes"]} == {
        kept["note_id"], gone["note_id"], alias["note_id"]}
    assert found["retrieval"]["alias_expansion"][0]["expanded_with"] == ["气门嘴 VX-4319"]
    enterprise_id, enterprise = enterprise_searched(store, bound, binding, "气嘴 供应商")
    assert "VX-4319" in enterprise["query_trace"]["codes"]
    page_id, page = page_of(store, bound, binding, search_id, found)
    assert "含税价" in page["preview"]
    alias_page_id, alias_page = page_of(store, bound, binding, enterprise_id, enterprise)
    assert "气门嘴" in alias_page["preview"]
    before = {identity: row(setup, identity)
              for identity in (search_id, enterprise_id, page_id, alias_page_id)}

    for note in (gone, alias):
        delete(setup, note)
    # The Run is still open: it reads its own rows by digest, so nothing is touched yet.
    assert clear(setup.dispatch, setup.tenant) == dict.fromkeys(
        ("calls", "note_cards", "alias_expansions", "result_pages"), 0)
    assert row(setup, search_id) == before[search_id]

    finish(setup, run_id, unfinished=("待核含税价",))
    with Session(setup.admin) as session:
        answer = session.get(AgentRun, run_id).result
    assert "含税价" in words(answer)
    beats = []
    counts = clear(setup.dispatch, setup.tenant, heartbeat=lambda: beats.append(1))
    assert counts == {"calls": 2, "note_cards": 2, "alias_expansions": 2, "result_pages": 2}
    assert beats == [1]

    after = {identity: row(setup, identity) for identity in before}
    for identity in before:
        # Nothing but ``result`` changed: identity, tool, time, digests, binding, usage.
        assert ({key: value for key, value in after[identity].items() if key != "result"}
                == {key: value for key, value in before[identity].items() if key != "result"})
        for lost in ("含税价", "气门嘴", "气嘴", "VX-4319"):
            assert lost not in words(after[identity]["result"])
    stub = {"kind": "note", "cleared": "note_deleted"}
    cards = {card["note_id"]: card for card in after[search_id]["result"]["notes"]}
    assert cards[gone["note_id"]] == {**stub, "note_id": gone["note_id"], "revision": 1}
    assert cards[alias["note_id"]] == {**stub, "note_id": alias["note_id"], "revision": 1}
    # The note that was not deleted keeps its whole card, in its place.
    untouched = next(card for card in found["notes"] if card["note_id"] == kept["note_id"])
    assert cards[kept["note_id"]] == untouched and untouched["text"] == "质检报告先看气密性结果"
    assert [card["note_id"] for card in after[search_id]["result"]["notes"]] == [
        card["note_id"] for card in found["notes"]]
    expansion = {"note_id": alias["note_id"], "revision": 1, "cleared": "note_deleted"}
    assert after[search_id]["result"]["retrieval"] == {
        **found["retrieval"], "alias_expansion": [expansion]}
    assert after[search_id]["result"] == {
        **found, "notes": after[search_id]["result"]["notes"],
        "retrieval": after[search_id]["result"]["retrieval"]}
    assert after[enterprise_id]["result"] == {
        **enterprise,
        "personal_alias_expansion": {**enterprise["personal_alias_expansion"],
                                     "applied": [expansion]},
        "query_trace": {**enterprise["query_trace"], "terms": [], "removed": [],
                        "codes": [], "families": []},
    }
    assert after[page_id]["result"] == {**page, "preview": "", "cleared": "note_deleted"}

    assert after[alias_page_id]["result"] == {
        **alias_page, "preview": "", "cleared": "note_deleted"}

    with Session(setup.admin) as session:
        assert session.get(AgentRun, run_id).result == answer

    # A second pass finds nothing left to do.
    assert clear(setup.dispatch, setup.tenant)["calls"] == 0
    assert {identity: row(setup, identity) for identity in before} == after


def test_only_the_owners_closed_runs_of_this_tenant_are_cleared(setup):
    mine = add(setup, "气泵报价按含税价比较")
    peer_headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    theirs = add(setup, "气泵报价按含税价比较", headers=peer_headers)
    run_id, _ = start(setup, goal="气泵报价")
    store, bound, binding = ledger(setup, run_id)
    search_id, found = searched(setup, store, bound, binding, "气泵报价")
    assert [card["note_id"] for card in found["notes"]] == [mine["note_id"]]
    peer_run, _ = start(setup, goal="气泵报价", headers=peer_headers)
    peer_store, peer_bound, peer_binding = ledger(setup, peer_run, requester=setup.peer)
    peer_id, peer_found = searched(setup, peer_store, peer_bound, peer_binding, "气泵报价")
    assert [card["note_id"] for card in peer_found["notes"]] == [theirs["note_id"]]
    finish(setup, run_id)
    finish(setup, peer_run, requester=setup.peer)
    delete(setup, theirs, headers=peer_headers)

    # Another tenant's pass does nothing here, and the function refuses a tenant
    # other than the session's own.
    assert clear(setup.dispatch, setup.other_tenant)["calls"] == 0
    with pytest.raises(DBAPIError, match="current tenant"):
        with tenant_session(setup.dispatch, setup.other_tenant) as session:
            session.execute(text("SELECT * FROM memory_clear_tool_call_copies(:t,10)"),
                            {"t": setup.tenant})
    assert row(setup, peer_id)["result"] == peer_found

    assert clear(setup.dispatch, setup.tenant) == {
        "calls": 1, "note_cards": 1, "alias_expansions": 0, "result_pages": 0}
    assert "含税价" not in words(row(setup, peer_id)["result"])
    assert row(setup, search_id)["result"] == found  # My note is still there, so is my copy.


def test_guards_admit_the_clearing_and_nothing_else(setup):
    note = add(setup, "气泵报价按含税价比较")
    run_id, _ = start(setup, goal="气泵报价")
    store, bound, binding = ledger(setup, run_id)
    search_id, found = searched(setup, store, bound, binding, "气泵报价")
    finish(setup, run_id)
    stub = {"kind": "note", "note_id": note["note_id"], "revision": 1, "cleared": "note_deleted"}
    cleared = {**found, "notes": [stub]}

    def rewrite(result, *, role):
        engine = setup.dispatch if role == "dispatch" else setup.engine
        with tenant_session(engine, setup.tenant, actor_id=setup.agent,
                            requester_id=setup.human, category_id=setup.category) as session:
            session.execute(text(
                "UPDATE agent_tool_calls SET result=CAST(:result AS jsonb) WHERE id=:id"),
                {"result": json.dumps(result), "id": search_id})

    # The note still exists: even the exact cleared form is refused.
    with pytest.raises(DBAPIError, match=OPEN):
        rewrite(cleared, role="app")
    delete(setup, note)
    # Deleted, but anything other than the exact cleared form is still refused ...
    for forged in ({**found, "notes": []}, {**cleared, "status": "forged"},
                   {**found, "notes": [{**stub, "text": "换成别的话"}]}):
        with pytest.raises(DBAPIError, match=OPEN):
            rewrite(forged, role="app")
    # ... the dispatch role has no access to the table at all, only the function ...
    with pytest.raises(DBAPIError, match="permission denied"):
        rewrite(cleared, role="dispatch")
    # ... and no other column may change along with it.
    with pytest.raises(DBAPIError, match=OPEN):
        with tenant_session(setup.engine, setup.tenant, actor_id=setup.agent,
                            requester_id=setup.human, category_id=setup.category) as session:
            session.execute(text(
                "UPDATE agent_tool_calls SET result=CAST(:result AS jsonb),charged_tokens=7 "
                "WHERE id=:id"), {"result": json.dumps(cleared), "id": search_id})
    assert row(setup, search_id)["result"] == found
    assert clear(setup.dispatch, setup.tenant)["note_cards"] == 1
    assert row(setup, search_id)["result"] == cleared
    with Session(setup.admin) as session:
        assert session.get(AgentRun, run_id).state == "completed"
        assert session.get(AgentToolCall, UUID(str(search_id))).input_digest == digest(
            ["memory.search", {"query": "气泵报价", "kinds": ["note"]}])


def test_pass_takes_more_than_one_batch(setup, monkeypatch):
    from pdos_next.agent.memory import tool_call_copies

    note = add(setup, "气泵报价按含税价比较")
    run_id, _ = start(setup, goal="气泵报价")
    store, bound, binding = ledger(setup, run_id)
    calls = [searched(setup, store, bound, binding, "气泵报价")[0] for _ in range(3)]
    finish(setup, run_id)
    delete(setup, note)
    monkeypatch.setattr(tool_call_copies, "BATCH", 2)
    beats = []
    assert clear(setup.dispatch, setup.tenant, heartbeat=lambda: beats.append(1)) == {
        "calls": 3, "note_cards": 3, "alias_expansions": 0, "result_pages": 0}
    assert len(beats) == 2
    assert all("含税价" not in words(row(setup, identity)["result"]) for identity in calls)


@pytest.mark.parametrize("batch", [0, 201, None])
def test_cleanup_rejects_unbounded_or_empty_batches(setup, batch):
    with pytest.raises(DBAPIError, match="bounded batch"), tenant_session(
        setup.dispatch, setup.tenant
    ) as session:
        session.execute(text("SELECT * FROM memory_clear_tool_call_copies(:tenant,:batch)"),
                        {"tenant": setup.tenant, "batch": batch})


def test_application_role_cannot_start_a_tenant_sweep(setup):
    with pytest.raises(DBAPIError, match="permission denied"), tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human
    ) as session:
        session.execute(text("SELECT * FROM memory_clear_tool_call_copies(:tenant,1)"),
                        {"tenant": setup.tenant})


def test_daily_activity_cleans_a_page_even_if_the_parent_was_already_redacted(setup, monkeypatch):
    from temporalio import activity

    from pdos_next.agent.memory.fanout import daily_task

    note = add(setup, "气泵报价按含税价比较")
    run_id, _ = start(setup, goal="气泵报价")
    store, bound, binding = ledger(setup, run_id)
    parent, found = searched(setup, store, bound, binding, "气泵报价")
    page_id, page = page_of(store, bound, binding, parent, found)
    finish(setup, run_id)
    delete(setup, note)
    canonical = {**found, "notes": [{"kind": "note", "note_id": note["note_id"],
                                     "revision": 1, "cleared": "note_deleted"}]}
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.agent,
                        requester_id=setup.human, category_id=setup.category) as session:
        session.execute(text("UPDATE agent_tool_calls SET result=CAST(:value AS jsonb) "
                             "WHERE id=:id"), {"value": json.dumps(canonical), "id": parent})
    assert "含税价" in row(setup, page_id)["result"]["preview"]
    monkeypatch.setattr(activity, "heartbeat", lambda: None)
    counts = daily_task(setup.engine, {"task": "tool_call_copies", "tenant_id": str(setup.tenant)})
    assert counts == {"calls": 1, "note_cards": 0, "alias_expansions": 0, "result_pages": 1}
    assert row(setup, page_id)["result"] == {**page, "preview": "", "cleared": "note_deleted"}


def test_revision_round_trip_restores_guards_and_private_functions(engines):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from migrations.versions import s0_0949_memory_tool_call_copies as revision

    def definitions(connection):
        return [connection.exec_driver_sql(
            "SELECT pg_get_functiondef(to_regprocedure(%s))", (signature,)
        ).scalar_one() for signature in (*revision.GUARDS, *revision._SIGNATURES)]

    # Uncommitted DDL tests the real installed migration on this isolated connection.
    with engines[0].connect() as connection, Operations.context(MigrationContext.configure(
        connection
    )):
        installed = definitions(connection)
        assert all(installed)
        revision.downgrade()
        previous = definitions(connection)
        assert all("memory_tool_call_clearing" not in guard for guard in previous[:2])
        assert previous[2:] == [None] * 4
        revision.upgrade()
        assert definitions(connection) == installed
