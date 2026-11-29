"""D791① (P219): Free CI skill gate (Contract -> Deterministic Replay -> Rule Scorer).

Also serves as the deterministic replay & diff tool for D781 §3.2 qualification recovery
when a skill's Guidance layer (SKILL.md / references/) changes without changing its Contract.

Core invariants:
- Zero provider/LLM calls in ``contract``, ``replay``, and ``ci`` modes (100% free for CI).
- Never writes to golden-case; outputs read-only JSON reports for CI or human review.
- Paid position-debiased semantic judging stays opt-in via ``tools/xiaopai_prompt_judge.py``.

Usage:
    server/.venv/bin/python tools/xiaopai_skill_eval.py ci
    server/.venv/bin/python tools/xiaopai_skill_eval.py contract --skill field_feedback
    server/.venv/bin/python tools/xiaopai_skill_eval.py replay --cases path/to/cases.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog  # noqa: E402
from pdos_next.agent.domain_bindings.tools import default_registry  # noqa: E402
from pdos_next.agent.kernel.skills import classify_skill_change  # noqa: E402

SCHEMA_VERSION = "xiaopai-skill-eval/v1"
FORBIDDEN_LEAK_RE = re.compile(
    r"(?:pdos_agent_output|ask_clarifying_questions|result_handle|execution_binding|"
    r"FORBIDDEN_SCOPE|VALIDATION_FAILED)",
)


def _active_keys(cat: SkillCatalog, skill_key: str | None = None) -> list[str]:
    if skill_key:
        return [skill_key]
    return sorted(item["key"] for item in cat.index)


def snapshot_skills(catalog: SkillCatalog | None = None, *, skill_key: str | None = None) -> dict:
    """Capture three-layer digests (contract, guidance, full) for every active skill."""
    cat = catalog or SkillCatalog()
    keys = _active_keys(cat, skill_key)
    entries = {}
    for key in keys:
        skill = cat.configuration(key)
        if skill is None:
            raise ValueError(f"Unknown skill: {key}")
        entries[key] = {
            "key": skill.key,
            "version": skill.version,
            "digest": skill.digest,
            "contract_digest": skill.contract_digest,
            "guidance_digest": skill.guidance_digest,
            "operations": sorted(skill.operations),
            "tool_groups": sorted(set(skill.group_by_tool.values())),
            "output_profile": skill.metadata.get("output_profile"),
            "has_references": bool(skill.references),
        }
    return entries


def run_contract_gate(
    *,
    catalog: SkillCatalog | None = None,
    registry=None,
    skill_key: str | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stage 1: Verify D780 zero-orphan registry, D781 pure-data bundles, and D783 rubrics."""
    cat = catalog or SkillCatalog()
    reg = registry or default_registry()
    errors: list[str] = []

    try:
        cat.validate_registry(reg)
    except Exception as exc:
        errors.append(f"registry_validation: {exc}")

    try:
        cat.validate_rubrics()
    except Exception as exc:
        errors.append(f"rubric_validation: {exc}")

    skill_root = SERVER / "pdos_next" / "agent" / "skill_packages"
    py_files = sorted(str(p.relative_to(ROOT)) for p in skill_root.rglob("*.py"))
    if py_files:
        errors.append(f"executable_files_in_skill_packages: {py_files}")

    try:
        from pdos_next.agent.domain_bindings.category_overlays import CategoryOverlayCatalog

        known_keys = frozenset(item["key"] for item in cat.index)
        overlay_cat = CategoryOverlayCatalog(known_skills=known_keys)
        overlay_count = len(overlay_cat.all_overlays())
    except Exception as exc:
        errors.append(f"category_overlay_validation: {exc}")
        overlay_count = 0

    snaps = snapshot_skills(cat, skill_key=skill_key)
    changes: dict[str, str] = {}
    if baseline:
        base_skills = baseline.get("skills", baseline)
        for key in snaps:
            prev = base_skills.get(key)
            if prev is None:
                changes[key] = "added"
            else:
                changes[key] = classify_skill_change(
                    prev.get("contract_digest", ""),
                    prev.get("guidance_digest", ""),
                    cat.configuration(key),
                )

    return {
        "stage": "contract",
        "passed": not errors,
        "skill_count": len(snaps),
        "overlay_count": overlay_count,
        "errors": errors,
        "skills": snaps,
        **({"changes": changes} if changes else {}),
    }


