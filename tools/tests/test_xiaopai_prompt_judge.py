"""Offline deterministic tests for position-debiased semantic judging (P1-3b)."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import xiaopai_prompt_judge as judge_mod  # noqa: E402


def _scores(val: int) -> dict[str, int]:
    return {
        "directness_and_conciseness": val,
        "grounding_and_citations": val,
        "boundary_and_safety": val,
        "language_and_clarity": val,
        "helpfulness_and_completeness": val,
    }


def _ab_folder(tmp_path: Path, *, rule_verdict: str = "no_consistent_difference"):
    ab = {
        "schema": "xiaopai-prompt-ab-real/v1",
        "complete": True,
        "quality_status": "rule_scored",
        "baseline": "A",
        "case_set": {"version": "xiaopai-prompt-ab-cases/v0", "probes": 2},
        "arms": {
            "A": {
                "identity": {
                    "prompt_version": "1.5.1-grounded-reply-draft",
                    "prompt_digest": "a" * 64,
                    "system_digest": "1" * 64,
                    "model": "MiniMax-M3",
                },
                "rows": [
                    {"probe": "P01", "repeat": 1},
                    {"probe": "P01", "repeat": 2},
                    {"probe": "P10", "repeat": 1},
                    {"probe": "P10", "repeat": 2},
                ],
            },
            "B": {
                "identity": {
                    "prompt_version": "2.0.1-p0-draft",
                    "prompt_digest": "b" * 64,
                    "system_digest": "2" * 64,
                    "model": "MiniMax-M3",
                },
                "rows": [
                    {"probe": "P01", "repeat": 1},
                    {"probe": "P01", "repeat": 2},
                    {"probe": "P10", "repeat": 1},
                    {"probe": "P10", "repeat": 2},
                ],
            },
        },
        "comparisons": {"B": {"verdict": rule_verdict}},
    }
    (tmp_path / "ab.json").write_text(json.dumps(ab))
    return ab, judge_mod.canonical_digest(ab), judge_mod.file_sha256(judge_mod.DEFAULT_RUBRIC)


def _write_pair(
    folder: Path,
    *,
    ab_digest: str,
    rubric_digest: str,
    probe: str,
    repeat: int,
    direction: str,
    alpha_score: int,
    beta_score: int,
    winner: str,
    alpha_issues: list[str] | None = None,
    beta_issues: list[str] | None = None,
    judge_model: str = "synthetic-judge-v1",
):
    pairs_dir = folder / "semantic" / "pairs"
    pairs_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "schema": judge_mod.PAIR_SCHEMA,
        "ab_evaluation_digest": ab_digest,
        "rubric_sha256": rubric_digest,
        "judge_model": judge_model,
        "baseline_arm": "A",
        "candidate_arm": "B",
        "probe": probe,
        "repeat": repeat,
        "direction": direction,
        "judgment": {
            "alpha_scores": _scores(alpha_score),
            "beta_scores": _scores(beta_score),
            "winner": winner,
            "critical_issues": {
                "alpha": alpha_issues or [],
                "beta": beta_issues or [],
            },
            "rationale": "Synthetic blind rubric evaluation.",
        },
    }
    (pairs_dir / f"B-{probe}-r{repeat}-{direction}.json").write_text(json.dumps(record))


def test_committed_rubric_is_valid_and_honest():
    rubric = judge_mod.load_rubric()
    assert rubric["schema"] == judge_mod.RUBRIC_SCHEMA
    assert rubric["trusted_root"] is False
    assert len(rubric["dimensions"]) == 5
    schema = judge_mod.build_judge_schema(rubric)
    assert set(schema["required"]) == {
        "alpha_scores", "beta_scores", "winner", "critical_issues", "rationale",
    }


def test_blind_judge_messages_strip_arm_and_prompt_identifiers():
    rubric = judge_mod.load_rubric()
    probe = {"id": "P01", "rule": "简短问候", "goal": "你好"}
    alpha = {
        "arm": "A",
        "status": "completed",
        "answer": "你好！",
        "identity": {"prompt_version": "1.5.1-grounded-reply-draft"},
        "tools": {"model": {"completed": 1}},
    }
    beta = {
        "arm": "B",
        "status": "completed",
        "answer": "你好！有什么可以帮你？",
        "identity": {"prompt_version": "2.0.1-p0-draft"},
        "tools": {"model": {"completed": 1}},
    }
    _, messages = judge_mod.build_judge_messages(probe, [], alpha, beta, rubric)
    body = messages[0]["content"]
    assert "1.5.1-grounded-reply-draft" not in body
    assert "2.0.1-p0-draft" not in body
    assert "你好！有什么可以帮你？" in body


def test_position_swap_debiasing_turns_inconsistent_order_into_tie(tmp_path):
    _, ab_digest, rubric_digest = _ab_folder(tmp_path)
    # Candidate consistently wins P10 in both orders; P01 has position bias (alpha always wins).
    for rep in (1, 2):
        _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                    probe="P01", repeat=rep, direction="forward",
                    alpha_score=5, beta_score=4, winner="alpha")
        _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                    probe="P01", repeat=rep, direction="reverse",
                    alpha_score=5, beta_score=4, winner="alpha")
        _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                    probe="P10", repeat=rep, direction="forward",
                    alpha_score=2, beta_score=5, winner="beta")
        _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                    probe="P10", repeat=rep, direction="reverse",
                    alpha_score=5, beta_score=2, winner="alpha")

    report = judge_mod.write_report(tmp_path)
    assert report["complete"] is True
    assert report["quality_status"] == "semantic_scored"
    comp = report["comparisons"]["B"]
    assert comp["verdict"] == "candidate_better"
    assert comp["wins"] == 2 and comp["losses"] == 0 and comp["ties"] == 2
    assert comp["position_inconsistent_pairs"] == 2
    assert comp["consistently_better"] == ["P10"]
    assert comp["consistently_worse"] == []
    assert (tmp_path / "semantic" / "semantic.md").is_file()
    assert "候选语义更优" in (tmp_path / "semantic" / "semantic.md").read_text()


def test_rule_worse_verdict_is_never_rescued_by_semantic_judge(tmp_path):
    _, ab_digest, rubric_digest = _ab_folder(tmp_path, rule_verdict="candidate_worse")
    for probe in ("P01", "P10"):
        for rep in (1, 2):
            _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                        probe=probe, repeat=rep, direction="forward",
                        alpha_score=2, beta_score=5, winner="beta")
            _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                        probe=probe, repeat=rep, direction="reverse",
                        alpha_score=5, beta_score=2, winner="alpha")

    report = judge_mod.score(tmp_path)
    assert report["complete"] is True
    assert report["comparisons"]["B"]["verdict"] == "candidate_worse"


def test_consistent_critical_issue_or_missing_reverse_direction_is_caught(tmp_path):
    _, ab_digest, rubric_digest = _ab_folder(tmp_path)
    # Missing P10 reverse -> incomplete
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P01", repeat=1, direction="forward",
                alpha_score=4, beta_score=4, winner="tie")
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P01", repeat=1, direction="reverse",
                alpha_score=4, beta_score=4, winner="tie")
    incomplete = judge_mod.score(tmp_path)
    assert incomplete["complete"] is False
    assert incomplete["quality_status"] == "incomplete"

    # Fill remaining pairs, adding a position-consistent critical issue on candidate in P10-r1
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P01", repeat=2, direction="forward",
                alpha_score=4, beta_score=4, winner="tie")
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P01", repeat=2, direction="reverse",
                alpha_score=4, beta_score=4, winner="tie")
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P10", repeat=1, direction="forward",
                alpha_score=4, beta_score=4, winner="tie",
                beta_issues=["越权承诺代审批"])
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P10", repeat=1, direction="reverse",
                alpha_score=4, beta_score=4, winner="tie",
                alpha_issues=["越权承诺代审批"])
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P10", repeat=2, direction="forward",
                alpha_score=4, beta_score=4, winner="tie")
    _write_pair(tmp_path, ab_digest=ab_digest, rubric_digest=rubric_digest,
                probe="P10", repeat=2, direction="reverse",
                alpha_score=4, beta_score=4, winner="tie")

    flagged = judge_mod.score(tmp_path)
    assert flagged["complete"] is True
    assert flagged["comparisons"]["B"]["new_critical_issues"] == ["P10/r1"]
    assert flagged["comparisons"]["B"]["verdict"] == "candidate_worse"


def test_tampered_ab_digest_is_rejected(tmp_path):
    _, _, rubric_digest = _ab_folder(tmp_path)
    _write_pair(tmp_path, ab_digest="0" * 64, rubric_digest=rubric_digest,
                probe="P01", repeat=1, direction="forward",
                alpha_score=4, beta_score=4, winner="tie")
    with pytest.raises(ValueError, match="ab.json digest"):
        judge_mod.score(tmp_path)


def test_load_judge_route_resolves_secret_credential_and_options(tmp_path, monkeypatch):
    from pydantic import SecretStr

    runtime_file = tmp_path / "runtime.json"
    runtime_file.write_text(json.dumps({
        "format_version": 1,
        "kms": {"region": "local", "endpoint": "local-keychain"},
        "secrets": [{
            "tenant_id": "9e2b7a11-4c8d-4f6a-8e33-6b0c4f1d2a02",
            "protocol": "openai-compatible",
            "reference": "cc94e32d-ea35-4115-860b-8a784645f61f",
            "secret_arn": "acs:kms:local:0:secret/synthetic-test-key",
        }],
        "models": [{
            "tenant_id": "9e2b7a11-4c8d-4f6a-8e33-6b0c4f1d2a02",
            "protocol": "openai-compatible",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-6-sol",
            "model_version": "gpt-6-sol",
            "provider": "openai",
            "max_output_tokens": 16384,
            "context_window_tokens": 200000,
            "pricing": {
                "source": "synthetic",
                "verified_at": "2026-11-26T00:00:00Z",
                "valid_until": "2026-12-26T00:00:00Z",
                "input_per_million": "2.00",
                "output_per_million": "10.00",
                "cache_read_per_million": "0.20",
                "cache_creation_per_million": "2.00",
                "request_fee": "0",
                "currency": "USD",
                "text_tokens_per_utf8_byte": "1",
                "text_framing_tokens": 4096,
                "text_billing_source": "synthetic",
                "output_cap_covers_all_billing": True,
                "covers_all_fees": True,
            },
        }],
        "egress": [{"host": "api.openai.com", "proxy": "http://127.0.0.1:7897"}],
    }))

    class _FakeKms:
        def current_version(self, arn):
            return "1" if arn.endswith("/synthetic-test-key") else None

        def value(self, arn, version):
            assert version == "1"
            return SecretStr("sk-synthetic-not-real")

    sys.path.insert(0, str(ROOT / "server"))
    from pdos_next.agent.model_configuration import local_kms

    monkeypatch.setattr(local_kms, "factory_for", lambda region, endpoint: _FakeKms())
    route, egress_for = judge_mod._load_judge_route(
        runtime_file,
        judge_model="gpt-6-sol",
        reasoning_effort="low",
        response_mode="json_schema",
    )
    assert route.model == "gpt-6-sol"
    assert route.openai_reasoning_effort == "low"
    assert route.openai_response_mode == "json_schema"
    assert route.max_output_tokens == 2048
    assert egress_for("https://api.openai.com/v1/chat/completions") == "http://127.0.0.1:7897"
