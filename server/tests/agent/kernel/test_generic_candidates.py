"""D712 / D714: generic durable candidates, protocol guards, and delivery ratchet (no DB)."""

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest

from pdos_next.agent.domain_bindings import domain_candidates, generic_candidates, intake_candidates
from pdos_next.agent.domain_bindings.tools import PREPARE_ONLY, default_registry
from pdos_next.agent.kernel.bindings import SkillBinding, WriteSource, execution_key
from pdos_next.core.command_handlers import (
    PHASED_MATERIAL_OPERATIONS,
    handler,
    tier_of,
)
from pdos_next.core.contracts import PAYLOADS, Command
from pdos_next.core.models import Receipt, RequestKey
from pdos_next.core.service import MINIMAL_CURRENT_OPERATIONS, Context, digest
from pdos_next.domain.categories.preproject.models import PreparedCandidate
from pdos_next.domain.categories.preproject.provenance import CONTENT_OPERATIONS
from pdos_next.errors import DomainError

ADMIN_PREFIXES = ("ai.", "embedding.", "mcp.", "model.")
DEDICATED_CANDIDATES = (
    set(CONTENT_OPERATIONS)
    | {
        "proposal.g0.submit",
        "work.status_update.create",
        "category.create",
        "evidence.claim.record",
        "research.snapshot.register",
        "verification.preparation.record",
        "work.task.create",
        "work.plan.apply",
    }
    | set(intake_candidates.OPERATIONS)
)


def _sample_world(*, operation="evidence.claim.withdraw", confirmation_token=None,
                  cancel_epoch=0, run_state="completed", reverted_at=None):
    tenant, cat, owner_id, writer_id, session_id, run_id, model_id, load_id = [
        uuid4() for _ in range(8)
    ]
    claim_id = uuid4()
    intent_key = execution_key(run_id, model_id, 0)
    cmd_id = uuid5(NAMESPACE_URL, intent_key)
    arguments = {
        "claim_id": str(claim_id),
        "expected_version": 1,
        "reason": "来源数据已作废，撤回原事实。",
    }
    payload = {
        **arguments,
        **({"confirmation_token": confirmation_token} if confirmation_token else {}),
    }
    cmd = Command(
        command_id=cmd_id,
        idempotency_key=intent_key,
        category_id=cat,
        product_id=None,
        operation=operation,
        expected_revision=1,
        source_read_set=[],
        payload=payload,
    )
    skill = SkillBinding(
        key="proposal_drafting",
        version="0.2.0",
        digest="c" * 64,
        load_event_id=load_id,
    )
    source = WriteSource(skill=skill, model_call_id=model_id, response_index=0)
    model_binding = {
        "kind": "model",
        "isolation": "main",
        "model_version": "synthetic/v1",
        "model_route_digest": "a" * 64,
        "prompt_digest": "b" * 64,
        "tool_definitions_digest": "d" * 64,
        "cancel_epoch": cancel_epoch,
        "loaded_skills": [skill.model_dump(mode="json")],
    }
    model_call = NS(
        id=model_id,
        tenant_id=tenant,
        run_id=run_id,
        tool="model",
        state="completed",
        error_code=None,
        execution_binding=model_binding,
        result={"calls": [{"name": operation, "arguments": arguments}]},
    )
    load_event = NS(
        id=load_id,
        tenant_id=tenant,
        run_id=run_id,
        body={
            "type": "skill_loaded",
            "key": skill.key,
            "version": skill.version,
            "digest": skill.digest,
            "isolation": "main",
        },
    )
    run = NS(
        id=run_id,
        tenant_id=tenant,
        requester_id=owner_id,
        writer_id=writer_id,
        session_id=session_id,
        category_id=cat,
        product_id=None,
        proposal_id=None,
        project_id=None,
        cancel_epoch=cancel_epoch,
        private_context=False,
        data_categories=["internal"],
        customer_identities=[],
        versions={},
        trigger="conversation",
        state=run_state,
        reverted_at=reverted_at,
    )
    body = {
        "type": "domain_candidate",
        "kind": generic_candidates.KIND,
        "version": 1,
        "intent_key": intent_key,
        "cancel_epoch": cancel_epoch,
        "command": cmd.model_dump(mode="json"),
        "arguments": deepcopy(arguments),
        "source": source.model_dump(mode="json"),
        "model_binding_digest": digest(model_binding),
        "label": generic_candidates.OPERATION_LABELS[operation],
        "title": "来源数据已作废，撤回原事实。",
    }
    event_id = generic_candidates._event_id(cmd.command_id)
    event = NS(
        id=event_id,
        tenant_id=tenant,
        run_id=run_id,
        sequence=5,
        body={**body, "digest": digest(body)},
    )
    ctx = Context(tenant, owner_id, owner_id, category_id=cat)
    objects = {
        (AgentToolCall, model_id): model_call,
        (AgentEvent, load_id): load_event,
        (AgentEvent, event_id): event,
        (AgentRun, run_id): run,
    }
    return NS(
        ctx=ctx, run=run, cmd=cmd, event=event, model_call=model_call,
        load_event=load_event, objects=objects,
    )


