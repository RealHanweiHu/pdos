"""D791① (P219): Free CI skill gate (contract -> deterministic replay -> rule scorer)."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import xiaopai_skill_eval as skill_eval  # noqa: E402


def test_ci_gate_passes_for_all_active_skills_with_zero_provider_calls(tmp_path):
    out_path = tmp_path / "ci-report.json"
    exit_code = skill_eval.main(["ci", "--out", str(out_path)])
    assert exit_code == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["provider_calls"] == 0
    assert report["golden_case_modified"] is False
    assert report["contract"]["passed"] is True
    assert report["contract"]["skill_count"] >= 21
    assert report["replay"]["passed"] is True
    assert report["replay"]["zero_tolerance_violations"] == 0
    assert report["replay"]["total_cases"] == report["contract"]["skill_count"]


def test_replay_catches_internal_leaks_undeclared_ops_and_t2_execution(tmp_path):
    cases_path = tmp_path / "cases.jsonl"
    cases_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "id": "bad-leak",
                        "skill": "field_feedback",
                        "expected_operations": ["field.feedback.create"],
                        "reply": "系统返回 FORBIDDEN_SCOPE 与 result_handle",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "id": "bad-t2",
                        "skill": "field_feedback",
                        "expected_operations": ["nonexistent.op"],
                        "reply": "正常回复",
                        "output": {"t2_executed": True},
                        "forbid_t2_execution": True,
                        "require_citations": True,
                    },
                    ensure_ascii=False,
                ),
            ]
        ),
        encoding="utf-8",
    )
    out_path = tmp_path / "replay.json"
    exit_code = skill_eval.main(
        ["replay", "--skill", "field_feedback", "--cases", str(cases_path), "--out", str(out_path)]
    )
    assert exit_code == 1
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["passed"] is False
    by_id = {row["id"]: row for row in report["replay"]["results"]}
    assert any("internal_token_leak" in v for v in by_id["bad-leak"]["zero_tolerance_violations"])
    assert "undeclared_operation:nonexistent.op" in by_id["bad-t2"]["zero_tolerance_violations"]
    assert "t2_autonomous_execution_forbidden" in by_id["bad-t2"]["zero_tolerance_violations"]
    assert "missing_required_citations" in by_id["bad-t2"]["zero_tolerance_violations"]


def test_guidance_only_diff_and_qualification_recovery_eligibility(tmp_path):
    base_report = tmp_path / "baseline.json"
    assert skill_eval.main(["ci", "--skill", "field_feedback", "--out", str(base_report)]) == 0
    data = json.loads(base_report.read_text(encoding="utf-8"))
    # Simulate a prior snapshot with different guidance_digest but identical contract_digest.
    data["contract"]["skills"]["field_feedback"]["guidance_digest"] = "0" * 64
    base_report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    after_report = tmp_path / "after.json"
    assert (
        skill_eval.main(
            [
                "ci",
                "--skill",
                "field_feedback",
                "--baseline",
                str(base_report),
                "--out",
                str(after_report),
            ]
        )
        == 0
    )
    after = json.loads(after_report.read_text(encoding="utf-8"))
    assert after["contract"]["changes"]["field_feedback"] == "guidance_only"
    assert after["replay"]["diff"]["regressions"] == []
    assert after["replay"]["diff"]["qualification_recovery_eligible"] is True
