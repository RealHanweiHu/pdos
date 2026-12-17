"""P282 / D982 on real PostgreSQL: whole-run undo keeps the run's public web snapshots.

A public web snapshot is an immutable public reference (P120). ``ai.run.revert`` reverts
everything the run derived (here: category knowledge, a claim) and keeps each snapshot,
showing it in the preview and listing it in ``kept_public_snapshots``; the database atom
(``s0_1029``) checks that manifest against the run's actual snapshot receipts. Snapshot rows
and receipts are synthetic history (provenance triggers off for that insert only); the undo
under test runs with every guard on.
"""

import json
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core import run_revert
from pdos_next.core.agent_records import PublicWebSnapshot
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Claim, Consumption, Receipt
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.category_models import (
    KnowledgeCurrent,
    KnowledgeEntry,
)
from tests.agent.kernel.test_public_run_revert import history, preview
from tests.agent.kernel.test_run_revert_knowledge_pg import _finish, _write
from tests.agent.kernel.test_transactions import run


def _snapshot(setup, run_id, *, product_id=None, adopted=False, proven=True):
    """One snapshot as ``research.snapshot.register`` writes it, with its receipt.

    ``adopted``: the requester confirmed the run's snapshot candidate (T1); ``proven`` writes
    the consumed confirmation and adoption event that path always leaves.
    """
    receipt, snapshot = uuid4(), uuid4()
    confirmation = uuid4() if adopted and proven else None
    body = f"Synthetic public page {snapshot}"
    result = {
        "proof_version": 1,
        "snapshot_id": str(snapshot),
        "content_hash": sha256(body.encode()).hexdigest(),
        "registered_by_run_id": str(run_id),
    }
    if adopted:
        result["prepared_by_run_id"] = str(run_id)
    with tenant_session(
        setup.admin, setup.tenant, actor_id=setup.agent, requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        if confirmation:
            s.execute(
                text(
                    "INSERT INTO confirmations(id,tenant_id,category_id,product_id,actor_id,"
                    "subject_type,subject_id,operation,revision,token_hash,expires_at,consumed,"
                    "payload_digest,snapshot,created_at) VALUES "
                    "(:id,:t,:c,:p,:a,'public_web_snapshot',:sid,"
                    "'research.snapshot.register',1,:h,now()+interval '1 hour',true,:h,"
                    "CAST(:snap AS jsonb),now())"
                ),
                {
                    "id": confirmation, "t": setup.tenant, "c": setup.category,
                    "p": product_id, "a": setup.human, "sid": snapshot, "h": digest(str(uuid4())),
                    "snap": json.dumps({
                        "snapshot_id": str(snapshot), "registered_by_run_id": str(run_id),
                    }),
                },
            )
        s.add(Receipt(
            id=receipt, tenant_id=setup.tenant, category_id=setup.category,
            product_id=product_id, command_id=uuid4(), confirmation_id=confirmation,
            actor_id=setup.human if adopted else setup.agent, requester_id=setup.human,
            operation="research.snapshot.register", subject_type="public_web_snapshot",
            subject_id=snapshot, subject_revision=1, visibility="category",
            request_digest=digest(str(uuid4())), intent_digest=digest(str(uuid4())),
            agent_run_id=run_id, result=result,
        ))
        s.flush()
        s.add(PublicWebSnapshot(
            id=snapshot, tenant_id=setup.tenant, category_id=setup.category,
            owner_id=setup.human, visibility="category",
            url=f"https://maker.example/{snapshot}", final_url=f"https://maker.example/{snapshot}",
            title="Synthetic public page", summary="Synthetic", retrieved_at=datetime.now(UTC),
            markdown=body, content_hash=result["content_hash"], provider="local_synthetic",
            credibility="public", status="ok", registered_by_run_id=run_id, receipt_id=receipt,
        ))
        if confirmation:
            s.add(AgentEvent(
                id=uuid4(), tenant_id=setup.tenant, run_id=run_id, sequence=10_000,
                body={"type": "snapshot_candidate_adopted", "prepared_event_id": str(uuid4()),
                      "receipt_id": str(receipt)},
            ))
    return receipt, snapshot


def _knowledge_run(setup, *, snapshots=1, knowledge=True, adopted=False, proven=True):
    store, scope = run(setup, product_id=None)
    lineage = uuid4()
    if knowledge:
        _write(setup, scope.run_id, lineage, 1, {"text": "公开资料：最大压力 150 PSI"})
    kept = [
        _snapshot(setup, scope.run_id, adopted=adopted, proven=proven) for _ in range(snapshots)
    ]
    _finish(store, scope)
    return scope, lineage, kept


def _commit(setup, candidate):
    return setup.client.post(
        f"/v1/categories/{setup.category}/commands", headers=setup.headers,
        json=candidate.json()["command"],
    )


def _snapshot_row(s, snapshot):
    return s.execute(
        select(
            PublicWebSnapshot.id, PublicWebSnapshot.status, PublicWebSnapshot.visibility,
            PublicWebSnapshot.content_hash,
        ).where(PublicWebSnapshot.id == snapshot)
    ).one()


def test_undo_reverts_the_knowledge_and_keeps_the_snapshot_saying_so(setup):
    scope, lineage, kept = _knowledge_run(setup, snapshots=2)
    ((receipt_a, snapshot_a), (receipt_b, snapshot_b)) = kept
    with Session(setup.admin) as s:
        before = {snapshot: _snapshot_row(s, snapshot) for _, snapshot in kept}
    # Someone later cites the kept snapshot in their own knowledge: that never blocks the undo.
    other = uuid4()
    with tenant_session(
        setup.admin, setup.tenant, actor_id=setup.human, requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.add(KnowledgeEntry(
            id=uuid4(), tenant_id=setup.tenant, category_id=setup.category, lineage_id=other,
            version=1, action="add", kind="boundary", content={"text": "引用同一网页"},
            regions=[], source_refs=[{"snapshot_id": str(snapshot_a)}], origin="human",
            writer_id=setup.human, run_id=None, receipt_id=uuid4(),
        ))

    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    review = candidate.json()["review"]
    assert {item["snapshot_id"] for item in review["kept_public_snapshots"]} == {
        str(snapshot_a), str(snapshot_b)
    }
    assert "2 份公开网页快照" in review["effect"] and "保留不删除" in review["effect"]

    done = _commit(setup, candidate)
    assert done.status_code == 200, done.text
    with Session(setup.admin) as s:
        actual = s.get(AgentRun, scope.run_id)
        assert actual.reverted_at
        current = s.get(KnowledgeCurrent, (setup.tenant, lineage))
        assert current.status == "withdrawn"
        # The snapshots stay exactly as they were.
        assert {snapshot: _snapshot_row(s, snapshot) for _, snapshot in kept} == before
        manifest = s.get(Receipt, actual.revert_receipt_id).result["kept_public_snapshots"]
        assert sorted((m["receipt_id"], m["snapshot_id"]) for m in manifest) == sorted(
            [(str(receipt_a), str(snapshot_a)), (str(receipt_b), str(snapshot_b))]
        )
        assert {m["reason_code"] for m in manifest} == {"immutable_public_snapshot"}
        assert all(m["reason"] == run_revert.KEPT_SNAPSHOT_REASON for m in manifest)


def test_undo_reverts_the_claim_of_a_product_run_and_keeps_its_snapshot(setup):
    scope, _artifact, claim = history(setup)
    receipt, snapshot = _snapshot(setup, scope.run_id, product_id=setup.product)
    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    done = _commit(setup, candidate)
    assert done.status_code == 200, done.text
    with Session(setup.admin) as s:
        actual = s.get(AgentRun, scope.run_id)
        assert actual.reverted_at and s.get(Claim, claim).status == "reverted"
        assert s.get(PublicWebSnapshot, snapshot).status == "ok"
        manifest = s.get(Receipt, actual.revert_receipt_id).result["kept_public_snapshots"]
        assert [(m["receipt_id"], m["snapshot_id"]) for m in manifest] == [
            (str(receipt), str(snapshot))
        ]


def test_a_run_that_only_registered_snapshots_has_nothing_to_undo(setup):
    scope, _lineage, _kept = _knowledge_run(setup, snapshots=1, knowledge=False)
    refused = preview(setup, scope)
    assert refused.status_code == 409, refused.text
    assert "只登记了不可撤回的公开网页快照" in refused.text
    with Session(setup.admin) as s:
        assert s.get(AgentRun, scope.run_id).reverted_at is None


def test_undo_with_the_adopted_snapshot_candidate_of_the_run(setup):
    # The requester confirmed the run's snapshot candidate (T1); it is still the run's own.
    scope, lineage, kept = _knowledge_run(setup, snapshots=1, adopted=True)
    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    done = _commit(setup, candidate)
    assert done.status_code == 200, done.text
    with Session(setup.admin) as s:
        actual = s.get(AgentRun, scope.run_id)
        assert actual.reverted_at
        assert s.get(KnowledgeCurrent, (setup.tenant, lineage)).status == "withdrawn"
        manifest = s.get(Receipt, actual.revert_receipt_id).result["kept_public_snapshots"]
        assert [m["snapshot_id"] for m in manifest] == [str(kept[0][1])]


def _tampered(monkeypatch, change):
    original = run_revert.apply

    def apply(*args, **kwargs):
        subject, kind, visibility = original(*args, **kwargs)
        change(subject.action_result)
        return subject, kind, visibility

    monkeypatch.setattr(run_revert, "apply", apply)


def _refused_by_the_atom(setup, scope, lineage, done):
    assert done.status_code == 422, done.text
    assert "CONSTRAINT_VALIDATION_FAILED" in done.text
    with Session(setup.admin) as s:
        assert s.get(AgentRun, scope.run_id).reverted_at is None
        assert s.get(KnowledgeCurrent, (setup.tenant, lineage)).status == "active"


def _drop(result):
    result["kept_public_snapshots"].pop()


def _blank_reason(result):
    result["kept_public_snapshots"][0]["reason"] = "\t\n "


def _object_reason(result):
    result["kept_public_snapshots"][0]["reason"] = {}


def _not_a_list(result):
    result["kept_public_snapshots"] = {}


def _other_snapshot(result):
    result["kept_public_snapshots"][0]["snapshot_id"] = str(uuid4())


def _twice(result):
    result["kept_public_snapshots"][1] = dict(result["kept_public_snapshots"][0])


def _extra_key(result):
    result["kept_public_snapshots"][0]["deleted"] = True


@pytest.mark.parametrize(
    "change",
    [_drop, _blank_reason, _object_reason, _not_a_list, _other_snapshot, _twice, _extra_key],
)
def test_the_database_refuses_a_tampered_kept_list(setup, monkeypatch, change):
    scope, lineage, _kept = _knowledge_run(setup, snapshots=2)
    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    _tampered(monkeypatch, change)
    _refused_by_the_atom(setup, scope, lineage, _commit(setup, candidate))


def test_the_database_refuses_a_kept_list_on_a_run_without_snapshots(setup, monkeypatch):
    # A run with a claim always wakes the atom; it has no snapshot to keep.
    scope, _artifact, claim = history(setup)
    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    assert "kept_public_snapshots" not in candidate.json()["review"]
    forged = {
        "receipt_id": str(uuid4()), "snapshot_id": str(uuid4()),
        "reason_code": "immutable_public_snapshot", "reason": run_revert.KEPT_SNAPSHOT_REASON,
    }
    _tampered(monkeypatch, lambda result: result.update(kept_public_snapshots=[forged]))
    done = _commit(setup, candidate)
    assert done.status_code == 422, done.text
    assert "CONSTRAINT_VALIDATION_FAILED" in done.text
    with Session(setup.admin) as s:
        assert s.get(AgentRun, scope.run_id).reverted_at is None
        assert s.get(Claim, claim).status == "active"


def test_a_kept_private_snapshot_neither_shadows_nor_blocks_a_new_read_of_its_url(setup):
    # agy design review A: a private-proposal run's snapshot (visibility private) stays after
    # the undo; reading the same URL later must see only what ``research.read`` may serve.
    from types import SimpleNamespace

    from pdos_next.agent.subtasks.registered_snapshot_reads import servable_snapshots

    scope, _lineage, ((_r1, kept), (_r2, shared)) = _knowledge_run(setup, snapshots=2)
    url = f"https://maker.example/{kept}"
    with tenant_session(
        setup.admin, setup.tenant, actor_id=setup.human, requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.execute(
            text("UPDATE public_web_snapshots SET visibility='private' WHERE id=:id"), {"id": kept}
        )
    reader = SimpleNamespace(tenant_id=setup.tenant, category_id=setup.category)
    with Session(setup.admin) as s:
        # Only the private copy has this URL: a fresh read, not SOURCE_UNAVAILABLE.
        assert s.scalars(servable_snapshots(reader, url)).all() == []
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.execute(
            text("UPDATE public_web_snapshots SET url=:url, final_url=:url WHERE id=:id"),
            {"url": url, "id": shared},
        )
        # With a category copy too: that one, not VERSION_CONFLICT.
        assert [row.id for row in s.scalars(servable_snapshots(reader, url))] == [shared]
        s.execute(
            text("UPDATE public_web_snapshots SET status='failed' WHERE id=:id"), {"id": shared}
        )
        # An unusable category copy is not served either: a fresh read.
        assert s.scalars(servable_snapshots(reader, url)).all() == []
        s.rollback()


def test_a_forged_adoption_without_its_confirmation_is_not_the_run_s_own(setup):
    _scope, _lineage, _kept = _knowledge_run(setup, snapshots=1, adopted=True, proven=False)
    refused = preview(setup, _scope)
    assert refused.status_code == 403, refused.text
    with Session(setup.admin) as s:
        assert s.get(AgentRun, _scope.run_id).reverted_at is None


def test_a_consumed_claim_still_blocks_the_undo_of_a_run_with_a_snapshot(setup):
    scope, _artifact, claim = history(setup)
    _snapshot(setup, scope.run_id, product_id=setup.product)
    with Session(setup.admin) as s, s.begin():
        s.add(Consumption(
            tenant_id=setup.tenant, category_id=setup.category, product_id=setup.product,
            claim_id=claim, consumer_type="synthetic_next_step", consumer_id=uuid4(),
        ))
    denied = preview(setup, scope)
    assert denied.status_code == 409, denied.text
    with Session(setup.admin) as s:
        assert s.get(Claim, claim).status == "active"
        assert s.get(AgentRun, scope.run_id).reverted_at is None


def test_the_database_refuses_a_snapshot_only_undo_the_app_let_through(setup, monkeypatch):
    scope, _lineage, _kept = _knowledge_run(setup, snapshots=1, knowledge=False)
    monkeypatch.setattr(run_revert, "only_kept", lambda *_: False)
    refused = preview(setup, scope)
    # ``revert_originals_consumed`` (s0_1029) refuses it on its own.
    assert refused.status_code == 409, refused.text
    assert "已有后续消费" in refused.text


def test_a_private_proposal_run_is_undone_and_its_private_snapshot_kept(setup):
    scope, lineage, ((_receipt, snapshot),) = _knowledge_run(setup, snapshots=1)
    with tenant_session(
        setup.admin, setup.tenant, actor_id=setup.human, requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.execute(
            text("UPDATE public_web_snapshots SET visibility='private' WHERE id=:id"),
            {"id": snapshot},
        )
    candidate = preview(setup, scope)
    assert candidate.status_code == 200, candidate.text
    done = _commit(setup, candidate)
    assert done.status_code == 200, done.text
    with Session(setup.admin) as s:
        assert s.get(KnowledgeCurrent, (setup.tenant, lineage)).status == "withdrawn"
        kept = s.get(PublicWebSnapshot, snapshot)
        assert (kept.visibility, kept.status) == ("private", "ok")