def _session(world, *, keys=(), receipts=()):
    def get(cls, ident, **_kwargs):
        return world.objects.get((cls, ident))

    def scalars(query):
        entity = query.column_descriptions[0]["entity"]
        if entity is PreparedCandidate:
            return []
        if entity is RequestKey:
            return list(keys)
        if entity is Receipt:
            return list(receipts)
        return []

    return NS(get=get, scalars=scalars, scalar=lambda *_: None)


# Need ORM models for _session lookup keys
from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall  # noqa: E402


def test_every_generic_operation_is_preview_self_sufficient_and_non_t2():
    import inspect

    registry = default_registry()
    for op in sorted(generic_candidates.OPERATIONS):
        mod = handler(op)
        tier = tier_of(op)
        spec = registry.get(op)
        assert mod is not None, op
        assert op not in PREPARE_ONLY, op
        assert "confirmation_token" in PAYLOADS[op].model_fields, op
        assert tier == "T1" or (tier == "T0" and hasattr(mod, "supports_confirmation")), op
        assert spec.kind == "write" and spec.tier in {"T0", "T1"} and not spec.prepare_only, op
        assert generic_candidates.OPERATION_LABELS[op].strip(), op
        mode = generic_candidates.NORMALIZED_OPERATIONS.get(op)
        if op in MINIMAL_CURRENT_OPERATIONS or op in PHASED_MATERIAL_OPERATIONS:
            # Previewed through the module's prepared phase, as preview_command does.
            assert hasattr(mod, "prepare_preview") and hasattr(mod, "preview_prepared"), op
        else:
            assert hasattr(mod, "validate") and hasattr(mod, "preview_view"), op
        if mode in {"payload", "reads", "command"}:
            assert list(inspect.signature(mod.inputs).parameters)[-1] == "command", op
        elif mode == "verification_request":
            params = list(inspect.signature(mod.inputs).parameters)
            assert params[:5] == ["s", "ctx", "product_id", "request_id", "revision"], op
        else:
            assert mode is None, op


def test_batch2_normalized_operations_are_all_generic():
    assert set(generic_candidates.NORMALIZED_OPERATIONS) <= generic_candidates.OPERATIONS
    assert set(generic_candidates.NORMALIZED_OPERATIONS.values()) <= {
        "payload",
        "reads",
        "command",
        "verification_request",
    }


def test_d712_candidate_delivery_ratchet_only_decreases():
    """D712 / D714: adding a business T0/T1 write command without candidate delivery fails."""
    business_writes = sorted(
        op
        for op in (set(PAYLOADS) | {"category.create"})
        if op not in PREPARE_ONLY
        and not op.startswith(ADMIN_PREFIXES)
        and (op == "category.create" or tier_of(op) in {"T0", "T1"})
    )
    uncovered = [
        op
        for op in business_writes
        if op not in DEDICATED_CANDIDATES and op not in generic_candidates.OPERATIONS
        and op not in generic_candidates.RETIRED
    ]
    assert len(uncovered) <= generic_candidates.PENDING_CANDIDATE_LIMIT, (
        f"{len(uncovered)} business T0/T1 commands lack durable candidate delivery "
        f"(cap {generic_candidates.PENDING_CANDIDATE_LIMIT}): {uncovered}"
    )


