"""Read-only health report of 小Pai's tool calls and run outcomes (D834).

Counts, per tool, how many calls started, returned, and failed (by code, reason and
whether the arguments or a domain check were at fault), and per run and skill how many
ended completed, partial or failed, how often a person was asked for input, and how
many candidates were offered.

With ``--candidates`` it also says what became of each reviewable candidate (D836):
adopted, still pending, set aside (the person archived the run in the inbox), cancelled
or unavailable. These states come from the run page's own projection
(``domain_candidates.read``), read as the run's requester under row security, so the
report and the page agree; category candidates count as adopted by their
``category_adopted`` event. Evidence-claim candidates have their own flow and are only
counted as offered.

Failures are only recorded as ``tool_failed`` events from D834 on. For older runs a
call that started and never returned is shown as "unaccounted": it may have failed,
or it may be an isolated subtask whose return was never recorded.

Usage (the database is never written; the transaction is read only):

    server/.venv/bin/python tools/xiaopai_tool_health.py \
        --runtime .local/personal-preview/runtime.json --since 2026-12-01
    server/.venv/bin/python tools/xiaopai_tool_health.py --database-url "$URL" --json
    server/.venv/bin/python tools/xiaopai_tool_health.py \
        --runtime .local/personal-preview/runtime.json --since 2026-12-01 --candidates
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EVENTS = """
with e as (
  select e.run_id, e.body,
         -- An isolated subtask's step is a "<profile>_child" event naming its own type.
         case when e.body->>'type' like '%\\_child' and e.body ? 'event_type'
              then e.body->>'event_type' else e.body->>'type' end as kind,
         e.body->>'type' like '%\\_child' as child
  from agent_run_events e join agent_runs r on r.id = e.run_id and r.tenant_id = e.tenant_id
  where r.created_at >= :since
    and (cast(:tenants as text[]) is null or r.tenant_id::text = any(cast(:tenants as text[])))
)
select run_id::text, kind,
       case when child then (body->>'tool') || ' [子任务]' else body->>'tool' end,
       body->>'call_id', body->>'target', body->>'code', body->>'reason_key',
       body->>'origin', body->>'next_step', body->>'key', body->'fields'
from e
where kind in ('tool_started', 'tool_finished', 'tool_failed', 'skill_loaded',
               'needs_input', 'context_incomplete', 'domain_candidate',
               'claim_candidate', 'category_candidate', 'category_adopted')
"""
RUNS = """
select id::text, state, error_code, reverted_at is not null, trigger
from agent_runs where created_at >= :since
  and (cast(:tenants as text[]) is null or tenant_id::text = any(cast(:tenants as text[])))
"""
CANDIDATES = ("domain_candidate", "claim_candidate", "category_candidate")
# States a person has had the chance to act on; "unavailable" and "unreadable" are not.
DECIDED = ("adopted", "pending", "set_aside", "cancelled")


def connect(arguments):
    """The admin engine for the counts, and the application engine for candidate states."""
    from sqlalchemy import create_engine

    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "server")]
    if arguments.database_url:
        engine = create_engine(arguments.database_url)
        return engine, engine
    import local_environment as local

    local.STATE = Path(arguments.runtime).resolve()
    environment = local.environment(local.verified(local.read_state()))
    url = environment.get("TEST_ADMIN_DATABASE_URL") or environment.get("TEST_DATABASE_URL")
    if not url:
        raise SystemExit("The runtime file names no database.")
    application = environment.get("DATABASE_URL") or url
    return create_engine(url), create_engine(application)


REVIEWABLE = """
select distinct r.id, r.tenant_id, r.requester_id, r.category_id
from agent_runs r join agent_run_events e on e.run_id = r.id and e.tenant_id = r.tenant_id
where r.created_at >= :since
  and (cast(:tenants as text[]) is null or r.tenant_id::text = any(cast(:tenants as text[])))
  and e.body->>'type' in ('domain_candidate', 'snapshot_candidate', 'verification_candidate')
