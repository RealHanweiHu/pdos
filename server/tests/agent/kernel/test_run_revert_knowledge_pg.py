"""D916: whole-run undo restores the category knowledge one run wrote (synthetic history)."""

from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Outbox, Receipt
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.category_models import (
    KnowledgeCurrent,
    KnowledgeEntry,
)
from tests.agent.kernel.test_public_run_revert import preview
from tests.agent.kernel.test_transactions import run


def _write(setup, run_id, lineage, version, content):
    """One AI knowledge version, as `category.knowledge.add` writes it, with its receipt.

    Synthetic history: the provenance triggers that tie an AI version to its model
    tool call are off for this insert only. The undo under test runs with all of them.
    """
    receipt, entry = uuid4(), uuid4()
    with tenant_session(
        setup.admin, setup.tenant, actor_id=setup.agent, requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.add(Receipt(
            id=receipt, tenant_id=setup.tenant, category_id=setup.category, product_id=None,
            command_id=uuid4(), actor_id=setup.agent, requester_id=setup.human,
            operation="category.knowledge.add", subject_type="category_knowledge",
            subject_id=lineage, subject_revision=version, visibility="category",
            request_digest=digest(str(uuid4())), intent_digest=digest(str(uuid4())),
            agent_run_id=run_id, result={"lineage_id": str(lineage), "version": version},
        ))
        s.flush()
        s.add(KnowledgeEntry(
            id=entry, tenant_id=setup.tenant, category_id=setup.category, lineage_id=lineage,
            version=version, action="add" if version == 1 else "supersede", kind="boundary",
            content=content, regions=[], source_refs=[], origin="ai_draft",
            writer_id=setup.agent, run_id=run_id, receipt_id=receipt,
        ))
        s.flush()
        current = s.get(KnowledgeCurrent, (setup.tenant, lineage))
        if current:
            current.current_entry_id, current.current_version = entry, version
        else:
            s.add(KnowledgeCurrent(
                tenant_id=setup.tenant, category_id=setup.category, lineage_id=lineage,
                kind="boundary", current_entry_id=entry, current_version=version,
                status="active", origin="ai_draft",
            ))


def _finish(store, scope):
    with store.transaction(scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}


def _history(setup):
    earlier_store, earlier = run(setup, product_id=None)
    created, superseded = uuid4(), uuid4()
    _write(setup, earlier.run_id, superseded, 1, {"text": "旧边界：IP54"})
    _finish(earlier_store, earlier)
    store, scope = run(setup, product_id=None)
    _write(setup, scope.run_id, created, 1, {"text": "新边界：续航 8 小时"})
    _write(setup, scope.run_id, superseded, 2, {"text": "改写边界：IP67"})
    _finish(store, scope)
    return earlier, scope, created, superseded


def _lineage(s, setup, lineage):
    current = s.get(KnowledgeCurrent, (setup.tenant, lineage))
    return current, s.get(KnowledgeEntry, current.current_entry_id)


def test_whole_run_undo_withdraws_new_knowledge_and_restores_superseded_version(setup):
    _earlier, scope, created, superseded = _history(setup)
    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    assert {r["operation"] for r in candidate.json()["review"]["receipts"]} == {
        "category.knowledge.add"
    }
    done = setup.client.post(
        f"/v1/categories/{setup.category}/commands", headers=setup.headers,
        json=candidate.json()["command"],
    )
    assert done.status_code == 200, done.text
    with Session(setup.admin) as s:
        actual = s.get(AgentRun, scope.run_id)
        assert actual.reverted_at
        current, entry = _lineage(s, setup, created)
        assert (current.status, current.current_version, entry.action) == (
            "withdrawn", 2, "withdraw"
        )
        assert entry.receipt_id == actual.revert_receipt_id and entry.origin == "human"
        current, entry = _lineage(s, setup, superseded)
        # The earlier run's text is back as v3, now the confirming person's own version.
        assert (current.status, current.current_version, entry.action) == (
            "active", 3, "supersede"
        )
        assert entry.content == {"text": "旧边界：IP54"}
        assert (entry.origin, entry.writer_id, entry.run_id) == ("human", setup.human, None)
        assert current.origin == "human" and entry.receipt_id == actual.revert_receipt_id
        # Search indexing hears about it (D916): the undo receipt's event is routed.
        event = s.scalar(select(Outbox).where(Outbox.receipt_id == actual.revert_receipt_id))
        from pdos_next.agent.enterprise_search.events import EVENTS

        assert event.type in EVENTS


def test_whole_run_undo_refuses_when_knowledge_changed_after_the_run(setup):
    _earlier, scope, created, _superseded = _history(setup)
    later_store, later = run(setup, product_id=None)
    _write(setup, later.run_id, created, 2, {"text": "之后另一次运行的改写"})
    _finish(later_store, later)
    denied = preview(setup, scope)
    assert denied.status_code == 409, denied.text
    assert "已有修改" in denied.text
    with Session(setup.admin) as s:
        assert s.get(AgentRun, scope.run_id).reverted_at is None
        current, _ = _lineage(s, setup, created)
        assert (current.status, current.current_version) == ("active", 2)
