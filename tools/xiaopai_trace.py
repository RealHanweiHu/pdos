"""Read-only trace of 小Pai requests: nodes, model calls, context, tools, and why slow (W19).

Same projection as the run page's trace endpoint (``agent/session/run_trace.py``),
read with the admin connection so a developer can open any run, and with a list mode
that ranks recent runs by active time with their top finding.

Usage (the transaction is read only):

    server/.venv/bin/python tools/xiaopai_trace.py \
        --runtime .local/personal-preview/runtime.json --run <run-id>
    server/.venv/bin/python tools/xiaopai_trace.py \
        --runtime .local/personal-preview/runtime.json --slowest 20 --since 2026-12-01
    server/.venv/bin/python tools/xiaopai_trace.py --database-url "$URL" --run <id> --json
"""

import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]


def connect(arguments):
    from sqlalchemy import create_engine

    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "server")]
    if arguments.database_url:
        return create_engine(arguments.database_url)
    import local_environment as local

    local.STATE = Path(arguments.runtime).resolve()
    environment = local.environment(local.verified(local.read_state()))
    url = environment.get("TEST_ADMIN_DATABASE_URL") or environment.get("TEST_DATABASE_URL")
    if not url:
        raise SystemExit("The runtime file names no database.")
    return create_engine(url)


def traces(engine, run_ids):
    from pdos_next.agent.session.models import AgentRun
    from pdos_next.agent.session.run_trace import read_trace
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        session.execute(text("set transaction read only"))
        out = []
        for run_id in run_ids:
            run = session.get(AgentRun, run_id)
            if run is None:
                raise SystemExit(f"No run {run_id}.")
            out.append(read_trace(session, run))
        session.rollback()
        return out


def recent(engine, since, limit, tenant=None):
    from sqlalchemy import text

    with engine.connect() as connection:
        connection.execute(text("set transaction read only"))
        rows = connection.execute(text("""
            select r.id from agent_runs r
            where r.created_at >= :since
              and (cast(:tenant as uuid) is null or r.tenant_id = cast(:tenant as uuid))
            order by r.created_at desc limit :limit
        """), {"since": since, "limit": limit, "tenant": tenant}).scalars().all()
        connection.rollback()
    return rows


def _s(ms):
    return "—" if ms is None else f"{ms / 1000:.1f}s"


