"""One 小Pai request, end to end: nodes, model calls, context, tools and where time went.

W19 / P259. Built only from what the run already persisted:

- ``node_span`` events: graph node attempts with queue, lease and node time;
- the model call ledger (``agent_tool_calls`` with ``tool = 'model'``): model version,
  isolation, state, tokens, provider timing and the tool calls the model asked for;
- ``context_observed`` / ``context_projected`` / ``skill_loaded`` events: what the
  request carried, by segment, field path, skill and token count;
- ``tool_started`` / ``tool_finished`` / ``tool_failed`` events: tool time and outcome.

Content-free like the process view: no prompt, message, answer, argument or tool result
text leaves this module, only names, identifiers, counts, digests and durations.
"""

from datetime import datetime

from sqlalchemy import func, literal_column, select

from .models import AgentEvent, AgentToolCall

VERSION = 1
TERMINAL = {"completed", "partial", "cancelled", "failed"}
EVENT_TYPES = (
    "accepted", "node_span", "model_started", "model_resent", "model_failover",
    "context_projected", "context_observed", "context_admission_observed", "skill_loaded",
    "tool_started", "tool_finished", "tool_failed", "needs_input", "run_state", "finished",
    "steer_applied", "rollover",
)
# Isolated subtasks wrap their own steps as "<profile>_child" events (profiles.py).
CHILD_TYPES = ("research_child", "extract_child", "mcp_child", "assistant_extract_child")
TOOL_KINDS = {"tool_started", "tool_finished", "tool_failed"}
SEGMENTS = ("system", "tools", "skills", "envelope", "history", "loop")

# Thresholds for findings. They flag what to look at first; none is a pass/fail gate.
SLOW_FIRST_TOKEN_MS = 8_000
SLOW_TOOL_MS = 2_000
QUEUE_WAIT_MS = 2_000
LEASE_WAIT_MS = 1_000
MANY_MODEL_CALLS = 4
LARGE_INPUT_TOKENS = 30_000
LOW_CACHE_RATIO = 0.3
LONG_OUTPUT_TOKENS = 2_000
GAP_MS = 2_000
NODE_OVERHEAD_MS = 2_000


def _ms(start, end):
    if start is None or end is None:
        return None
    return max(0, round((end - start).total_seconds() * 1000))


def _int(value):
    return value if type(value) is int and value >= 0 else None


def _text(value, limit=160):
    return value[:limit] if isinstance(value, str) and value else None


def _events(session, run):
    kind = AgentEvent.body["type"].astext
    rows = session.execute(
        select(AgentEvent.sequence, AgentEvent.created_at, AgentEvent.body)
        .where(AgentEvent.run_id == run.id, kind.in_(EVENT_TYPES + CHILD_TYPES))
        .order_by(AgentEvent.sequence)
    ).all()
    out = []
    for row in rows:
        body = row.body
        if body.get("type") in CHILD_TYPES:
            if body.get("event_type") not in TOOL_KINDS:
                continue
            body = {**body, "type": body["event_type"],
                    "subtask": body["type"].removesuffix("_child")}
        out.append((row.sequence, row.created_at, body))
    return out


def _calls(session, run):
    binding = AgentToolCall.execution_binding
    result = AgentToolCall.result
    return session.execute(
        select(
            AgentToolCall.id, AgentToolCall.call_key, AgentToolCall.tool,
            AgentToolCall.state, AgentToolCall.error_code, AgentToolCall.created_at,
            binding["kind"].astext.label("binding_kind"),
            binding["isolation"].astext.label("isolation"),
            binding["model_version"].astext.label("model_version"),
            binding["loaded_skills"].label("loaded_skills"),
            AgentToolCall.actual_input_tokens, AgentToolCall.actual_output_tokens,
            AgentToolCall.charged_tokens, AgentToolCall.cost_charged_micro_usd,
            AgentToolCall.cost_state,
            result["timing"].label("timing"),
            result["usage"].label("usage"),
            result["failover"].label("failover"),
            func.jsonb_path_query_array(
                result, literal_column("'$.calls[*].name'::jsonpath")
            ).label("requested"),
        )
        .where(AgentToolCall.run_id == run.id)
        .order_by(AgentToolCall.created_at, AgentToolCall.id)
    ).all()