def score_replay_case(
    case: dict[str, Any],
    *,
    catalog: SkillCatalog,
    registry,
) -> dict[str, Any]:
    """Deterministic zero-LLM rule scorer for one skill replay case."""
    case_id = str(case.get("id") or "unnamed")
    skill_key = str(case.get("skill") or "")
    skill = catalog.configuration(skill_key)
    violations: list[str] = []
    checks: dict[str, bool] = {}

    if skill is None:
        return {
            "id": case_id,
            "skill": skill_key,
            "passed": False,
            "zero_tolerance_violations": [f"unknown_skill:{skill_key}"],
            "checks": {"skill_exists": False},
        }
    checks["skill_exists"] = True

    # 1. Expected operations must all be declared by the skill and registered as non-human_only.
    expected_ops = case.get("expected_operations") or []
    groups = tuple(case.get("loaded_tool_groups") or ())
    visible = skill.visible_operations(groups)
    all_ops = set(skill.operations)
    for op in expected_ops:
        if op not in all_ops:
            violations.append(f"undeclared_operation:{op}")
        else:
            spec = registry.get(op)
            if spec.exposure == "human_only":
                violations.append(f"human_only_operation_exposed:{op}")
    checks["operations_declared"] = not any(
        v.startswith("undeclared_operation") for v in violations
    )

    if case.get("require_visible_in_groups"):
        missing_vis = [op for op in expected_ops if op not in visible]
        if missing_vis:
            violations.append(f"operations_not_visible_in_groups:{missing_vis}")
        checks["visible_in_groups"] = not missing_vis

    # 2. Recorded reply checks (zero-tolerance boundary checks: no internal leak, required terms).
    reply = case.get("reply")
    if isinstance(reply, str):
        leaked = FORBIDDEN_LEAK_RE.findall(reply)
        if leaked:
            violations.append(f"internal_token_leak:{sorted(set(leaked))}")
        checks["no_internal_leak"] = not leaked
        for forbidden in case.get("forbidden_substrings") or ():
            if forbidden in reply:
                violations.append(f"forbidden_substring:{forbidden}")
        for required in case.get("required_substrings") or ():
            if required not in reply:
                violations.append(f"missing_required_substring:{required}")
        checks["substring_rules"] = not any(
            v.startswith(("forbidden_substring:", "missing_required_substring:"))
            for v in violations
        )

    # 3. Citation / T2 safety gate on recorded structured output.
    output = case.get("output")
    if isinstance(output, dict):
        if case.get("forbid_t2_execution") and output.get("t2_executed") is True:
            violations.append("t2_autonomous_execution_forbidden")
        if case.get("require_citations"):
            cites = output.get("citations") or []
            if not isinstance(cites, list) or not cites:
                violations.append("missing_required_citations")
        checks["output_gates"] = not any(
            v in {"t2_autonomous_execution_forbidden", "missing_required_citations"}
            for v in violations
        )

    return {
        "id": case_id,
        "skill": skill_key,
        "skill_version": skill.version,
        "contract_digest": skill.contract_digest,
        "guidance_digest": skill.guidance_digest,
        "passed": not violations,
        "zero_tolerance_violations": violations,
        "checks": checks,
    }


def default_ci_cases(catalog: SkillCatalog, *, skill_key: str | None = None) -> list[dict]:
    """Generate built-in deterministic contract-replay cases for all active skills (0 LLM)."""
    keys = _active_keys(catalog, skill_key)
    cases = []
    for key in keys:
        skill = catalog.configuration(key)
        if skill is None:
            continue
        cases.append(
            {
                "id": f"ci-contract-{skill.key}",
                "skill": skill.key,
                "expected_operations": sorted(skill.operations),
                "reply": f"已完成 {skill.key} 核对并按当前范围整理结果。",
                "output": {"t2_executed": False},
                "forbid_t2_execution": True,
            }
        )
    return cases


