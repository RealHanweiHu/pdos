"""Completed metadata survives interruption; old execution and business proofs do not."""

import json
from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.deterministic_proofs import (
    _historical_read,
    archived_citation_read,
)
from pdos_next.agent.domain_bindings.execution import scope_for_run
from pdos_next.agent.domain_bindings.primitive_facades import resolve_call_target
from pdos_next.agent.enterprise_search import assistant_ledger as ledger
from pdos_next.agent.enterprise_search.assistant_sources import human_snapshot
from pdos_next.agent.governance.run_reconciliation import finalize
from pdos_next.agent.kernel.types import ToolCall
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.agent.session.run_store import cancel_run
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Artifact
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderError
from tests.agent.enterprise_search.test_assistant_pg import execute, fixture
from tests.agent.enterprise_search.test_citation_inheritance_pg import FollowupClient, parent


class StopAfterMetadata(FollowupClient):
    def __init__(self, *, selector, on_interrupt):
        super().__init__(selector=selector)
        self.on_interrupt = on_interrupt

    def turn(self, route, **kwargs):
        values = [json.loads(row["content"]) for row in kwargs["messages"] if row["role"] == "tool"]
        if values and "items" in values[-1]:
            self.delivered = values[-1]["items"][0]
            self.on_interrupt()
        turn = super().turn(route, **kwargs)
        if not values and turn.calls and turn.calls[0].name == "workspace.inspect":
            # A device category listing uses the same facade as the citation selector.
            listing = ToolCall(id="list-categories", name="workspace.inspect",
                               arguments={"kind": "categories", "params": {}})
            return replace(turn, calls=(listing, *turn.calls))
        return turn


@pytest.mark.parametrize("terminal", ["failed", "cancelled", "reconciled"])
def test_metadata_outside_preview_survives_interruption_without_reviving_old_run(setup, terminal):
    _ids, owner, root, _adapter, _output = parent(setup, count=5)
    with owner.store.transaction(root) as (session, run):
        sid = run.session_id
        root_cid, root_item = list(ledger.search_issued(session, root).items())[3]
    middle_ref = {}

    def interrupt():
        if terminal == "cancelled":
            with tenant_session(
                setup.engine, setup.tenant, actor_id=setup.human, requester_id=setup.human
            ) as session:
                cancel_run(session, replace(setup.ctx, category_id=None), middle_ref["run_id"])
            raise ProviderError("MODEL_CANCELLED")
        if terminal == "reconciled":
            # Non-resent unknown outcome: graph_activities marks reconciliation required.
            raise ProviderError("PROVIDER_REFUSED", unknown=True)
        # Non-resent refusal (P185 resends ConnectionError up to 2x and ends partial).
        raise ProviderError("PROVIDER_REFUSED")

    client = StopAfterMetadata(selector={"reference_id": root_cid}, on_interrupt=interrupt)
    middle_owner, middle, middle_host, _adapter = fixture(
        setup, client, session_id=sid, continued_from_id=root.run_id
    )
    middle_ref["run_id"] = middle.run_id
    frozen = middle_owner.project_context(middle, "核对第四条来源")["work_state"]
    assert root_cid not in {ref["origin_citation_id"] for ref in frozen["citations"]}

    # P101/graph_inline closes non-retryable node failures cleanly; real cancel_run
    # advances cancel_epoch so execute()'s trailing transaction raises CANCELLED_RUN.
    if terminal == "cancelled":
        with pytest.raises(DomainError) as exc:
            execute(middle_owner, middle, middle_host)
        assert exc.value.code == "CANCELLED_RUN"
    else:
        interrupted = execute(middle_owner, middle, middle_host)
        if terminal == "reconciled":
            assert interrupted["status"] == "needs_reconciliation", interrupted
            # Automatic technical reconciliation closes the Run and advances cancel_epoch;
            # the owner must still read it and continue from its sealed metadata reads.
            closed = finalize(
                setup.engine, replace(setup.ctx, category_id=None), middle.run_id, automatic=True
            )
            assert closed["status"] == "failed" and closed["reconciliation"][
                "original_cancel_epoch"] == 0
        else:
            assert interrupted["status"] == "failed", interrupted
    status = "failed" if terminal == "reconciled" else terminal
    assert client.delivered["origin_citation_id"] == root_cid
    alias = client.delivered["citation_id"]
    detail = setup.client.get(f"/v1/personal/agent-runs/{middle.run_id}", headers=setup.headers)
    assert detail.status_code == 200 and detail.json()["status"] == status, detail.text
    events = setup.client.get(
        f"/v1/personal/agent-runs/{middle.run_id}/events", headers=setup.headers
    )
    assert events.status_code == 200, events.text
    with human_snapshot(setup.engine, middle) as session:
        run = session.get(AgentRun, middle.run_id)
        assert run.state == status
        canonical = scope_for_run(run)
        reads = session.scalars(select(AgentToolCall).where(
            AgentToolCall.run_id == run.id, AgentToolCall.state == "completed",
        )).all()
        by_tool = {resolve_call_target(session, row)[0]: row for row in reads}
        call = by_tool["assistant.citations.read"]
        listing = by_tool["category.list"]
        with pytest.raises(DomainError) as refused:
            archived_citation_read(session, canonical, listing.id, deny=ledger.deny)
        assert refused.value.detail["reason_key"] == "assistant_archive_tool_invalid"
        assert call.state == "completed"
        archived_citation_read(session, canonical, call.id, deny=ledger.deny)
        with pytest.raises(DomainError):
            _historical_read(session, canonical, call.id, "ordinary/v1", deny=ledger.deny)
        with pytest.raises(DomainError):
            archived_citation_read(
                session, replace(canonical, requester_id=setup.peer), call.id, deny=ledger.deny
            )
    child_client = FollowupClient(selector={"reference_id": alias})
    child_owner, child, host, adapter = fixture(
        setup, child_client, session_id=sid, continued_from_id=middle.run_id
    )
    output = execute(child_owner, child, host)
    assert output["status"] == "completed", output
    answer = output["result"]["assistant"]
    assert (
        answer["lookup"] == "cited" and answer["sources"][0]["source_id"] == root_item["source_id"]
    )
    assert answer["citation_ids"][0] not in {alias, root_cid}
    with child_owner.store.transaction(child) as (session, _run):
        reads = session.scalars(select(AgentToolCall).where(AgentToolCall.run_id == child.run_id))
        assert all(resolve_call_target(session, row)[0] != "assistant.search" for row in reads)
        selected = ledger.issued(session, child)[answer["citation_ids"][0]]
        assert selected["origin_run_id"] == str(root.run_id)
    assert child_client.calls == 5
    with Session(setup.admin) as session, session.begin():
        session.get(Artifact, UUID(root_item["source_id"])).status = "withdrawn"
    with pytest.raises(DomainError):
        adapter.guard(child)


def test_archived_reader_never_accepts_extraction_or_a_different_scope(setup):
    _ids, owner, scope, _adapter, _output = parent(setup)
    with owner.store.transaction(scope) as (session, _run):
        call = session.scalar(
            select(AgentToolCall).where(
                AgentToolCall.run_id == scope.run_id, AgentToolCall.tool == "assistant.extract"
            )
        )
        with pytest.raises(DomainError) as error:
            archived_citation_read(session, scope, call.id, deny=ledger.deny)
        assert error.value.detail["reason_key"] == "assistant_archive_tool_invalid"