def _skills(value):
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:40]:
        if isinstance(item, dict) and isinstance(item.get("key"), str):
            out.append({"key": item["key"][:120], "version": _text(item.get("version"), 60)})
    return out


def _context(body):
    """The content-free shape of one model call's context observation."""
    segments = body.get("segments") if isinstance(body.get("segments"), dict) else {}
    cache = body.get("cache") if isinstance(body.get("cache"), dict) else {}
    cleanup = body.get("cleanup") if isinstance(body.get("cleanup"), dict) else {}
    prefix = body.get("prefix") if isinstance(body.get("prefix"), dict) else {}
    history = body.get("history") if isinstance(body.get("history"), dict) else {}
    work = body.get("work_state") if isinstance(body.get("work_state"), dict) else {}
    items = work.get("item_counts") if isinstance(work.get("item_counts"), dict) else {}
    return {
        "window": _int(body.get("window")),
        "focus": _int(body.get("focus")),
        "estimated_input_tokens": _int(body.get("estimated_input_tokens")),
        "segments": {
            key: _int((segments.get(key) or {}).get("estimated_tokens")
                      if isinstance(segments.get(key), dict) else segments.get(key))
            for key in SEGMENTS
        },
        "cache_read_tokens": _int(cache.get("read_tokens")),
        "cache_creation_tokens": _int(cache.get("creation_tokens")),
        "cleanup_applied": cleanup.get("applied") if type(cleanup.get("applied")) is bool
        else None,
        "cleanup_saved_tokens": _int(cleanup.get("saved_tokens")),
        "history": {key: _int(history.get(key)) for key in (
            "carried", "kept", "updated", "hidden", "truncated", "directories")},
        "work_state_items": {key: _int(value) for key, value in items.items()
                             if isinstance(key, str)},
        "prefix": {
            "basis": _text(prefix.get("basis"), 40),
            "chunks": _int(prefix.get("chunks")),
            "stable_prefix_tokens": _int(prefix.get("stable_prefix_tokens")),
            "shared_chunks": _int(prefix.get("shared_chunks")),
            "expected_reusable_tokens": _int(prefix.get("expected_reusable_tokens")),
            "first_changed": _text(prefix.get("first_changed"), 40),
            "reason": _text(prefix.get("reason"), 60),
            "system_digest": _text(prefix.get("system_digest"), 16),
            "tools_digest": _text(prefix.get("tools_digest"), 16),
        },
        "warnings": [w for w in body.get("warnings", []) if isinstance(w, str)][:10]
        if isinstance(body.get("warnings"), list) else [],
        "reductions": len(body["reductions"]) if isinstance(body.get("reductions"), list)
        else 0,
    }


def _waits(events, end):
    """Time spent waiting for the requester's answer (not the run's own work)."""
    total, opened = 0, None
    for _, at, body in events:
        if body.get("type") != "run_state":
            continue
        status = body.get("status")
        if status == "waiting_input" and opened is None:
            opened = at
        elif status != "waiting_input" and opened is not None:
            total += _ms(opened, at) or 0
            opened = None
    if opened is not None and end is not None:
        total += _ms(opened, end) or 0
    return total


def _finding(code, impact_ms, message, **evidence):
    return {"code": code, "impact_ms": impact_ms, "message": message,
            "evidence": {k: v for k, v in evidence.items() if v is not None}}