def test_generic_candidate_projects_pending_adopted_cancelled_and_rejects_tampering(monkeypatch):
    world = _sample_world()
    monkeypatch.setattr(domain_candidates, "require_access", lambda *_: None)
    session = _session(world)

    # 1. Pending with server-supplied label and title
    [pending] = domain_candidates.project_rows(session, world.ctx, world.run, [world.event])
    assert pending["state"] == "pending"
    assert pending["kind"] == "generic"
    assert pending["operation"] == "evidence.claim.withdraw"
    assert pending["command"] == world.cmd.model_dump(mode="json")
    assert pending["summary"] == {
        "label": "撤回来源事实",
        "title": "来源数据已作废，撤回原事实。",
    }

    # 2. Adopted resolves by RequestKey -> Receipt
    rid, sid = uuid4(), uuid4()
    key_row = NS(key=world.cmd.idempotency_key, receipt_id=rid)
    receipt_row = NS(
        id=rid,
        tenant_id=world.run.tenant_id,
        actor_id=world.ctx.actor_id,
        requester_id=world.ctx.requester_id,
        category_id=world.run.category_id,
        product_id=None,
        command_id=world.cmd.command_id,
        operation="evidence.claim.withdraw",
        subject_type="claim",
        subject_id=sid,
        subject_revision=2,
        created_at=datetime(2026, 11, 24, tzinfo=UTC),
        agent_run_id=None,
        result={"id": str(sid), "revision": 2, "status": "withdrawn"},
    )
    adopted_session = _session(world, keys=[key_row], receipts=[receipt_row])
    [adopted] = domain_candidates.project_rows(adopted_session, world.ctx, world.run, [world.event])
    assert adopted["state"] == "adopted"
    assert adopted["command"] is None
    assert adopted["receipt"]["id"] == str(rid)

    # 3. Mismatched receipt never becomes a fresh write opportunity
    bad_receipt = NS(**{**receipt_row.__dict__, "command_id": uuid4()})
    bad_session = _session(world, keys=[key_row], receipts=[bad_receipt])
    [hidden] = domain_candidates.project_rows(bad_session, world.ctx, world.run, [world.event])
    assert hidden["state"] == "unavailable" and hidden["command"] is None

    # 4. Tampered event body fails digest check -> unavailable
    tampered = deepcopy(world.event)
    tampered.body["command"]["payload"]["reason"] = "被篡改的理由"
    [rejected] = domain_candidates.project_rows(session, world.ctx, world.run, [tampered])
    assert rejected["state"] == "unavailable" and rejected["command"] is None

    # 5. Cancelled run marks candidate cancelled
    cancelled_run = NS(**{**world.run.__dict__, "state": "cancelled"})
    [cancelled] = domain_candidates.project_rows(session, world.ctx, cancelled_run, [world.event])
    assert cancelled["state"] == "cancelled" and cancelled["command"] is None


def test_generic_check_command_enforces_binding_and_ignores_manual_commands():
    world = _sample_world()
    session = _session(world)

    # Matching confirmed command passes (token ignored in comparison)
    confirmed_cmd = world.cmd.model_copy(
        update={"payload": {**world.cmd.payload, "confirmation_token": "t" * 24}}
    )
    generic_candidates.check_command(session, world.ctx, confirmed_cmd)

    # Manual human command (non-agent idempotency_key) does not even query AgentEvent
    manual_cmd = world.cmd.model_copy(update={"idempotency_key": str(uuid4())})
    generic_candidates.check_command(NS(), world.ctx, manual_cmd)

    # Altered payload fails closed
    altered = confirmed_cmd.model_copy(
        update={"payload": {**confirmed_cmd.payload, "reason": "篡改原因"}}
    )
    with pytest.raises(DomainError) as changed_err:
        generic_candidates.check_command(session, world.ctx, altered)
    assert changed_err.value.code == "FORBIDDEN_SCOPE"

    # Cancelled run fails with CANCELLED_RUN
    world.run.state = "cancelled"
    with pytest.raises(DomainError) as cancel_err:
        generic_candidates.check_command(session, world.ctx, confirmed_cmd)
    assert cancel_err.value.code == "CANCELLED_RUN"


def test_unverified_intent_keeps_prior_behavior_without_recording():
    world = _sample_world(run_state="running")
    spec = default_registry().get("evidence.claim.withdraw")
    # Synthetic non-agent intent_key returns None instead of recording an unverified candidate
    owner = NS(catalog=None, registry=default_registry(), route=lambda *_: None, engine=None)
    session = NS(scalar=lambda *_: world.run)
    from pdos_next.agent.domain_bindings.execution import scope_for_run

    assert (
        generic_candidates.record(
            owner, session, scope_for_run(world.run), spec, world.cmd, world.cmd.payload,
            "synthetic-non-agent-key",
        )
        is None
    )
