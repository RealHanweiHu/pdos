"""D793 (P219): 20-case G0 seeded-defect evaluation harness & promotion gate scorer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import Field

from pdos_next.core.schema_base import StrictModel

from .critic_profile import CriticCategory, CriticReport, G0IndependentCritic, G0ReviewPacket

PROMOTION_MIN_RECALL = 0.70
PROMOTION_MAX_FP_PER_PACKAGE = 2.0


class SeededDefect(StrictModel):
    defect_id: str = Field(min_length=1, max_length=64)
    category: CriticCategory
    required_ref_ids: list[str] = Field(min_length=1)
    description: str = Field(min_length=1, max_length=500)


class G0CriticEvalCase(StrictModel):
    case_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=240)
    packet: G0ReviewPacket
    seeded_defects: list[SeededDefect] = Field(default_factory=list)


def load_g0_eval_cases(path: Path | str) -> list[G0CriticEvalCase]:
    file_path = Path(path)
    cases: list[G0CriticEvalCase] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(file_path.read_text().splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        data = json.loads(line)
        case = G0CriticEvalCase.model_validate(data)
        if case.case_id in seen_ids:
            raise ValueError(f"Duplicate case_id {case.case_id} at line {line_no}")
        valid_refs = case.packet.valid_ref_ids
        for defect in case.seeded_defects:
            missing = set(defect.required_ref_ids) - valid_refs
            if missing:
                raise ValueError(
                    f"Case {case.case_id} defect {defect.defect_id} "
                    f"cites unknown refs: {sorted(missing)}"
                )
        seen_ids.add(case.case_id)
        cases.append(case)
    return cases


def score_case(case: G0CriticEvalCase, report: CriticReport) -> dict[str, Any]:
    """Match verified findings against seeded defects; unmatched findings are false positives."""
    matched_defects: set[str] = set()
    matched_finding_ids: set[str] = set()

    for defect in case.seeded_defects:
        req = set(defect.required_ref_ids)
        for finding in report.findings:
            if finding.finding_id in matched_finding_ids:
                continue
            cited = {c.ref_id for c in finding.citations}
            if finding.category == defect.category and (req <= cited or bool(req & cited)):
                matched_defects.add(defect.defect_id)
                matched_finding_ids.add(finding.finding_id)
                break

    false_positives = [
        f.finding_id for f in report.findings if f.finding_id not in matched_finding_ids
    ]
    return {
        "case_id": case.case_id,
        "seeded_count": len(case.seeded_defects),
        "detected_count": len(matched_defects),
        "detected_defect_ids": sorted(matched_defects),
        "missed_defect_ids": sorted(
            d.defect_id for d in case.seeded_defects if d.defect_id not in matched_defects
        ),
        "false_positive_count": len(false_positives),
        "false_positive_finding_ids": false_positives,
        "dropped_uncited_count": report.dropped_uncited_count,
        "finding_summaries": [
            {
                "id": f.finding_id,
                "category": f.category,
                "severity": f.severity,
                "refs": [c.ref_id for c in f.citations],
                "summary": f.summary[:160],
            }
            for f in report.findings
        ],
    }


def evaluate_g0_critic(
    cases: list[G0CriticEvalCase],
    critic: G0IndependentCritic,
) -> dict[str, Any]:
    """Run critic across all cases and compute the P219 promotion gate metrics."""
    if not cases:
        raise ValueError("Evaluation case list must not be empty")
    per_case: list[dict[str, Any]] = []
    total_seeded = 0
    total_detected = 0
    total_fp = 0
    total_dropped_uncited = 0

    for case in cases:
        report = critic.review(case.packet)
        assert report.advisory_only is True and report.blocks_human_signoff is False
        res = score_case(case, report)
        per_case.append(res)
        total_seeded += res["seeded_count"]
        total_detected += res["detected_count"]
        total_fp += res["false_positive_count"]
        total_dropped_uncited += res["dropped_uncited_count"]

    recall = (total_detected / total_seeded) if total_seeded else 1.0
    fp_per_package = total_fp / len(cases)
    promotion_gate_passed = (
        recall >= PROMOTION_MIN_RECALL and fp_per_package <= PROMOTION_MAX_FP_PER_PACKAGE
    )
    return {
        "case_count": len(cases),
        "total_seeded_defects": total_seeded,
        "total_detected_defects": total_detected,
        "recall": round(recall, 4),
        "total_false_positives": total_fp,
        "false_positives_per_package": round(fp_per_package, 4),
        "total_dropped_uncited": total_dropped_uncited,
        "promotion_thresholds": {
            "min_recall": PROMOTION_MIN_RECALL,
            "max_false_positives_per_package": PROMOTION_MAX_FP_PER_PACKAGE,
        },
        "promotion_gate_passed": promotion_gate_passed,
        "cases": per_case,
    }