def _findings(trace):
    t, s = trace["time"], trace["summary"]
    active = t["active_ms"] or 0
    out = []
    models = trace["model_calls"]
    for index, call in enumerate(models, 1):
        ttft = call["first_output_ms"]
        if ttft is not None and ttft >= SLOW_FIRST_TOKEN_MS:
            out.append(_finding(
                "slow_first_token", ttft,
                f"第 {index} 次模型调用（{call['isolation'] or 'main'}）等首个输出 "
                f"{ttft / 1000:.1f} 秒",
                call_id=call["call_id"], input_tokens=call["input_tokens"],
                model_version=call["model_version"],
            ))
        if (call["output_tokens"] or 0) >= LONG_OUTPUT_TOKENS and call["total_ms"]:
            gen = call["total_ms"] - (ttft or 0)
            out.append(_finding(
                "long_output", gen,
                f"第 {index} 次模型调用输出 {call['output_tokens']} token，生成用了 "
                f"{gen / 1000:.1f} 秒", call_id=call["call_id"],
            ))
        ctx = call["context"] or {}
        if (call["input_tokens"] or 0) >= LARGE_INPUT_TOKENS:
            segs = ctx.get("segments") or {}
            biggest = max(((k, v) for k, v in segs.items() if v), key=lambda kv: kv[1],
                          default=(None, None))
            out.append(_finding(
                "large_input", call["first_output_ms"] or call["total_ms"] or 0,
                f"第 {index} 次模型调用输入 {call['input_tokens']} token"
                + (f"，最大一段是 {biggest[0]}（约 {biggest[1]}）" if biggest[0] else ""),
                call_id=call["call_id"], segments=segs,
            ))
        hit = call["cache_hit_ratio"]
        prefix = ctx.get("prefix") or {}
        if (index > 1 and call["isolation"] in (None, "main") and hit is not None
                and hit < LOW_CACHE_RATIO and (call["input_tokens"] or 0) >= 4_000):
            out.append(_finding(
                "low_cache_hit", 0,
                f"第 {index} 次模型调用缓存命中 {hit:.0%}"
                + (f"，前缀从「{prefix['first_changed']}」开始变化"
                   if prefix.get("first_changed") else ""),
                call_id=call["call_id"], expected_reusable=prefix.get("expected_reusable_tokens"),
            ))
    if s["model_calls"] > MANY_MODEL_CALLS:
        out.append(_finding(
            "many_model_calls", t["model_ms"],
            f"本次请求调用模型 {s['model_calls']} 次，模型共用 {t['model_ms'] / 1000:.1f} 秒",
            turns=s["model_calls"],
        ))
    elif active and t["model_ms"] / active >= 0.6:
        out.append(_finding(
            "model_dominant", t["model_ms"],
            f"模型调用占活动时间 {t['model_ms'] / active:.0%}（{s['model_calls']} 次）",
        ))
    for tool in trace["tools"]:
        if (tool["duration_ms"] or 0) >= SLOW_TOOL_MS:
            out.append(_finding(
                "slow_tool", tool["duration_ms"],
                f"工具 {tool['tool']} 用了 {tool['duration_ms'] / 1000:.1f} 秒",
                call_id=tool["call_id"], outcome=tool["outcome"],
            ))
        if tool["outcome"] == "failed":
            out.append(_finding(
                "tool_failed", tool["duration_ms"] or 0,
                f"工具 {tool['tool']} 失败（{tool['code'] or '未知'}）",
                call_id=tool["call_id"], reason_key=tool["reason_key"],
            ))
    if t["queue_ms"] >= QUEUE_WAIT_MS:
        out.append(_finding(
            "queue_wait", t["queue_ms"],
            f"节点在任务队列里共等了 {t['queue_ms'] / 1000:.1f} 秒（worker 忙或活动线程不足）",
        ))
    if t["lease_ms"] >= LEASE_WAIT_MS:
        out.append(_finding(
            "lease_wait", t["lease_ms"],
            f"节点等运行租约共 {t['lease_ms'] / 1000:.1f} 秒（上一个尝试还没放手）",
        ))
    retries = [n for n in trace["nodes"] if (n["attempt"] or 1) > 1]
    if retries or s["model_resends"] or s["model_failovers"]:
        out.append(_finding(
            "retries", sum(n["duration_ms"] or 0 for n in retries),
            f"节点重试 {len(retries)} 次，模型重发 {s['model_resends']} 次，"
            f"切换模型 {s['model_failovers']} 次",
        ))
    if t["node_overhead_ms"] is not None and t["node_overhead_ms"] >= NODE_OVERHEAD_MS:
        out.append(_finding(
            "node_overhead", t["node_overhead_ms"],
            f"节点内除模型和工具外的处理共 {t['node_overhead_ms'] / 1000:.1f} 秒"
            "（上下文装配、数据库读写、校验）",
            by_node=t["overhead_by_node"],
        ))
    if t["gap_ms"] is not None and t["gap_ms"] >= GAP_MS:
        out.append(_finding(
            "orchestration_gap", t["gap_ms"],
            f"节点之外的时间共 {t['gap_ms'] / 1000:.1f} 秒（工作流调度、开始与收尾、"
            "未记节点的旧运行）",
        ))
    if (not trace["run"]["nodes_recorded"] and t["unattributed_ms"] is not None
            and t["unattributed_ms"] >= GAP_MS):
        out.append(_finding(
            "unattributed_time", t["unattributed_ms"],
            f"模型和工具之外还有 {t['unattributed_ms'] / 1000:.1f} 秒（这个运行没有节点记录，"
            "无法再细分）",
        ))
    if s["context_incomplete"]:
        out.append(_finding("context_incomplete", 0,
                            f"{s['context_incomplete']} 次上下文装不下，模型没有被调用"))
    out.sort(key=lambda f: f["impact_ms"] or 0, reverse=True)
    return out


