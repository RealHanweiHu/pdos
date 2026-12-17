"""P144 / D480: work.status_update.create durable candidate projection & adoption."""

from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace as NS
from uuid import uuid4, uuid5

from pdos_next.agent.domain_bindings import domain_candidates as candidates
from pdos_next.core.contracts import Command
from pdos_next.core.models import Receipt, RequestKey
from pdos_next.core.service import Context
from pdos_next.domain.categories.preproject.models import PreparedCandidate


def _status_event(run, *, project_id=None, confirmation_token=None):
    cid = uuid4()
    art_id = uuid4()
    intent_key = f"agent:{run.id}:model:{uuid4()}:0"
    cmd = Command(
        command_id=cid,
        idempotency_key=intent_key,
        category_id=run.category_id,
        product_id=run.product_id,
        operation="work.status_update.create",
        expected_revision=2,
        source_read_set=[{"artifact_id": art_id, "expected_revision": 1}],
        payload={
            "project_id": str(project_id or run.project_id),
            "sources": [
                {
                    "kind": "artifact",
                    "id": str(art_id),
                    "revision": 1,
                    "position": "line:1;quote_sha256:" + sha256(b"evt ok").hexdigest(),
                }
            ],
            "reason": "汇总本周进展",
            "fact_summary": "EVT 主板首轮上电通过，结构件打样推进中",
            "next_steps": "下周完成高低温摸底",
            "task_refs": [],
            **({"confirmation_token": confirmation_token} if confirmation_token else {}),
        },
    )
    eid = uuid5(cid, candidates.STATUS_OP)
    return NS(
        id=eid,
        tenant_id=run.tenant_id,
        run_id=run.id,
        sequence=1,
        body={
            "type": "domain_candidate",
            "kind": candidates.STATUS_KIND,
            "intent_key": intent_key,
            "cancel_epoch": run.cancel_epoch,
            "command": cmd.model_dump(mode="json"),
        },
    ), cmd


def test_status_bound_validates_project_scope_and_rejects_preconfirmed():
    run = NS(
        id=uuid4(),
        tenant_id=uuid4(),
        category_id=uuid4(),
        product_id=uuid4(),
        project_id=uuid4(),
        requester_id=uuid4(),
        cancel_epoch=0,
    )
    ev, cmd = _status_event(run)
    assert candidates._status_bound(ev, run) == cmd

    wrong_ev, _ = _status_event(run, project_id=uuid4())
    assert candidates._status_bound(wrong_ev, run) is None

    tok_ev, _ = _status_event(run, confirmation_token="t" * 24)
    assert candidates._status_bound(tok_ev, run) is None


def test_project_rows_projects_pending_and_adopted_status_update(monkeypatch):
    # No later run prepared the same report (test_superseding_pg.py covers that case).
    monkeypatch.setattr(
        "pdos_next.agent.domain_bindings.superseding.newest", lambda session, ctx, pairs: {}
    )
    tenant, cat, prod, proj, owner = [uuid4() for _ in range(5)]
    run = NS(
        id=uuid4(),
        tenant_id=tenant,
        category_id=cat,
        product_id=prod,
        project_id=proj,
        proposal_id=None,
        requester_id=owner,
        state="completed",
        reverted_at=None,
        cancel_epoch=0,
    )
    ctx = Context(tenant, owner, owner, category_id=cat)
    ev, cmd = _status_event(run)
    keys_list: list = []
    receipts_list: list = []

    def scalars(query):
        entity = query.column_descriptions[0]["entity"]
        if entity is PreparedCandidate:
            return []
        if entity is RequestKey:
            return keys_list
        if entity is Receipt:
            return receipts_list
        return []

    session = NS(scalars=scalars, get=lambda *_: None)
    monkeypatch.setattr(candidates, "require_access", lambda *_: None)
    monkeypatch.setattr(candidates, "source_for", lambda *_: NS(id=uuid4()))
    monkeypatch.setattr(
        "pdos_next.agent.domain_bindings.project_scope.require_project",
        lambda *_: NS(id=proj, owner_id=owner),
    )

    pending = candidates.project_rows(session, ctx, run, [ev])
    assert len(pending) == 1
    assert pending[0]["state"] == "pending"
    assert pending[0]["kind"] == "status_update"
    assert pending[0]["summary"] == {"title": "EVT 主板首轮上电通过，结构件打样推进中"}

    rid, sid = uuid4(), uuid4()
    keys_list.append(NS(key=cmd.idempotency_key, receipt_id=rid))
    receipts_list.append(
        NS(
            id=rid,
            actor_id=owner,
            requester_id=owner,
            category_id=cat,
            product_id=prod,
            operation="work.status_update.create",
            subject_type="project_status_update",
            subject_id=sid,
            subject_revision=1,
            created_at=datetime(2026, 11, 22, tzinfo=UTC),
            agent_run_id=None,
            result={"id": str(sid), "revision": 1, "status": "recorded", "project_id": str(proj)},
        )
    )
    adopted = candidates.project_rows(session, ctx, run, [ev])
    assert adopted[0]["state"] == "adopted"
    assert adopted[0]["receipt"]["id"] == str(rid)

    # Non-owner requester cannot see pending status update as actionable
    other = uuid4()
    other_run = NS(**{**run.__dict__, "requester_id": other})
    other_ctx = Context(tenant, other, other, category_id=cat)
    other_ev, _ = _status_event(other_run)
    keys_list.clear()
    receipts_list.clear()
    denied = candidates.project_rows(session, other_ctx, other_run, [other_ev])
    assert denied[0]["state"] == "unavailable"
