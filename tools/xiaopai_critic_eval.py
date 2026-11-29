#!/usr/bin/env python3
"""D793 (P219): G0 Independent Critic evaluation harness CLI.

Offline mode (default) runs zero-LLM contract & baseline scoring verification
against the 20 seeded-defect G0 synthetic cases. Real-model ``reasoning`` tier
evaluation requires explicit ``--mode real --authorize-paid-run`` authorization
per AGENTS.md and strips all ``numeric_facts`` harness hints so the model reads
only pure natural-language G0 proposal and evidence prose. Never writes
golden-case.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from pdos_next.agent.subtasks.critic_eval import (  # noqa: E402
    evaluate_g0_critic,
    load_g0_eval_cases,
)
from pdos_next.agent.subtasks.critic_profile import (  # noqa: E402
    CRITIC_SYSTEM_PROMPT,
    G0IndependentCritic,
    deterministic_offline_critic_runner,
)

DEFAULT_CASES = ROOT / "docs" / "evaluations" / "d793-g0-critic-v0" / "cases.jsonl"
DEFAULT_RUNTIME = ROOT / ".local" / "personal-preview" / "tenant-runtime.json"

CRITIC_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "finding_id": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": [
                            "evidence_contradiction",
                            "cross_doc_inconsistency",
                            "omitted_condition",
                        ],
                    },
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "summary": {"type": "string"},
                    "citations": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "ref_id": {"type": "string"},
                                "excerpt": {"type": "string"},
                            },
                            "required": ["ref_id", "excerpt"],
                            "additionalProperties": False,
                        },
                    },
                    "suggested_question": {"type": "string"},
                },
                "required": [
                    "finding_id",
                    "category",
                    "severity",
                    "summary",
                    "citations",
                    "suggested_question",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["findings"],
    "additionalProperties": False,
}


def _load_critic_route(
    runtime_path: Path,
    *,
    model_name: str | None = None,
    reasoning_effort: str | None = None,
    response_mode: str = "auto",
):
    """Resolve a ProviderRoute from host runtime metadata via KMS/Keychain (never .env)."""
    from pdos_next.agent.model_configuration.host import TenantRuntime
    from pdos_next.agent.model_configuration.local_kms import factory_for
    from pdos_next.providers.types import ProviderRoute

    host = TenantRuntime(runtime_path.resolve(), kms_factory=factory_for)
    config = host.configuration()
    candidates = [
        item
        for item in config.models
        if model_name is None or item.model == model_name
    ]
    if not candidates:
        raise ValueError(f"No configured model matches model={model_name!r}")
    # Prefer an explicit reasoning-tier host when no model name is forced.
    reasoning = [item for item in candidates if getattr(item, "tier", None) == "reasoning"]
    chosen = reasoning[0] if reasoning and model_name is None else candidates[0]
    binding = host.current(chosen.tenant_id, chosen.protocol)
    if binding is None:
        raise ValueError("Host secret store has no current credential for the critic model")
    material = host.resolve(binding)
    if material is None:
        raise ValueError("Could not resolve critic model credential from host secret store")
    route = ProviderRoute(
        protocol=chosen.protocol,
        base_url=chosen.base_url,
        model=chosen.model,
        api_key=material.credential,
        version=chosen.model_version,
        max_output_tokens=min(chosen.max_output_tokens, 8192),
        context_window_tokens=chosen.context_window_tokens,
        openai_response_mode=response_mode,
        openai_reasoning_effort=reasoning_effort,
        timeout_seconds=60.0,
    )
    meta = {
        "protocol": chosen.protocol,
        "model": chosen.model,
        "model_version": chosen.model_version,
        "configured_tier": getattr(chosen, "tier", "standard"),
    }
    return route, host.egress_for, meta


def _strip_numeric_hints(user_content: str) -> str:
    """Remove synthetic ``numeric_facts`` hints so the real LLM reasons solely over prose."""
    data = json.loads(user_content)
    cleaned_items = [
        {k: v for k, v in item.items() if k != "numeric_facts"}
        for item in data.get("items", [])
    ]
    data["items"] = cleaned_items
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def _build_real_runner(route, egress_for, telemetry: list[dict[str, Any]]):
    from pdos_next.providers.agent_client import AgentProviderClient
    from pdos_next.providers.types import ProviderError

    client = AgentProviderClient(egress_for=egress_for)

    def runner(messages: list[dict], meta: dict[str, Any]) -> dict[str, Any]:
        prose_user = _strip_numeric_hints(messages[-1]["content"])
        started = time.monotonic()
        turn = None
        for attempt in range(1, 4):
            try:
                turn = client.turn(
                    route,
                    system=CRITIC_SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": prose_user}],
                    tools=[],
                    output_schema=CRITIC_OUTPUT_SCHEMA,
                )
                break
            except ProviderError as err:
                retryable = {
                    "PROVIDER_RESULT_UNKNOWN",
                    "RATE_LIMITED",
                    "PROVIDER_OUTPUT_TRUNCATED",
                }
                if err.code not in retryable or attempt >= 3:
                    raise
                time.sleep(2.0 * attempt)
        elapsed = round(time.monotonic() - started, 3)
        assert turn is not None
        usage = turn.usage
        if isinstance(usage, dict):
            in_tok = int(usage.get("input_tokens") or 0)
            out_tok = int(usage.get("output_tokens") or 0)
        else:
            in_tok = int(getattr(usage, "input_tokens", 0) or 0)
            out_tok = int(getattr(usage, "output_tokens", 0) or 0)
        if isinstance(turn.structured, dict):
            raw_out = turn.structured
        else:
            try:
                raw_out = json.loads(turn.text) if turn.text else {}
            except ValueError:
                raw_out = {}
        telemetry.append(
            {
                "packet_digest": meta.get("packet_digest", "")[:16],
                "elapsed_seconds": elapsed,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "raw_finding_count": len(raw_out.get("findings") or []),
            }
        )
        print(
            f"[{len(telemetry)}/20] {elapsed:.1f}s findings={len(raw_out.get('findings') or [])}",
            file=sys.stderr,
            flush=True,
        )
        return raw_out

    return runner, client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate D793 G0 Independent Critic cases")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--mode", choices=("offline", "real"), default="offline")
    parser.add_argument(
        "--authorize-paid-run",
        action="store_true",
        help="Explicit authorization required before invoking a real model.",
    )
    parser.add_argument("--model-runtime", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--reasoning-effort", type=str, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    cases = load_g0_eval_cases(args.cases)
    cases_rel = (
        str(args.cases.relative_to(ROOT))
        if args.cases.is_relative_to(ROOT)
        else str(args.cases)
    )

    if args.mode == "real":
        if not args.authorize_paid_run:
            print(
                json.dumps(
                    {
                        "error": "PAID_RUN_NOT_AUTHORIZED",
                        "message": "Real critic run requires --authorize-paid-run.",
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
        route, egress_for, model_meta = _load_critic_route(
            args.model_runtime,
            model_name=args.model,
            reasoning_effort=args.reasoning_effort,
        )
        telemetry: list[dict[str, Any]] = []
        runner, client = _build_real_runner(route, egress_for, telemetry)
        try:
            critic = G0IndependentCritic(runner)
            eval_summary = evaluate_g0_critic(cases, critic)
        finally:
            client.close()
        total_in = sum(t["input_tokens"] for t in telemetry)
        total_out = sum(t["output_tokens"] for t in telemetry)
        avg_sec = round(
            sum(t["elapsed_seconds"] for t in telemetry) / max(1, len(telemetry)), 3
        )
        report = {
            "schema": "d793-g0-critic-eval/v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "mode": "real_model_prose_only",
            "numeric_facts_stripped": True,
            "paid_model_calls": len(telemetry),
            "model": model_meta,
            "token_usage": {
                "input_tokens": total_in,
                "output_tokens": total_out,
                "total_tokens": total_in + total_out,
                "avg_seconds_per_package": avg_sec,
            },
            "cases_path": cases_rel,
            "golden_case_modified": False,
            **eval_summary,
            "telemetry": telemetry,
        }
    else:
        critic = G0IndependentCritic(deterministic_offline_critic_runner)
        report = {
            "schema": "d793-g0-critic-eval/v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "mode": "offline_deterministic_baseline",
            "paid_model_calls": 0,
            "cases_path": cases_rel,
            "golden_case_modified": False,
            **evaluate_g0_critic(cases, critic),
        }

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n")
    print(text)
    return 0 if report["promotion_gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