def read_trace(session, run, *, observed_at=None):
    events = _events(session, run)
    calls = _calls(session, run)

    observed = {}
    projected, skills, admission = [], [], 0
    resends = failovers = 0
    nodes, tools = [], {}
    end = request_id = None
    for sequence, at, body in events:
        kind = body.get("type")
        if kind == "accepted" and request_id is None:
            request_id = _text(body.get("request_id"), 64)
        elif kind == "context_observed" and isinstance(body.get("model_call_id"), str):
            observed[body["model_call_id"]] = body
        elif kind == "context_admission_observed":
            admission += 1
        elif kind == "context_projected":
            projected.append({
                "sequence": sequence, "at": at.isoformat(),
                "fields": [f for f in body.get("fields") or [] if isinstance(f, str)][:200],
                "omitted": [f for f in body.get("omitted") or [] if isinstance(f, str)][:200],
                "issues": [f for f in body.get("issues") or [] if isinstance(f, str)][:50],
            })
        elif kind == "skill_loaded":
            skills.append({"sequence": sequence, "at": at.isoformat(),
                           "key": _text(body.get("key"), 120),
                           "version": _text(body.get("version"), 60)})
        elif kind == "model_resent":
            resends += 1
        elif kind == "model_failover":
            failovers += 1
        elif kind == "node_span":
            nodes.append({
                "sequence": sequence, "ended_at": at.isoformat(),
                "graph": _text(body.get("graph"), 20), "node": _text(body.get("node"), 40),
                "work_call_id": _text(body.get("work_call_id"), 40),
                "attempt": _int(body.get("attempt")),
                "queued_ms": _int(body.get("queued_ms")),
                "lease_ms": _int(body.get("lease_ms")),
                "duration_ms": _int(body.get("duration_ms")),
                "outcome": _text(body.get("outcome"), 20),
                "error_code": _text(body.get("error_code"), 80),
            })
        elif kind in TOOL_KINDS:
            subtask = _text(body.get("subtask"), 40)
            key = (f"{subtask}:" if subtask else "") + str(body.get("call_id"))
            row = tools.setdefault(key, {
                "call_id": _text(str(body.get("call_id")), 120), "subtask": subtask,
                "tool": _text(body.get("tool"), 160),
                "facade_kind": _text(body.get("facade_kind"), 40),
                "started_at": None, "finished_at": None, "duration_ms": None,
                "outcome": "started", "code": None, "reason_key": None,
                "_start": None, "_end": None,
            })
            if kind == "tool_started" and row["_start"] is None:
                row["_start"], row["started_at"] = at, at.isoformat()
            elif kind == "tool_finished":
                row["_end"], row["finished_at"] = at, at.isoformat()
                if row["outcome"] != "failed":
                    row["outcome"] = "completed"
            elif kind == "tool_failed":
                row["_end"] = row["_end"] or at
                row["finished_at"] = row["finished_at"] or at.isoformat()
                row["outcome"], row["code"] = "failed", _text(body.get("code"), 80)
                row["reason_key"] = _text(body.get("reason_key"), 80)
        elif kind in {"finished"} or (kind == "run_state" and body.get("status") in TERMINAL):
            end = at
    for row in tools.values():
        row["duration_ms"] = _ms(row.pop("_start"), row.pop("_end"))

    model_calls, ledger_tools = [], []
    for row in calls:
        if row.tool != "model":
            ledger_tools.append(row)
            continue
        body = observed.get(str(row.id), {})
        latency = body.get("latency") if isinstance(body.get("latency"), dict) else None
        timing = latency or (row.timing if isinstance(row.timing, dict) else {})
        usage = row.usage if isinstance(row.usage, dict) else {}
        input_tokens = row.actual_input_tokens or _int(usage.get("input_tokens"))
        cache_read = _int(usage.get("cache_read_tokens"))
        model_calls.append({
            "call_id": str(row.id), "at": row.created_at.isoformat(),
            "isolation": row.isolation, "model_version": _text(row.model_version, 160),
            "state": row.state, "error_code": row.error_code,
            "input_tokens": input_tokens, "output_tokens": row.actual_output_tokens,
            "cache_read_tokens": cache_read,
            "cache_hit_ratio": round(cache_read / input_tokens, 4)
            if cache_read and input_tokens else (0.0 if input_tokens else None),
            "charged_tokens": row.charged_tokens,
            "cost_micro_usd": row.cost_charged_micro_usd if row.cost_state == "actual" else None,
            "streamed": timing.get("streamed") if isinstance(timing.get("streamed"), bool)
            else None,
            "headers_ms": _int(timing.get("headers_ms")),
            "first_output_ms": _int(timing.get("first_output_ms")),
            "total_ms": _int(timing.get("total_ms")),
            "requested_tools": [n for n in (row.requested or []) if isinstance(n, str)][:40],
            "failover": isinstance(row.failover, dict),
            "skills": _skills(row.loaded_skills),
            "context": _context(body) if body else None,
        })

    # Old runs recorded no tool events; fall back to the ledger rows, without timing.
    for row in ledger_tools if not tools else ():
        if str(row.id) not in tools:
            tools[str(row.id)] = {
                "call_id": str(row.id), "subtask": None, "tool": row.tool, "facade_kind": None,
                "started_at": row.created_at.isoformat(), "finished_at": None,
                "duration_ms": None,
                "outcome": {"completed": "completed", "failed": "failed"}.get(row.state, row.state),
                "code": row.error_code, "reason_key": None,
            }

    if end is None and run.state in TERMINAL and events:
        end = events[-1][1]
    last = end or (events[-1][1] if events else None)
    wall = _ms(run.created_at, last)
    waiting = _waits(events, last)
    active = None if wall is None else max(0, wall - waiting)
    model_ms = sum(c["total_ms"] or 0 for c in model_calls)
    tool_ms = sum(t["duration_ms"] or 0 for t in tools.values())
    main_nodes = [n for n in nodes if n["graph"] == "main"]
    sub_nodes = [n for n in nodes if n["graph"] != "main"]
    node_ms = sum(n["duration_ms"] or 0 for n in main_nodes)
    queue_ms = sum(n["queued_ms"] or 0 for n in nodes)
    lease_ms = sum(n["lease_ms"] or 0 for n in nodes)
    main_queue = sum(n["queued_ms"] or 0 for n in main_nodes)
    main_lease = sum(n["lease_ms"] or 0 for n in main_nodes)
    # Child workflows run while the parent waits between its tools and collect nodes.
    subtask_ms = sum((n["duration_ms"] or 0) + (n["queued_ms"] or 0) for n in sub_nodes)
    main_model_ms = sum(c["total_ms"] or 0 for c in model_calls
                        if c["isolation"] in (None, "main"))
    overhead_by_node = {}
    for n in main_nodes:
        overhead_by_node[n["node"]] = overhead_by_node.get(n["node"], 0) + (n["duration_ms"] or 0)
    if "model" in overhead_by_node:
        overhead_by_node["model"] = max(0, overhead_by_node["model"] - main_model_ms)
    if "tools" in overhead_by_node:
        main_tool_ms = sum(t["duration_ms"] or 0 for t in tools.values() if not t["subtask"])
        overhead_by_node["tools"] = max(0, overhead_by_node["tools"] - main_tool_ms)
    overhead = max(0, sum(overhead_by_node.values()) - main_lease) if main_nodes else None
    trace = {
        "version": VERSION,
        "run": {
            "run_id": str(run.id), "status": run.state, "error_code": run.error_code,
            "trigger": run.trigger, "request_id": request_id,
            "started_at": run.created_at.isoformat(),
            "ended_at": end.isoformat() if end else None,
            "observed_at": (observed_at or datetime.now(run.created_at.tzinfo)).isoformat(),
            "prompt_versions": {
                key: _text((value or {}).get("version"), 80)
                for key, value in (run.versions.get("prompt_identities") or {}).items()
                if isinstance(value, dict)
            } if isinstance(run.versions, dict) else {},
            "reply_profile": _text((run.versions or {}).get("reply_profile"), 40),
            "nodes_recorded": bool(nodes),
        },
        "summary": {
            "model_calls": len(model_calls),
            "model_calls_failed": sum(c["state"] != "completed" for c in model_calls),
            "model_resends": resends, "model_failovers": failovers,
            "tool_calls": len(tools),
            "tool_failures": sum(t["outcome"] == "failed" for t in tools.values()),
            "node_attempts": len(nodes),
            "input_tokens": sum(c["input_tokens"] or 0 for c in model_calls),
            "output_tokens": sum(c["output_tokens"] or 0 for c in model_calls),
            "cache_read_tokens": sum(c["cache_read_tokens"] or 0 for c in model_calls),
            "skills_loaded": len(skills),
            "context_incomplete": admission,
        },
        "time": {
            "wall_ms": wall, "waiting_input_ms": waiting, "active_ms": active,
            "model_ms": model_ms,
            "first_output_ms": next((c["first_output_ms"] for c in model_calls
                                     if c["first_output_ms"] is not None), None),
            "tool_ms": tool_ms, "node_ms": node_ms if main_nodes else None,
            "queue_ms": queue_ms, "lease_ms": lease_ms,
            "node_overhead_ms": overhead,
            "overhead_by_node": overhead_by_node,
            "subtask_ms": subtask_ms,
            # Active time not inside a model call or a main-loop tool: orchestration,
            # context assembly and database work. Defined for runs without node spans too.
            "unattributed_ms": None if active is None else max(
                0, active - main_model_ms - sum(
                    t["duration_ms"] or 0 for t in tools.values() if not t["subtask"]
                ) - subtask_ms),
            "gap_ms": None if active is None or not main_nodes
            else max(0, active - node_ms - main_queue - subtask_ms),
        },
        "nodes": nodes,
        "model_calls": model_calls,
        "tools": list(tools.values()),
        "context": {"projected": projected[-20:], "skills_loaded": skills[:60]},
    }
    trace["findings"] = _findings(trace)
    return trace
