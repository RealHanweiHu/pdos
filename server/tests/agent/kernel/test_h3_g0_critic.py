"""D793 (P219): Independent Critic G0 pilot & 20-case seeded-defect evaluation tests."""

from pathlib import Path

import pytest

from pdos_next.agent.subtasks.critic_eval import (
    PROMOTION_MAX_FP_PER_PACKAGE,
    PROMOTION_MIN_RECALL,
    evaluate_g0_critic,
    load_g0_eval_cases,
)
from pdos_next.agent.subtasks.critic_profile import (
    G0IndependentCritic,
    G0PacketItem,
    G0PrecheckResult,
    G0ReviewPacket,
    attach_critic_advisory,
    build_clean_critic_messages,
    deterministic_offline_critic_runner,
    run_deterministic_g0_precheck,
    verify_critic_findings,
)
from pdos_next.errors import DomainError

CASES_PATH = (
    Path(__file__).resolve().parents[4]
    / "docs"
    / "evaluations"
    / "d793-g0-critic-v0"
    / "cases.jsonl"
)


def _sample_packet() -> G0ReviewPacket:
    return G0ReviewPacket(
        proposal_id="prop-1",
        proposal_title="测试提案",
        category_name="智能音频",
        precheck=G0PrecheckResult(
            executed=True,
            passed=True,
            missing_fields=[],
            covered_keys=["missing:commercial_summary"],
        ),
        items=[
            G0PacketItem(
                ref_id="sec-tech",
                kind="proposal_section",
                title="技术结论",
                content="整机支持 60C 满载播放。",
                numeric_facts={"metric": "temp_c", "value": 60},
            ),
            G0PacketItem(
                ref_id="ev-1",
                kind="evidence_claim",
                title="热评估实测",
                content="热评估上限 45C。",
                numeric_facts={"metric": "temp_c", "value": 45, "conflict_rule": "prop_gt_ev"},
            ),
        ],
    )


def test_critic_enforces_clean_context_and_reasoning_readonly_profile():
    packet = _sample_packet()
    with pytest.raises(DomainError) as refused:
        build_clean_critic_messages(packet, extra_context={"drafting_chat": ["please approve"]})
    assert refused.value.code == "FORBIDDEN_SCOPE"

    captured_meta = {}

    def spy_runner(_messages, meta):
        captured_meta.update(meta)
        return {"findings": []}

    critic = G0IndependentCritic(spy_runner)
    report = critic.review(packet)
    assert captured_meta["profile"] == "critic"
    assert captured_meta["tier"] == "reasoning"
    assert captured_meta["write_tools_allowed"] is False
    assert captured_meta["tool_calls_budget"] == 0
    assert report.advisory_only is True
    assert report.blocks_human_signoff is False
    assert report.clean_context_verified is True

    attached = attach_critic_advisory({"proposal_id": "prop-1", "status": "ready"}, report)
    assert attached["critic_blocks_signoff"] is False
    assert attached["critic_advisory"]["advisory_only"] is True


def test_critic_host_verifier_drops_hallucinated_citations_and_precheck_duplicates():
    packet = _sample_packet()
    raw = [
        # Valid cited contradiction -> kept
        {
            "finding_id": "F-1",
            "category": "evidence_contradiction",
            "severity": "high",
            "summary": "60C 与实测 45C 矛盾",
            "citations": [{"ref_id": "ev-1", "excerpt": "45C"}],
            "suggested_question": "以哪个温度为准？",
        },
        # Hallucinated ref_id -> dropped!
        {
            "finding_id": "F-2",
            "category": "omitted_condition",
            "severity": "medium",
            "summary": "伪造引用",
            "citations": [{"ref_id": "nonexistent-ref", "excerpt": "fake"}],
            "suggested_question": "?",
        },
        # Empty citations -> dropped!
        {
            "finding_id": "F-3",
            "category": "omitted_condition",
            "severity": "low",
            "summary": "无引用意见",
            "citations": [],
            "suggested_question": "?",
        },
        # Already covered by D682 precheck -> deduplicated!
        {
            "finding_id": "F-4",
            "category": "omitted_condition",
            "severity": "low",
            "summary": "重复预检缺项",
            "citations": [{"ref_id": "sec-tech", "excerpt": "技术结论"}],
            "suggested_question": "?",
            "precheck_key": "missing:commercial_summary",
        },
    ]
    report = verify_critic_findings(packet, raw)
    assert [f.finding_id for f in report.findings] == ["F-1"]
    assert report.dropped_uncited_count == 2
    assert report.deduplicated_precheck_count == 1
    assert report.blocks_human_signoff is False


def test_deterministic_g0_precheck_runs_zero_llm_structural_check():
    pre = run_deterministic_g0_precheck({"items": [{"ref_id": "technical_summary"}]})
    assert pre.executed is True
    assert pre.passed is False
    assert set(pre.missing_fields) == {"commercial_summary", "cost_and_schedule"}


def test_twenty_case_g0_eval_dataset_and_promotion_gate_thresholds():
    cases = load_g0_eval_cases(CASES_PATH)
    assert len(cases) == 20
    clean_cases = [c for c in cases if not c.seeded_defects]
    seeded_cases = [c for c in cases if c.seeded_defects]
    assert len(clean_cases) == 4
    assert len(seeded_cases) == 16
    categories = {d.category for c in cases for d in c.seeded_defects}
    assert categories == {
        "evidence_contradiction",
        "cross_doc_inconsistency",
        "omitted_condition",
    }

    # 1. Deterministic offline baseline clears the harness contract cleanly (0 LLM calls).
    critic = G0IndependentCritic(deterministic_offline_critic_runner)
    summary = evaluate_g0_critic(cases, critic)
    assert summary["case_count"] == 20
    assert summary["recall"] >= PROMOTION_MIN_RECALL
    assert summary["false_positives_per_package"] <= PROMOTION_MAX_FP_PER_PACKAGE
    assert summary["total_dropped_uncited"] == 0
    assert summary["promotion_gate_passed"] is True

    # 2. A weak critic with 0% recall fails promotion gate.
    empty_critic = G0IndependentCritic(lambda _m, _meta: {"findings": []})
    weak = evaluate_g0_critic(cases, empty_critic)
    assert weak["recall"] == 0.0
    assert weak["promotion_gate_passed"] is False

    # 3. A noisy critic (3 FP/package) fails promotion gate even at 100% recall.
    def noisy_runner(messages, meta):
        base = deterministic_offline_critic_runner(messages, meta)["findings"]
        import json

        first_ref = json.loads(messages[-1]["content"])["items"][0]["ref_id"]
        noise = [
            {
                "finding_id": f"FP-{i}",
                "category": "omitted_condition",
                "severity": "low",
                "summary": f"过度挑刺 {i}",
                "citations": [{"ref_id": first_ref, "excerpt": "noise"}],
                "suggested_question": "?",
            }
            for i in range(3)
        ]
        return {"findings": base + noise}

    noisy = evaluate_g0_critic(cases, G0IndependentCritic(noisy_runner))
    assert noisy["false_positives_per_package"] > PROMOTION_MAX_FP_PER_PACKAGE
    assert noisy["promotion_gate_passed"] is False