def render(trace):
    run, summary, time = trace["run"], trace["summary"], trace["time"]
    lines = [
        f"运行 {run['run_id']}  状态 {run['status']}"
        + (f"（{run['error_code']}）" if run["error_code"] else "")
        + f"  触发 {run['trigger']}  提示词 {run['prompt_versions'] or '—'}",
        f"总耗时 {_s(time['wall_ms'])}  等人回答 {_s(time['waiting_input_ms'])}  "
        f"活动 {_s(time['active_ms'])}  首个输出 {_s(time['first_output_ms'])}",
        f"模型 {_s(time['model_ms'])}（{summary['model_calls']} 次，失败 "
        f"{summary['model_calls_failed']}，重发 {summary['model_resends']}，切换 "
        f"{summary['model_failovers']}）  工具 {_s(time['tool_ms'])}（{summary['tool_calls']} 次，"
        f"失败 {summary['tool_failures']}）  子任务 {_s(time['subtask_ms'])}",
        f"排队 {_s(time['queue_ms'])}  等租约 {_s(time['lease_ms'])}  节点内其他处理 "
        f"{_s(time['node_overhead_ms'])} {time['overhead_by_node'] or ''}  节点外间隔 "
        f"{_s(time["gap_ms"])}  未归属 {_s(time["unattributed_ms"])}",
        f"token 输入 {summary['input_tokens']}  输出 {summary['output_tokens']}  缓存读 "
        f"{summary['cache_read_tokens']}  技能加载 {summary['skills_loaded']}",
    ]
    if not run["nodes_recorded"]:
        lines.append("（这个运行早于节点记录，只有模型与工具时间）")
    lines.append("\n可能的原因（按影响排序）：")
    lines += [f"  - [{f['code']}] {f['message']}" for f in trace["findings"]] or ["  - 无"]
    lines.append("\n节点：")
    for n in trace["nodes"]:
        lines.append(
            f"  #{n['sequence']:<4} {n['graph']:<7} {n['node']:<17} 第{n['attempt'] or '?'}次 "
            f"排队 {_s(n['queued_ms']):>6} 租约 {_s(n['lease_ms']):>6} 用时 "
            f"{_s(n['duration_ms']):>7}  {n['outcome']}"
            + (f" {n['error_code']}" if n["error_code"] else "")
        )
    lines.append("\n模型调用：")
    for i, c in enumerate(trace["model_calls"], 1):
        ctx = c["context"] or {}
        segs = " ".join(f"{k}={v}" for k, v in (ctx.get("segments") or {}).items() if v)
        lines.append(
            f"  {i}. {c['isolation'] or 'main'} {c['model_version']} {c['state']}"
            + (f" {c['error_code']}" if c["error_code"] else "")
            + f"  首字 {_s(c['first_output_ms'])} 总 {_s(c['total_ms'])}  输入 "
            f"{c['input_tokens']} 输出 {c['output_tokens']} 缓存 "
            f"{'—' if c['cache_hit_ratio'] is None else f'{c['cache_hit_ratio']:.0%}'}"
        )
        if segs:
            lines.append(f"     上下文分段 {segs}")
        if c["skills"]:
            lines.append("     技能 " + ", ".join(
                f"{s['key']}@{s['version']}" for s in c["skills"]))
        if ctx.get("history"):
            hist = {k: v for k, v in ctx["history"].items() if v}
            if hist:
                lines.append(f"     历史 {hist}")
        if ctx.get("prefix", {}).get("first_changed"):
            lines.append(f"     前缀从 {ctx['prefix']['first_changed']} 起变化")
        if c["requested_tools"]:
            lines.append("     要求调用 " + ", ".join(c["requested_tools"]))
    lines.append("\n工具：")
    for t in trace["tools"]:
        lines.append(
            f"  {(t['subtask'] + '/') if t['subtask'] else ''}{t['tool']}"
            + (f"[{t['facade_kind']}]" if t["facade_kind"] else "")
            + f"  {_s(t['duration_ms'])}  {t['outcome']}"
            + (f" {t['code']}" if t["code"] else "")
            + (f"/{t['reason_key']}" if t["reason_key"] else "")
        )
    projected = trace["context"]["projected"]
    if projected:
        last = projected[-1]
        lines.append(f"\n最后一次注入的上下文字段（{len(last['fields'])}）："
                     + ", ".join(last["fields"][:40]))
        if last["omitted"]:
            lines.append("  省略：" + ", ".join(last["omitted"][:20]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--runtime", help="local runtime.json (personal preview, etc.)")
    where.add_argument("--database-url")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--run", type=UUID, action="append", help="run id; may repeat")
    what.add_argument("--slowest", type=int, metavar="N",
                      help="rank the last runs since --since by active time")
    parser.add_argument("--since", default="2026-12-01")
    parser.add_argument("--scan", type=int, default=200, help="runs scanned by --slowest")
    parser.add_argument("--tenant")
    parser.add_argument("--json", action="store_true")
    arguments = parser.parse_args(argv)
    engine = connect(arguments)
    if arguments.run:
        found = traces(engine, arguments.run)
        if arguments.json:
            print(json.dumps(found if len(found) > 1 else found[0], ensure_ascii=False, indent=2))
        else:
            print("\n\n".join(render(t) for t in found))
        return
    found = traces(engine, recent(engine, arguments.since, arguments.scan, arguments.tenant))
    found.sort(key=lambda t: t["time"]["active_ms"] or 0, reverse=True)
    rows = found[: arguments.slowest]
    if arguments.json:
        print(json.dumps([{"run": t["run"], "summary": t["summary"], "time": t["time"],
                           "findings": t["findings"][:3]} for t in rows],
                         ensure_ascii=False, indent=2))
        return
    for t in rows:
        top = t["findings"][0]["message"] if t["findings"] else "—"
        print(f"{t['run']['run_id']}  {t['run']['status']:<9} 活动 "
              f"{_s(t['time']['active_ms']):>7}  模型 {t['summary']['model_calls']} 次 "
              f"{_s(t['time']['model_ms']):>7}  工具 {t['summary']['tool_calls']:>2}  {top}")


if __name__ == "__main__":
    main()