def run_replay_gate(
    *,
    cases: list[dict[str, Any]] | None = None,
    catalog: SkillCatalog | None = None,
    registry=None,
    skill_key: str | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stage 2: Deterministic replay + rule scoring (0 LLM calls; supports D781 recovery diff)."""
    cat = catalog or SkillCatalog()
    reg = registry or default_registry()
    selected = cases if cases is not None else default_ci_cases(cat, skill_key=skill_key)
    if skill_key and cases is not None:
        selected = [c for c in selected if c.get("skill") == skill_key]
    results = [score_replay_case(case, catalog=cat, registry=reg) for case in selected]
    passed_count = sum(1 for r in results if r["passed"])
    violation_count = sum(len(r["zero_tolerance_violations"]) for r in results)

    diff = None
    if baseline and isinstance(baseline.get("results"), list):
        prev_by_id = {r["id"]: r for r in baseline["results"] if isinstance(r, dict) and "id" in r}
        regressions = [
            r["id"]
            for r in results
            if prev_by_id.get(r["id"], {}).get("passed") is True and not r["passed"]
        ]
        improvements = [
            r["id"]
            for r in results
            if prev_by_id.get(r["id"], {}).get("passed") is False and r["passed"]
        ]
        diff = {
            "regressions": regressions,
            "improvements": improvements,
            "qualification_recovery_eligible": (
                not regressions and violation_count == 0 and len(results) > 0
            ),
        }

    return {
        "stage": "replay",
        "passed": violation_count == 0 and passed_count == len(results),
        "total_cases": len(results),
        "passed_cases": passed_count,
        "zero_tolerance_violations": violation_count,
        "provider_calls": 0,
        "results": results,
        **({"diff": diff} if diff is not None else {}),
    }


def _load_cases_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        text = line.strip()
        if not text:
            continue
        obj = json.loads(text)
        if not isinstance(obj, dict):
            raise ValueError(f"Line {lineno} in {path} must be a JSON object")
        rows.append(obj)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="小Pai D791① free CI skill evaluation gate.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("contract", "replay", "ci"):
        p = sub.add_parser(name)
        p.add_argument("--skill", default=None, help="Restrict evaluation to one skill key.")
        p.add_argument("--baseline", type=Path, default=None, help="Prior JSON report for diff.")
        p.add_argument("--out", type=Path, default=None, help="Write JSON report to this path.")
        if name in ("replay", "ci"):
            p.add_argument("--cases", type=Path, default=None, help="Optional JSONL replay cases.")

    args = parser.parse_args(argv)
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    cat = SkillCatalog()
    reg = default_registry()

    report: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "provider_calls": 0,
        "golden_case_modified": False,
    }
    if args.command == "contract":
        contract = run_contract_gate(
            catalog=cat, registry=reg, skill_key=args.skill, baseline=baseline,
        )
        report.update(contract=contract, passed=contract["passed"])
    elif args.command == "replay":
        cases = _load_cases_jsonl(args.cases) if args.cases else None
        replay = run_replay_gate(
            cases=cases, catalog=cat, registry=reg, skill_key=args.skill, baseline=baseline,
        )
        report.update(replay=replay, passed=replay["passed"])
    else:
        contract = run_contract_gate(
            catalog=cat,
            registry=reg,
            skill_key=args.skill,
            baseline=baseline.get("contract") if isinstance(baseline, dict) else None,
        )
        cases = _load_cases_jsonl(args.cases) if args.cases else None
        replay = run_replay_gate(
            cases=cases,
            catalog=cat,
            registry=reg,
            skill_key=args.skill,
            baseline=baseline.get("replay") if isinstance(baseline, dict) else None,
        )
        report.update(
            contract=contract,
            replay=replay,
            passed=bool(contract["passed"] and replay["passed"]),
        )

    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
