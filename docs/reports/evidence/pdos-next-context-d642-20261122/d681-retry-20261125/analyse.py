"""D681: what the A3 first-plan retry did (read-only, preview DB).

Numbers, tool names, states, reason keys and argument sizes only; no prompt or answer text.
"""
import json
from pathlib import Path

import psycopg

PREVIEW = Path("/Users/huhanwei/Developer/ai-native-R&D-platform/.local/personal-preview")
PROJECT_PREFIX = "d46d6312"
PREVIOUS = "bd078f1c"

state = json.loads((PREVIEW / "runtime.json").read_text())
out = {}
with psycopg.connect(state["admin_url"].replace("+psycopg", ""), connect_timeout=3) as c:
    c.execute("SET TRANSACTION READ ONLY")
    assert c.execute("select marker::text from environment_guard").fetchone()[0] == state["marker"]
    project, plan = c.execute("select id, current_plan_id from projects where id::text like %s",
                              (PROJECT_PREFIX + "%",)).fetchone()
    run, created, run_state, error, used, limit, result = c.execute(
        """select id, created_at, state, error_code, used_tokens, token_limit, result
           from agent_runs where project_id=%s order by created_at desc limit 1""",
        (project,)).fetchone()
    assert not str(run).startswith(PREVIOUS), "no new run yet"
    out.update(run=str(run), started=created.isoformat(), state=run_state, error=error,
               used_tokens=used, token_limit=limit,
               failure=(result or {}).get("failure"),
               result_keys=sorted((result or {}).get("result", {}) or {}),
               unfinished=(result or {}).get("unfinished"),
               project_plan=str(plan) if plan else None)
    calls, cost = [], 0
    for tool, st, code, res, cin, cout, charged in c.execute(
            """select tool, state, error_code, result, actual_input_tokens, actual_output_tokens,
                      cost_charged_micro_usd
               from agent_tool_calls where run_id=%s order by created_at""", (run,)):
        item = {"tool": tool, "state": st, "error": code}
        if tool == "model":
            res = res or {}
            budget = res.get("context_budget") or {}
            names, drafts = [], []
            for call in res.get("calls") or []:
                names.append(call.get("name"))
                args = call.get("arguments") or {}
                if call.get("name") in {"work.plan.apply", "work.plan.propose"}:
                    drafts.append({"tool": call.get("name"),
                                   "args_chars": len(json.dumps(args, ensure_ascii=False)),
                                   "draft": None if args.get("draft") is None else
                                   len(json.dumps(args.get("draft"), ensure_ascii=False)),
                                   "unparsed": "__pdos_unparsed_arguments__" in args})
            item.update(input=cin, output=cout, usd=round((charged or 0) / 1e6, 4), calls=names,
                        plan_args=drafts, admitted=budget.get("admission_tokens"),
                        prefix=(budget.get("baseline") or {}).get("prefix"))
            cost += charged or 0
        calls.append(item)
    out.update(model_calls=sum(x["tool"] == "model" for x in calls), cost_usd=round(cost / 1e6, 4),
               calls=calls)
    events = []
    for (body,) in c.execute("select body from agent_run_events where run_id=%s order by sequence",
                             (run,)):
        kind = body.get("type")
        if kind in {"model_resent", "reconciliation_required", "context_incomplete", "run_state",
                    "needs_input", "finished", "candidate_created", "candidate", "skill_loaded"}:
            events.append({k: body.get(k) for k in ("type", "status", "reason", "cause",
                                                     "provider_cause", "operation", "error_code")
                           if body.get(k) is not None})
        if kind == "tool_finished" and body.get("error_code"):
            detail = body.get("detail") or {}
            events.append({"type": "tool_failed", "tool": body.get("tool"),
                           "error_code": body.get("error_code"),
                           "reason_key": detail.get("reason_key")})
        if "candidate" in str(kind):
            events.append({"type": kind, "operation": body.get("operation")})
    out["events"] = events
print(json.dumps(out, ensure_ascii=False, indent=1))
