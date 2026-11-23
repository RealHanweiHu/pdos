"""Tool disclosure and business results for the evidence-to-proposal path."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from pdos_next.agent.enterprise_search.assistant_schemas import EvidenceDraft
from pdos_next.agent.domain_bindings.proposal_tool_results import attach_actions, checked
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.domain.categories.preproject.schemas import ProposalCreate, Reference
from pdos_next.errors import DomainError


@pytest.mark.parametrize(
    ("name", "neighbour"),
    [
        ("skill.load", "下一轮"),
        ("assistant.search", "assistant.extract"),
        ("assistant.extract", "citation_ids"),
        ("proposal.create", "proposal.item.patch"),
        ("proposal.item.patch", "proposal.create"),
    ],
)
def test_disclosure_explains_the_next_choice_and_declares_failure(name, neighbour):
    spec = default_registry().get(name)
    assert neighbour in spec.description and "尚未登记" not in spec.description
    validator = Draft202012Validator(spec.output_schema)
    validator.validate({"error": DomainError("VALIDATION_FAILED", "字段无效").payload()})
    assert not validator.is_valid({}) and not validator.is_valid({"state": "completed"})
    if name.startswith("proposal."):
        assert {
            "confirmation_token",
            "candidate_digest",
            "prepared_by_run_id",
            "human_edits",
        }.isdisjoint(spec.input_schema["properties"])
        for seal in ("candidate_digest", "prepared_by_run_id", "human_edits", "confirmation_token"):
            with pytest.raises(DomainError) as denied:
                default_registry().authorize(
                    SimpleNamespace(category_id=1, proposal_id=2), name, {seal: None}, {}, None
                )
            assert denied.value.code == "FORBIDDEN_SCOPE"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        (
            "assistant.search",
            {"items": [], "returned": 0, "coverage": {"status": "current"}, "truncated": False},
        ),
        (
            "assistant.extract",
            {
                "rows": [],
                "row_count": 0,
                "partial": True,
                "coverage": [],
                "failures": [{"code": "source_changed", "citation_id": str(uuid4())}],
                "rejected": [],
            },
        ),
    ],
)
def test_empty_and_partial_returns_keep_identity_and_reject_inconsistent_counts(name, value):
    assert checked(name, value) is value
    key = "returned" if name == "assistant.search" else "row_count"
    with pytest.raises(DomainError) as failed:
        checked(name, {**value, key: 1})
    assert failed.value.detail["reason_key"] == "tool_result_contract"


def test_exact_quote_survives_extraction_and_fixed_reference_validation():
    quote = "  “12.50” kPa / A\\B\r\n第二行  "
    row = EvidenceDraft(citation_id=uuid4(), statement="原文", quote=quote)
    reference = Reference(type="artifact", id=uuid4(), version=2, quote=row.quote)
    assert reference.model_dump(mode="json")["quote"] == quote
    with pytest.raises(ValidationError):
        EvidenceDraft(citation_id=uuid4(), statement="无依据", quote="   ")


def test_derivative_requires_a_fixed_baseline_and_never_substitutes_one():
    args = {"entry_kind": "derivative", "title": "派生提案"}
    with pytest.raises(ValidationError):
        ProposalCreate.model_validate(args)
    args.update(baseline_product_id=str(uuid4()), baseline_definition_revision=7)
    parsed = ProposalCreate.model_validate(args).model_dump(mode="json")
    assert all(parsed[field] == value for field, value in args.items())


def test_candidate_and_receipt_reject_a_mismatched_operation_or_missing_revision():
    identity = str(uuid4())
    candidate = {
        "state": "candidate",
        "event_id": identity,
        "write_tier": "T1",
        "requires_human": True,
        "command": {
            "operation": "proposal.create",
            "command_id": identity,
            "idempotency_key": identity,
            "category_id": identity,
            "expected_revision": 1,
            "payload": {"title": "候选"},
        },
    }
    receipt = {
        "state": "committed",
        "id": identity,
        "operation": "proposal.item.patch",
        "subject_id": identity,
        "subject_revision": 2,
        "result": {},
    }
    for name, value in [("proposal.create", candidate), ("proposal.item.patch", receipt)]:
        Draft202012Validator(default_registry().get(name).output_schema).validate(value)
        assert checked(name, value) is value
    with pytest.raises(DomainError):
        checked("proposal.item.patch", candidate)
    with pytest.raises(DomainError):
        checked(
            "proposal.item.patch", {k: v for k, v in receipt.items() if k != "subject_revision"}
        )


def test_verified_actions_override_a_model_claim_and_leave_the_source_payload_intact():
    output = {
        "status": "completed",
        "summary": "提案已创建",
        "result": {"proposal_actions": [{"state": "committed"}]},
        "unfinished": [],
    }
    original = deepcopy(output)
    assert "proposal_actions" not in attach_actions(output, [])["result"]
    candidate = {
        "tool": "proposal.create",
        "tier": "T1",
        "value": {"state": "candidate", "event_id": str(uuid4()), "requires_human": True},
    }
    assert "等待本人确认" in attach_actions(output, [candidate])["summary"]
    receipt = {
        "tool": "proposal.item.patch",
        "tier": "T0",
        "value": {"operation": "proposal.item.patch", "id": str(uuid4())},
    }
    assert attach_actions(output, [receipt])["result"]["proposal_actions"] == [
        {
            "operation": receipt["tool"],
            "state": "committed",
            "receipt_id": receipt["value"]["id"],
        }
    ]
    missing = {**candidate, "value": {"error": {"code": "SOURCE_UNAVAILABLE"}}}
    assert attach_actions(output, [missing])["status"] == "partial"
    assert output == original
