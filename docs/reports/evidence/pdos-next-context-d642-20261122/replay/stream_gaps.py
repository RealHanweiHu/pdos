"""Stream one large tool-call reply from MiniMax-M3 and record the gaps between chunks.

usage: stream_gaps.py <out.json>. Synthetic content only; the key comes from .env, never printed.
"""
import json, sys, time
from pathlib import Path
import httpx
ROOT = Path("/Users/huhanwei/Developer/ai-native-R&D-platform")
sys.path.insert(0, str(ROOT / "server"))
from pdos_next.domain.projects.schemas import PlanApplyPayload  # noqa: E402
from pdos_next.providers.agent_wire import inline_refs, optional_objects  # noqa: E402
env = {}
for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1); env[k.strip()] = v.strip().strip("'\"")
base, key, model = env["PDOS_LLM_BASE_URL"].rstrip("/"), env["PDOS_LLM_API_KEY"], env.get("PDOS_LLM_MODEL", "MiniMax-M3")
params = optional_objects(inline_refs(PlanApplyPayload.model_json_schema()))
user = ("为项目 d46d6312-e2af-4dda-899e-3f96ab747bca（revision 1）提交一份待确认的框架计划：调用 work_plan_apply，填写 draft。"
        "这是一款车载充气泵的完整 NPI 计划，要 22 个任务，覆盖规划、设计、EVT、DVT、PVT、量产移交六个阶段："
        "每个任务写清 key、名称、discipline（engineering 或 npi）、depends_on，工期未知留空，开始时间 2026-11-23T01:00:00Z；"
        "npi 部分为每个阶段成果写映射。合成数据。")
body = {"model": model, "stream": True, "reasoning_split": True, "stream_options": {"include_usage": True}, "max_completion_tokens": 32768,
        "messages": [{"role": "system", "content": "Always answer by calling the tool."}, {"role": "user", "content": user}],
        "tools": [{"type": "function", "function": {"name": "work_plan_apply", "description": "提交首版计划。", "parameters": params}}]}
events, last, started = [], None, time.monotonic()
with httpx.stream("POST", f"{base}/chat/completions", json=body, timeout=httpx.Timeout(300, connect=20),
                  headers={"Authorization": f"Bearer {key}"}) as r:
    raw_total = 0
    def lines():
        global raw_total
        buffer = b""
        for chunk in r.iter_bytes():
            raw_total += len(chunk); buffer += chunk
            while b"\n" in buffer:
                line, _, buffer = buffer.partition(b"\n"); yield line.decode("utf-8", "replace")
    for line in lines():
        now = time.monotonic() - started
        if not line.startswith("data:") or line.strip() == "data: [DONE]":
            continue
        try:
            d = json.loads(line[5:])
        except ValueError:
            continue
        delta = ((d.get("choices") or [{}])[0].get("delta") or {})
        if delta.get("reasoning_details") and not delta.get("reasoning_content"):
            delta["reasoning_content"] = delta["reasoning_details"]
        kind = ("tool_args" if delta.get("tool_calls") else "reasoning" if delta.get("reasoning_content")
                else "content" if delta.get("content") else "usage" if d.get("usage") else "other")
        size = len(json.dumps(delta, ensure_ascii=False))
        events.append((round(now, 2), kind, size))
gaps = [(round(b[0] - a[0], 2), a[1], b[1], b[0]) for a, b in zip(events, events[1:])]
gaps.sort(reverse=True)
summary = {"chunks": len(events), "total_s": events[-1][0] if events else None,
           "first_chunk_s": events[0][0] if events else None,
           "by_kind": {k: sum(1 for e in events if e[1] == k) for k in {e[1] for e in events}},
           "tool_args_first_s": next((e[0] for e in events if e[1] == "tool_args"), None),
           "tool_args_last_s": next((e[0] for e in reversed(events) if e[1] == "tool_args"), None),
           "largest_gaps": gaps[:5], "raw_bytes": raw_total,
           "largest_line_bytes": max((e[2] for e in events), default=0)}
Path(sys.argv[1]).write_text(json.dumps({"summary": summary, "events": events}, ensure_ascii=False))
print(json.dumps(summary, ensure_ascii=False))
