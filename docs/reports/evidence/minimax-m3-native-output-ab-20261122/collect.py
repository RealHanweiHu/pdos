"""Rebuild the metrics from this experiment's own run IDs in the verified test DB."""
import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

FOLDER = Path(__file__).resolve().parent
ROOT = FOLDER.parents[3]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "server")]

import local_environment as local
from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.core.database import engine_for

SEARCH = {"assistant.search", "evidence.search", "category.knowledge.list",
          "category.parameters.list", "memory.search", "conversation.history"}


def observe(session, identity, tenant):
    run = session.get(AgentRun, UUID(identity))
    assert run.tenant_id == UUID(tenant)
    events = session.scalars(select(AgentEvent).where(AgentEvent.run_id == run.id)
                             .order_by(AgentEvent.sequence)).all()
    models = session.scalars(select(AgentToolCall).where(
        AgentToolCall.run_id == run.id, AgentToolCall.tool == "model",
    ).order_by(AgentToolCall.created_at, AgentToolCall.id)).all()
    tool_errors = session.execute(select(AgentToolCall.tool, AgentToolCall.error_code)
        .where(AgentToolCall.run_id == run.id, AgentToolCall.tool != "model",
               AgentToolCall.error_code.is_not(None)).order_by(AgentToolCall.created_at)).all()
    searches = session.scalars(select(AgentToolCall).where(AgentToolCall.run_id == run.id,
        AgentToolCall.tool == "assistant.search").order_by(AgentToolCall.created_at)).all()
    calls = []
    for row in models:
        result = row.result or {}
        usage, timing = result.get("usage") or {}, result.get("timing") or {}
        message = (result.get("continuation") or {}).get("message") or {}
        business = [call["name"] for call in result.get("calls") or []]
        wire = [c["function"]["name"] for c in message.get("tool_calls") or []]
        calls.append({
            "isolation": row.execution_binding.get("isolation"), "state": row.state,
            "error": row.error_code, "model_call_id": str(row.id),
            "input": usage.get("input_tokens"), "output": usage.get("output_tokens"),
            "cached": usage.get("cache_read_tokens"), "first_output_ms": timing.get("first_output_ms"),
            "provider_total_ms": timing.get("total_ms"), "business_calls": business,
            "search_round": bool(set(business) & SEARCH), "wire_functions": wire,
            "company_queries": [c["arguments"].get("query") for c in result.get("calls") or []
                                if c["name"] == "assistant.search"],
            "has_parsed_text": bool(result.get("text")), "has_structured": bool(result.get("structured")),
            "charged_micro_usd": row.cost_charged_micro_usd, "cost_state": row.cost_state,
        })
    visible = next((e for e in events if e.body.get("type") == "daily_text_delta"
                    and str(e.body.get("text", "")).strip()), None)
    terminal = next((e for e in events if e.body.get("type") == "run_state"
                     and e.body.get("status") in ("completed", "partial", "failed")), None)
    available = visible or (terminal if (run.result or {}).get("summary") else None)
    return {
        "run_id": identity, "prompt": (run.versions.get("prompt_identities") or {}).get("main", {}).get("version"),
        "profile": run.versions.get("reply_profile"), "state": run.state, "used_tokens": run.used_tokens,
        "public_ms": round((available.created_at-run.created_at).total_seconds()*1000) if available else None,
        "public_basis": "daily_text_delta" if visible else "terminal_with_summary" if available else None,
        "company_search_receipts": [{"state": r.state, "error": r.error_code,
                                     "returned": (r.result or {}).get("returned")} for r in searches],
        "calls": calls, "tool_errors": [{"tool": tool, "code": code} for tool, code in tool_errors],
    }


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--state", required=True, type=Path)
    local.STATE = args.parse_args().state
    state = local.verified(local.read_state())
    engine = engine_for(state["admin_url"])
    rows = []
    with Session(engine) as session:
        for path in sorted(FOLDER.glob("[AB]/*-r1.json")):
            obs = json.loads(path.read_text())
            assert obs["identity"]["model"] == "MiniMax-M3"
            prev = [observe(session, item["run_id"], obs["tenant_id"]) for item in obs.get("before", [])]
            final = observe(session, obs["run_id"], obs["tenant_id"]) if obs.get("run_id") else None
            if final:
                assert final["prompt"] == obs["identity"]["prompt_version"] and not final["profile"]
                for run in [*prev, final]:
                    if all(c["state"] == "completed" for c in run["calls"]):
                        assert run["used_tokens"] == sum(c["input"] + c["output"] for c in run["calls"])
            rows.append({"arm":obs["arm"],"probe":obs["probe"],"before":prev,"final":final})
    (FOLDER/"metrics.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False)+"\n")


if __name__ == "__main__":
    main()
