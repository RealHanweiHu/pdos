"""Does MiniMax-M3 fill an optional nested object parameter declared as anyOf[object, null]?

usage: replay_draft.py <out.jsonl> <repeats>. Synthetic content only; the key is read from
the project .env and never printed.
"""
import copy, json, os, sys, time
from pathlib import Path
import httpx

ROOT = Path("/Users/huhanwei/Developer/ai-native-R&D-platform")
sys.path.insert(0, str(ROOT / "server"))
from pdos_next.domain.projects.schemas import PlanApplyPayload  # noqa: E402
from pdos_next.providers.agent_wire import inline_refs  # noqa: E402

env = {}
for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1); env[k.strip()] = v.strip().strip("'\"")
base, key, model = env["PDOS_LLM_BASE_URL"].rstrip("/"), env["PDOS_LLM_API_KEY"], env.get("PDOS_LLM_MODEL", "MiniMax-M3")

schema = inline_refs(PlanApplyPayload.model_json_schema())
schema.pop("title", None)


def collapsed(value):
    value = copy.deepcopy(value)
    def walk(o):
        if isinstance(o, dict):
            props = o.get("properties")
            if isinstance(props, dict):
                for name, p in props.items():
                    branches = p.get("anyOf") if isinstance(p, dict) else None
                    if (isinstance(branches, list) and len(branches) == 2
                            and {"type": "null"} in branches and p.get("default", "x") is None):
                        keep = next(b for b in branches if b != {"type": "null"})
                        props[name] = {**{k: v for k, v in p.items() if k not in ("anyOf", "default")}, **keep}
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(value)
    return value


variants = {"original": schema, "collapsed": collapsed(schema)}
project, revision = "d46d6312-e2af-4dda-899e-3f96ab747bca", 1
system = ("You are a planning assistant. Always answer by calling the tool. "
          "The plan must go in the draft argument; do not leave draft null.")
import os
if os.environ.get("BIG"):
    user = (f"为项目 {project}（revision {revision}）提交一份待确认的框架计划：调用 work_plan_apply，填写 draft。"
            "这是一款车载充气泵的完整 NPI 计划，要 22 个任务，覆盖规划、设计、EVT、DVT、PVT、量产移交六个阶段："
            "每个任务写清 key、名称、discipline（engineering 或 npi）、depends_on（形成合理的前后依赖），"
            "工期未知留空，开始时间 2026-11-23T01:00:00Z；npi 部分为每个阶段成果写映射。合成数据。")
else:
    user = (f"为项目 {project}（revision {revision}）提交一份待确认的框架计划：调用 work_plan_apply，"
            "填写 draft。计划只要三个任务：结构设计、电路设计、包装设计，都在 NPI 工作包里，"
            "开始时间 2026-11-23T01:00:00Z，工期未知就留空。合成数据。")
out = open(sys.argv[1], "a")
for repeat in range(int(sys.argv[2])):
    for name, params in variants.items():
        body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "tools": [{"type": "function", "function": {"name": "work_plan_apply", "description": "提交首版计划。", "parameters": params}}],
                "tool_choice": "auto", "max_completion_tokens": int(os.environ.get("MAXOUT", "16384")), "stream": False}
        started = time.monotonic()
        try:
            r = httpx.post(f"{base}/chat/completions", json=body, timeout=httpx.Timeout(300, connect=20),
                           headers={"Authorization": f"Bearer {key}"})
            data = r.json()
            msg = data["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            args = calls[0]["function"]["arguments"] if calls else None
            try:
                parsed = json.loads(args) if args else None
            except ValueError:
                parsed = "not json"
            draft = parsed.get("draft") if isinstance(parsed, dict) else None
            row = {"variant": name, "repeat": repeat, "status": r.status_code, "tool_called": bool(calls),
                   "args_chars": len(args or ""), "draft_type": type(draft).__name__,
                   "draft_tasks": len(((draft or {}).get("schedule") or {}).get("tasks") or []) if isinstance(draft, dict) else 0,
                   "usage": data.get("usage"), "seconds": round(time.monotonic() - started, 1)}
        except Exception as error:  # noqa: BLE001
            row = {"variant": name, "repeat": repeat, "error": type(error).__name__}
        out.write(json.dumps(row, ensure_ascii=False) + "\n"); out.flush()
        print(json.dumps({k: row.get(k) for k in ("variant", "repeat", "status", "tool_called", "args_chars", "draft_type", "draft_tasks", "error")}, ensure_ascii=False))
