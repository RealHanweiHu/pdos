"""Wave H1c tests (P219 D785): Generic RefProjectionSpec registry & rfq_extraction >=30% drop."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.subtasks import extracted_claim
from pdos_next.agent.subtasks.ref_projections import (
    default_ref_projections,
    project_evidence_link_from_row,
    project_question_from_row,
)
from pdos_next.domain.categories.preproject.evidence_schemas import EvidenceLinkCreate
from pdos_next.domain.categories.preproject.schemas import QuestionCreate
from pdos_next.errors import DomainError


def test_d785_registry_unifies_all_ref_first_projections_and_tool_schemas():
    projections = default_ref_projections()
    assert {
        "rfq.claim_from_row",
        "rfq.spec_from_row",
        "rfq.link_from_row",
        "rfq.question_from_row",
        "research.knowledge_from_fanout",
        "progress.supply.commitment.record",
        "progress.work.external_wait.record",
        "progress.work.task.start",
        "progress.work.task.submit",
    } <= projections.ids

    # Candidate routing parity with P208 and P217.
    assert projections.candidate_argument_keys("supply.commitment.record") == {"extraction_ref"}
    assert projections.candidate_argument_keys("work.external_wait.record") == {"extraction_ref"}
    assert projections.candidate_argument_keys("category.knowledge.add") == {"research_ref"}
    assert projections.candidate_argument_keys("evidence.link.create") == frozenset()

    # Tool schemas advertise extraction_ref on rfq_extraction writes while keeping full shape valid.
    registry = default_registry()
    link_schema = registry.get("evidence.link.create").input_schema
    assert "extraction_ref" in link_schema["properties"]
    assert "evidence" not in link_schema.get("required", [])

    q_schema = registry.get("proposal.question.create").input_schema
    assert "extraction_ref" in q_schema["properties"]
    assert "question" not in q_schema.get("required", [])

    # rfq_extraction declares its 4 Ref-First projections in the skill contract.
    rfq = SkillCatalog().configuration("rfq_extraction")
    assert rfq.metadata["ref_projections"] == [
        "rfq.claim_from_row",
        "rfq.spec_from_row",
        "rfq.link_from_row",
        "rfq.question_from_row",
    ]


def test_d785_rfq_link_and_question_projections_verify_pinned_rows_and_produce_canonical_dtos(
    monkeypatch,
):
    call_id = uuid4()
    artifact_id = uuid4()
    target_id = uuid4()
    proposal_id = uuid4()
    owner_id = uuid4()

    settled_rows = [
        {
            "artifact_id": str(artifact_id),
            "revision": 3,
            "locator": "table:2:row:7",
            "quote": "Noise level must not exceed 75 dB(A) at 1 m under rated load.",
            "fields": {
                "kind": "functional",
                "statement": "噪声在额定负载 1 m 处不得超过 75 dB(A)",
                "missing": ["测量方法", "测点数量"],
            },
        }
    ]

    def fake_settled_row(_session, _run, cid, idx):
        assert cid == call_id and idx == 0
        return SimpleNamespace(id=call_id), settled_rows[0]

    monkeypatch.setattr(extracted_claim, "settled_row", fake_settled_row)
    run = SimpleNamespace(
        read_sources=[{"artifact_id": str(artifact_id), "expected_revision": 3}]
    )

    # 1. evidence.link.create Ref-First projection -> canonical EvidenceLinkCreate.
    link_args = {
        "extraction_ref": {"call_id": str(call_id), "row_index": 0},
        "target": {"type": "proposal_item", "id": str(target_id), "version": 1},
        "relation": "supports",
    }
    projected_link = project_evidence_link_from_row(None, run, link_args)
    assert "extraction_ref" not in projected_link
    validated_link = EvidenceLinkCreate.model_validate(projected_link)
    assert validated_link.evidence.type == "artifact"
    assert validated_link.evidence.id == artifact_id
    assert validated_link.evidence.version == 3
    assert validated_link.evidence.locator == "table:2:row:7"

    # Supplying both evidence and extraction_ref is rejected cleanly.
    with pytest.raises(DomainError) as both_err:
        project_evidence_link_from_row(
            None, run, {**link_args, "evidence": projected_link["evidence"]}
        )
    assert both_err.value.code == "VALIDATION_FAILED"

    # Unpinned artifact revision is refused.
    unpinned_run = SimpleNamespace(
        read_sources=[{"artifact_id": str(artifact_id), "expected_revision": 2}]
    )
    with pytest.raises(DomainError) as pin_err:
        project_evidence_link_from_row(None, unpinned_run, link_args)
    assert pin_err.value.code == "VALIDATION_FAILED"

    # 2. proposal.question.create Ref-First projection -> canonical QuestionCreate.
    q_args = {
        "proposal_id": str(proposal_id),
        "expected_revision": 2,
        "owner_id": str(owner_id),
        "due_date": "2026-12-15",
        "extraction_ref": {"call_id": str(call_id), "row_index": 0},
    }
    projected_q = project_question_from_row(None, run, q_args)
    assert "extraction_ref" not in projected_q
    validated_q = QuestionCreate.model_validate(projected_q)
    assert "table:2:row:7" in validated_q.question
    assert "测量方法" in validated_q.question and "测点数量" in validated_q.question


def test_d785_rfq_extraction_write_payload_tokens_drop_at_least_30_percent():
    """Gate D785 (P219 §4): rfq_extraction Ref-First write payloads reduce tokens >= 30%."""
    call_id = str(uuid4())
    artifact_id = str(uuid4())
    proposal_id = str(uuid4())
    param_id = str(uuid4())
    section_id = str(uuid4())
    owner_id = str(uuid4())

    quote_spec = (
        "Noise level: <= 75 dB(A) at 1 m, except during the first 3 s after start-up; "
        "measured in hemi-anechoic chamber under 60->80 psi inflation load."
    )
    quote_func = (
        "Unit shall automatically cut off power when preset target pressure is reached "
        "within +/- 1.5 psi tolerance, and retain last preset across power cycles."
    )

    handwritten_batch = [
        {
            "tool": "evidence.claim.record",
            "arguments": {
                "proposal_id": proposal_id,
                "nature": "extracted",
                "availability": "known",
                "vendor_claimed": False,
                "source": {
                    "kind": "artifact",
                    "id": artifact_id,
                    "version": 1,
                    "locator": "page:4:line:18",
                    "quote": quote_spec,
                },
                "content": {
                    "text": "噪声在 1 m 处不超过 75 dB(A)，启动前 3 s 除外",
                    "upper": "75",
                    "unit": "dB(A)",
                    "condition_note": "at 1 m in hemi-anechoic chamber under 60->80 psi load",
                    "modality": "must",
                    "exceptions": [
                        {
                            "text": "except during the first 3 s after start-up",
                            "applies_to": "启动前 3 s",
                        }
                    ],
                },
            },
        },
        {
            "tool": "proposal.item.patch",
            "arguments": {
                "proposal_id": proposal_id,
                "ops": [
                    {
                        "op": "upsert",
                        "kind": "spec",
                        "content": {
                            "parameter_id": param_id,
                            "parameter_version": 1,
                            "value_type": "number",
                            "upper": "75",
                            "unit": "dB(A)",
                            "condition_note": (
                                "at 1 m in hemi-anechoic chamber under 60->80 psi load"
                            ),
                            "modality": "must",
                            "exceptions": [
                                {
                                    "text": "except during the first 3 s after start-up",
                                    "applies_to": "启动前 3 s",
                                }
                            ],
                            "availability": "known",
                            "item_status": "ai_draft",
                            "reason": "缺测点与判据说明",
                        },
                        "source_refs": [
                            {
                                "type": "artifact",
                                "id": artifact_id,
                                "version": 1,
                                "locator": "page:4:line:18",
                                "quote": quote_spec,
                            }
                        ],
                    }
                ],
            },
        },
        {
            "tool": "evidence.link.create",
            "arguments": {
                "evidence": {
                    "type": "artifact",
                    "id": artifact_id,
                    "version": 1,
                    "locator": "page:5:line:9",
                },
                "target": {"type": "proposal_item", "id": section_id, "version": 2},
                "relation": "supports",
            },
        },
        {
            "tool": "proposal.question.create",
            "arguments": {
                "proposal_id": proposal_id,
                "expected_revision": 3,
                "owner_id": owner_id,
                "due_date": "2026-12-20",
                "question": (
                    f"请确认原件 page:5:line:9 要求：{quote_func}（缺：测量方法、低温工况验证判据）"
                ),
            },
        },
    ]

    ref_first_batch = [
        {
            "tool": "evidence.claim.record",
            "arguments": {
                "proposal_id": proposal_id,
                "extraction_ref": {"call_id": call_id, "row_index": 0},
            },
        },
        {
            "tool": "proposal.item.patch",
            "arguments": {
                "proposal_id": proposal_id,
                "ops": [
                    {
                        "op": "upsert",
                        "kind": "spec",
                        "extraction_ref": {"call_id": call_id, "row_index": 0},
                        "content": {
                            "parameter_id": param_id,
                            "parameter_version": 1,
                            "item_status": "ai_draft",
                            "reason": "缺测点与判据说明",
                        },
                    }
                ],
            },
        },
        {
            "tool": "evidence.link.create",
            "arguments": {
                "extraction_ref": {"call_id": call_id, "row_index": 1},
                "target": {"type": "proposal_item", "id": section_id, "version": 2},
                "relation": "supports",
            },
        },
        {
            "tool": "proposal.question.create",
            "arguments": {
                "proposal_id": proposal_id,
                "expected_revision": 3,
                "owner_id": owner_id,
                "due_date": "2026-12-20",
                "extraction_ref": {"call_id": call_id, "row_index": 1},
            },
        },
    ]

    full_tokens = estimate_tokens(json.dumps(handwritten_batch, ensure_ascii=False, sort_keys=True))
    ref_tokens = estimate_tokens(json.dumps(ref_first_batch, ensure_ascii=False, sort_keys=True))
    reduction = (full_tokens - ref_tokens) / full_tokens
    assert reduction >= 0.30, (
        f"Expected >=30% drop, got {reduction:.1%} ({full_tokens} -> {ref_tokens})"
    )