"""


def candidate_outcomes(admin, application, since, tenants=None):
    """Per run, the run page's own candidate states, read as the run's requester (D836)."""
    from pdos_next.agent.domain_bindings.domain_candidates import read
    from pdos_next.agent.session.models import AgentRun
    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import Context
    from pdos_next.domain.my_work.inbox.models import InboxState
    from pdos_next.errors import DomainError
    from sqlalchemy import select, text

    params = {"since": since, "tenants": list(tenants) if tenants else None}
    with admin.connect() as connection:
        connection.execute(text("set transaction read only"))
        runs = connection.execute(text(REVIEWABLE), params).all()
        connection.rollback()
    outcomes = {}
    for run_id, tenant, requester, category in runs:
        states = Counter()
        try:
            with tenant_session(application, tenant, actor_id=requester,
                                requester_id=requester, category_id=category,
                                read_snapshot=True) as session:
                run = session.get(AgentRun, run_id)
                ctx = Context(tenant, requester, requester, category_id=category)
                after = 0
                while after is not None:
                    page = read(session, ctx, run, after=after, page_size=200)
                    states.update(item.get("state", "unavailable") for item in page["items"])
                    after = page["next_cursor"]
                archived = session.scalar(
                    select(InboxState.archived)
                    .where(InboxState.tenant_id == tenant, InboxState.owner_id == requester,
                           InboxState.kind == "run", InboxState.target_id == run_id)
                    .order_by(InboxState.revision.desc()).limit(1)
                )
                if archived and states["pending"]:
                    states["set_aside"] += states.pop("pending")
        except DomainError:
            states["unreadable"] += 1
        outcomes[str(run_id)] = states
    return outcomes


def collect(engine, since, tenants=None):
    from sqlalchemy import text

    with engine.connect() as connection:
        connection.execute(text("set transaction read only"))
        target = connection.execute(
            text("select current_database(), inet_server_port()")
        ).one()
        params = {"since": since, "tenants": list(tenants) if tenants else None}
        events = connection.execute(text(EVENTS), params).all()
        runs = connection.execute(text(RUNS), params).all()
        connection.rollback()
    return tuple(target), events, runs


def summarize(events, runs, outcomes=None):
    started, returned, failed = {}, set(), {}
    skills, asked, incomplete, offered = defaultdict(set), set(), set(), Counter()
    categories, adopted_categories = Counter(), Counter()
    for (run, kind, tool, call, target, code, reason, origin, step, skill, fields) in events:
        key = (run, call)
        if kind == "tool_started":
            started[key] = tool
        elif kind == "tool_finished":
            returned.add(key)
        elif kind == "tool_failed":
            failed[key] = (tool, target, code, reason, origin, step, fields)
        elif kind == "skill_loaded" and skill:
            skills[run].add(skill)
        elif kind == "needs_input":
            asked.add(run)
        elif kind == "context_incomplete":
            incomplete.add(run)
        elif kind in CANDIDATES:
            offered[run] += 1
            if kind == "category_candidate":
                categories[run] += 1
        elif kind == "category_adopted":
            adopted_categories[run] += 1

    tools = defaultdict(lambda: {"started": 0, "returned": 0, "failed": 0,
                                 "refused_before_start": 0, "unaccounted": 0,
                                 "stopped": 0, "reasons": Counter()})
    for key, tool in started.items():
        row = tools[tool]
        row["started"] += 1
        if key in returned:
            row["returned"] += 1
        elif key not in failed:
            row["unaccounted"] += 1
    for key, (tool, target, code, reason, origin, step, fields) in failed.items():
        row = tools[tool]
        row["failed"] += 1
        if key not in started:
            row["refused_before_start"] += 1
        if step == "stop":
            row["stopped"] += 1
        label = "/".join(part for part in (code, reason, origin) if part) or "unknown"
        if fields:
            label += " " + ",".join(fields)
        row["reasons"][f"{target}: {label}" if target else label] += 1
    tool_rows = []
    for tool, row in tools.items():
        attempts = row["started"] + row["refused_before_start"]
        # An unaccounted call counts against the rate: it may have failed unrecorded.
        settled = row["returned"] + row["failed"] + row["unaccounted"]
        tool_rows.append({
            "tool": tool, "attempts": attempts, **{k: v for k, v in row.items()
                                                    if k != "reasons"},
            "success_rate": round(row["returned"] / settled, 3) if settled else None,
            "top_reasons": row["reasons"].most_common(5),
        })
    tool_rows.sort(key=lambda r: (-(r["failed"] + r["unaccounted"]), -r["attempts"]))

    states = Counter(state for _, state, *_ in runs)
    errors = Counter(code for _, _, code, *_ in runs if code)
    per_skill = defaultdict(Counter)
    for run, state, _, reverted, _ in runs:
        for skill in skills.get(run, {"(no skill)"}):
            per_skill[skill]["runs"] += 1
            per_skill[skill][state] += 1
            per_skill[skill]["needs_input"] += run in asked
            per_skill[skill]["context_incomplete"] += run in incomplete
            per_skill[skill]["reverted"] += bool(reverted)
            per_skill[skill]["candidates_offered"] += offered.get(run, 0)
    run_ids = {run for run, *_ in runs}
    review = None
    if outcomes is not None:
        review = Counter()
        for run in run_ids:
            review.update(outcomes.get(run, Counter()))
            review["adopted"] += min(adopted_categories[run], categories[run])
            review["pending"] += max(categories[run] - adopted_categories[run], 0)
        for run, _state, *_ in runs:
            for skill in skills.get(run, {"(no skill)"}):
                found = Counter(outcomes.get(run, Counter()))
                found["adopted"] += min(adopted_categories[run], categories[run])
                per_skill[skill]["adopted"] += found["adopted"]
                waiting = max(categories[run] - adopted_categories[run], 0)
                per_skill[skill]["reviewable"] += sum(found[key] for key in DECIDED) + waiting
    return {
        "runs": {
            "total": len(runs), "states": dict(states), "error_codes": dict(errors.most_common(10)),
            "needs_input": len(asked & run_ids), "context_incomplete": len(incomplete & run_ids),
            "reverted": sum(bool(reverted) for _, _, _, reverted, _ in runs),
            "candidates_offered": sum(offered[r] for r in run_ids),
        },
        "skills": {key: dict(value) for key, value in sorted(
            per_skill.items(), key=lambda item: -item[1]["runs"])},
        "candidates": None if review is None else {
            **dict(review),
            "adoption_rate": round(review["adopted"] / sum(review[k] for k in DECIDED), 3)
            if sum(review[k] for k in DECIDED) else None,
        },
        "tools": tool_rows,
        "telemetry_complete": any(kind == "tool_failed" for _, kind, *_ in events)
        or not started,
    }


def render(report, target, since):
    lines = [f"# 小Pai 工具健康 · {target[0]}:{target[1]} · 自 {since}", ""]
    runs = report["runs"]
    lines.append(
        f"运行 {runs['total']}：" + "、".join(f"{k} {v}" for k, v in sorted(runs["states"].items()))
        + f"；要求补充 {runs['needs_input']}，上下文不完整 {runs['context_incomplete']}，"
        f"撤回 {runs['reverted']}；候选 {runs['candidates_offered']}"
    )
    if runs["error_codes"]:
        lines.append("运行错误码：" + "、".join(f"{k} {v}" for k, v in runs["error_codes"].items()))
    review = report.get("candidates")
    if review is not None:
        rate = "—" if review["adoption_rate"] is None else f"{review['adoption_rate']:.0%}"
        names = {"adopted": "已采纳", "pending": "待处理", "set_aside": "已忽略",
                 "cancelled": "已取消", "unavailable": "不可用", "unreadable": "运行不可读"}
        lines.append(
            f"候选去向（D836，与运行页同一投影）：采纳率 {rate}；"
            + "、".join(f"{names.get(k, k)} {v}" for k, v in review.items()
                       if k != "adoption_rate" and v)
        )
    if not report["telemetry_complete"]:
        lines.append("注意：这段时间没有 tool_failed 事件（D834 之前），"
                     "“未结”含失败与未记返回的子任务。")
    lines += ["", "| 工具 | 尝试 | 返回 | 失败 | 未启动即拒 | 判停 | 未结 | 成功率 | 主要原因 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for row in report["tools"]:
        rate = "—" if row["success_rate"] is None else f"{row['success_rate']:.0%}"
        reasons = "；".join(f"{label} ×{count}" for label, count in row["top_reasons"])
        lines.append(
            f"| {row['tool']} | {row['attempts']} | {row['returned']} | {row['failed']} | "
            f"{row['refused_before_start']} | {row['stopped']} | {row['unaccounted']} | "
            f"{rate} | {reasons} |"
        )
    lines += ["", "| 技能 | 运行 | 完成 | 部分 | 失败 | 要求补充 | 候选 | 采纳/可评 |",
              "|---|---|---|---|---|---|---|---|"]
    for skill, row in report["skills"].items():
        adopted = (f"{row.get('adopted', 0)}/{row['reviewable']}"
                   if row.get("reviewable") else "—")
        lines.append(
            f"| {skill} | {row['runs']} | {row.get('completed', 0)} | {row.get('partial', 0)} | "
            f"{row.get('failed', 0)} | {row['needs_input']} | {row['candidates_offered']} | "
            f"{adopted} |"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--runtime", help="local environment runtime.json (marker verified)")
    source.add_argument("--database-url", help="explicit database URL")
    parser.add_argument("--since", default="2026-01-01", help="runs created on or after (date)")
    parser.add_argument("--tenant", action="append", help="only this tenant id (repeatable)")
    parser.add_argument("--candidates", action="store_true",
                        help="also read each reviewable candidate's state (slower)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    arguments = parser.parse_args(argv)
    admin, application = connect(arguments)
    target, events, runs = collect(admin, arguments.since, arguments.tenant)
    outcomes = (candidate_outcomes(admin, application, arguments.since, arguments.tenant)
                if arguments.candidates else None)
    report = summarize(events, runs, outcomes)
    if arguments.json:
        print(json.dumps({"target": target, "since": arguments.since, **report},
                         ensure_ascii=False, indent=2, default=str))
    else:
        print(render(report, target, arguments.since))


if __name__ == "__main__":
    main()
