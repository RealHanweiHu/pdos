"""D787 (P219): Pre-candidate dry-run repair hints, D681 budget bounds, and D712 T1 ratchet."""

from types import SimpleNamespace
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from pdos_next.agent.domain_bindings import generic_candidates
from pdos_next.agent.domain_bindings.tools import HUMAN_ONLY, PREPARE_ONLY
from pdos_next.agent.kernel.tool_failures import annotate
from pdos_next.core.contracts import PAYLOADS, Command
from pdos_next.errors import DomainError
from tests.agent.kernel.test_generic_candidates import (
    ADMIN_PREFIXES,
    DEDICATED_CANDIDATES,
    tier_of,
)


class _DummyPayload(BaseModel):
    title: str = Field(min_length=3)
    count: int = Field(ge=1)


def test_d712_t1_ratchet_reaches_5_with_zero_uncovered_t1_commands():
    # D996: the five derived computes moved to HUMAN_ONLY (19 -> 12); D998 seven creates (-> 5).
    assert generic_candidates.PENDING_CANDIDATE_LIMIT <= 5
    remaining_t1 = sorted(
        op
        for op in PAYLOADS
        if op not in PREPARE_ONLY and op not in HUMAN_ONLY
        and not op.startswith(ADMIN_PREFIXES)
        and tier_of(op) == "T1"
        and op not in DEDICATED_CANDIDATES
        and op not in generic_candidates.OPERATIONS
    )
    assert remaining_t1 == []


def test_dry_run_repair_error_produces_structured_hint_for_validation_and_domain_errors():
    try:
        _DummyPayload.model_validate({"title": "a", "count": 0})
    except ValidationError as exc:
        err = generic_candidates.dry_run_repair_error("test.run.plan", exc)
    else:
        raise AssertionError("Expected ValidationError")

    assert err.code == "VALIDATION_FAILED"
    hint = err.detail["repair_hint"]
    assert hint["stage"] == "dry_run_preview"
    assert hint["operation"] == "test.run.plan"
    assert hint["action"] == "fix_arguments"
    assert {f["path"] for f in hint["fields"]} == {"title", "count"}

    domain_err = generic_candidates.dry_run_repair_error(
        "change.order.prepare",
        DomainError("VERSION_CONFLICT", "修订号已过期。", 409),
    )
    assert domain_err.code == "VERSION_CONFLICT"
    assert domain_err.detail["repair_hint"] == {
        "stage": "dry_run_preview",
        "operation": "change.order.prepare",
        "error_code": "VERSION_CONFLICT",
        "reason": "VERSION_CONFLICT",
        "action": "reread",
    }


def test_repair_hint_surfaces_through_tool_failures_and_respects_d681_budget():
    err = generic_candidates.dry_run_repair_error(
        "field.feedback.locate",
        DomainError("VALIDATION_FAILED", "缺少批次编号。", 422, detail={"fields": ["lot_id"]}),
    )
    payload = {"error": err.payload()}

    first = annotate(payload, "field.feedback.locate", [])
    assert first["error"]["next_step"]["action"] == "fix_arguments"
    assert first["error"]["next_step"]["repair_hint"]["operation"] == "field.feedback.locate"

    # After 2 prior identical-kind failures, D681 budget forces stop and drops repair_hint.
    history = [
        {"tool": "field.feedback.locate", "value": payload},
        {"tool": "field.feedback.locate", "value": payload},
    ]
    third = annotate(payload, "field.feedback.locate", history)
    assert third["error"]["next_step"]["action"] == "stop"
    assert "repair_hint" not in third["error"]["next_step"]


def test_normalized_supports_command_and_verification_request_modes():
    cat, prod = uuid4(), uuid4()
    art_id = uuid4()
    cmd = Command(
        command_id=uuid4(),
        idempotency_key=str(uuid4()),
        category_id=cat,
        product_id=prod,
        operation="change.order.prepare",
        expected_revision=1,
        payload={"change_request_id": str(uuid4())},
    )
    updated_dump = {
        **cmd.model_dump(mode="json"),
        "source_read_set": [{"artifact_id": str(art_id), "expected_revision": 2}],
    }
    mod = SimpleNamespace(inputs=lambda s, ctx, pid, c: {"command": updated_dump, "review": {}})
    normalized = generic_candidates._normalized(None, None, mod, cmd)
    assert len(normalized.source_read_set) == 1
    assert normalized.source_read_set[0].artifact_id == art_id

    req_id, sample_id, item_id = uuid4(), uuid4(), uuid4()
    vcmd = Command(
        command_id=uuid4(),
        idempotency_key=str(uuid4()),
        category_id=cat,
        product_id=prod,
        operation="verification.actual_method.prepare",
        expected_revision=1,
        payload={
            "request_id": str(req_id),
            "expected_request_revision": 3,
            "sources": [],
            "reason": "prepare actual method",
            "assessments": [
                {
                    "sample": {
                        "id": str(sample_id),
                        "revision": 1,
                        "build_id": str(uuid4()),
                        "actual_configuration": {"id": str(uuid4()), "revision": 1},
                    },
                    "item_id": str(item_id),
                    "expected_assessment_revision": 1,
                    "status": "unknown",
                    "reason": "method pending check",
                }
            ],
        },
    )
    seen = {}

    def fake_v_inputs(s, ctx, pid, request_id, revision, sample_refs=()):
        seen["args"] = (pid, request_id, revision, len(sample_refs))
        return {"required_source_read_set": [{"artifact_id": str(art_id), "expected_revision": 4}]}

    vnorm = generic_candidates._normalized(
        None, None, SimpleNamespace(inputs=fake_v_inputs), vcmd
    )
    assert seen["args"] == (prod, req_id, 3, 1)
    assert vnorm.source_read_set[0].expected_revision == 4
