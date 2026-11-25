"""D660 increment calibration from completed preview calls (read-only, numbers only).

For consecutive completed main-loop MiniMax-M3 calls of one run, the request of call i
is the admitted messages of call i-1 plus what was appended (the reply and the tool
results). The appended messages come from the Temporal history of the run (model
activity input and result), hydrated with the saved continuations from the call ledger,
and are counted with the D660 meter. Their actual size is the growth of the provider-
reported input. Nothing but token counts and run-id prefixes leaves this script.
"""
import base64, json, subprocess, sys
from collections import defaultdict
import psycopg

server, state_path, temporal, address, namespace, since, out_path = sys.argv[1:8]
sys.path.insert(0, server)
from pdos_next.agent.kernel.context_budget import message_tokens

state = json.load(open(state_path))
with psycopg.connect(state["admin_url"].replace("+psycopg", ""), connect_timeout=3) as c:
    c.execute("SET TRANSACTION READ ONLY")
    assert c.execute("select marker::text from environment_guard").fetchone()[0] == state["marker"]
    reasons = {b.get("model_call_id"): (b.get("prefix") or {}).get("reason") for (b,) in c.execute(
        "select body from agent_run_events where body->>'type'='context_observed' and created_at > %s",
        (since,))}
    calls, tenants, conts = defaultdict(list), {}, {}
    for run_id, tenant, cid, result in c.execute("""
        select t.run_id::text, t.tenant_id::text, t.id::text, t.result from agent_tool_calls t
        where t.tool='model' and t.state='completed' and t.created_at > %s
          and t.execution_binding->>'isolation'='main'
          and t.execution_binding->>'model_version'='MiniMax-M3'
        order by t.run_id, t.created_at""", (since,)):
        conts[cid] = (result or {}).get("continuation")
        budget, usage = (result or {}).get("context_budget") or {}, (result or {}).get("usage") or {}
        if budget.get("estimated_total") and usage.get("input_tokens"):
            calls[run_id].append(dict(id=cid, actual=usage["input_tokens"], old=budget["admission_tokens"],
                                      estimated=budget["estimated_total"],
                                      reductions=len(budget.get("reductions") or [])))
            tenants[run_id] = tenant

def history(workflow, run=None):
    cmd = [temporal, "workflow", "show", "--address", address, "--namespace", namespace,
           "--workflow-id", workflow, "--output", "json"] + (["--run-id", run] if run else [])
    done = subprocess.run(cmd, capture_output=True, text=True)
    return json.loads(done.stdout) if done.returncode == 0 else None

def activities(workflow):
    chain, run = [], None
    while True:
        h = history(workflow, run)
        if h is None:
            break
        chain.append(h)
        run = h["events"][0]["workflowExecutionStartedEventAttributes"].get("continuedExecutionRunId")
        if not run:
            break
    found = []
    for h in reversed(chain):
        scheduled = {}
        for e in h["events"]:
            if e["eventType"] == "EVENT_TYPE_ACTIVITY_TASK_SCHEDULED":
                a = e["activityTaskScheduledEventAttributes"]
                if a["activityType"]["name"] == "xiaopai.model":
                    scheduled[e["eventId"]] = json.loads(base64.b64decode(
                        a["input"]["payloads"][0]["data"]))["args"][0]["messages"]
            elif e["eventType"] == "EVENT_TYPE_ACTIVITY_TASK_COMPLETED":
                a = e["activityTaskCompletedEventAttributes"]
                if a["scheduledEventId"] in scheduled:
                    r = json.loads(base64.b64decode(a["result"]["payloads"][0]["data"]))["result"]
                    if isinstance(r, dict) and r.get("model_call_id") and "messages" in r:
                        found.append((r["model_call_id"], scheduled[a["scheduledEventId"]], r["messages"]))
    return found

def hydrate(m):
    ref = m.get("provider_continuation_ref")
    if ref is None:
        return m
    value = {k: v for k, v in m.items() if k != "provider_continuation_ref"}
    value["provider_continuation"] = conts[str(ref)]
    return value

rows, skipped, whole = [], defaultdict(int), []
for run_id, ledger in calls.items():
    acts = {cid: (inp, res) for cid, inp, res in activities(
        f"pdos-next:xiaopai:{tenants[run_id]}:{run_id}")}
    for call in ledger:
        # Whole request under the D660 meter: the recorded version 1 estimate less the
        # double count of the continuations it carried (calls without reductions only).
        if call["id"] in acts and not call["reductions"]:
            carried = [hydrate(m) for m in acts[call["id"]][0]]
            double = sum(message_tokens(m, 1) - message_tokens(m, 2) for m in carried)
            whole.append(dict(run=run_id[:8], call=call["id"][:8], actual=call["actual"],
                              estimated_v1=call["estimated"], estimated_v2=call["estimated"] - double))
    for prev, cur in zip(ledger, ledger[1:]):
        if reasons.get(cur["id"]) != "append_only" or cur["reductions"]:
            skipped["not_append_only_or_reduced"] += 1; continue
        if prev["id"] not in acts or cur["id"] not in acts:
            skipped["no_history"] += 1; continue
        _, previous_result = acts[prev["id"]]
        current_input, _ = acts[cur["id"]]
        admitted = previous_result[:-1] if previous_result and previous_result[-1].get("role") == "assistant" else previous_result
        if current_input[:len(admitted)] != admitted:
            skipped["prefix_mismatch"] += 1; continue
        tail = [hydrate(m) for m in current_input[len(admitted):]]
        estimated = sum(message_tokens(m) for m in tail)
        rows.append(dict(run=run_id[:8], call=cur["id"][:8], previous_actual=prev["actual"],
                         actual=cur["actual"], old_admission=cur["old"], increment_estimated=estimated,
                         increment_actual=cur["actual"] - prev["actual"], appended=len(tail)))
json.dump({"rows": rows, "skipped": skipped, "whole": whole}, open(out_path, "w"), indent=1)
print(len(calls), "runs", len(rows), "increments", dict(skipped))
