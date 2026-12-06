"""Weekly P250 measures of how much 小Pai does without stopping the person (read only).

P250 replaced "how many items wait for review" with four weekly measures; this script
reads them from stored facts, per ISO week of the run's creation:

- direct: writes 小Pai completed without a card. ``instructed`` are generic candidates of
  an operation on the D816 closed list whose request key got its receipt before the Run's
  next event, i.e. inside the tool call that proposed it (a card confirmed on the page
  can only follow the reply). ``automatic``
  are T0 writes, the tool calls that carry a receipt (T1 candidates have no tool-call row,
  only their candidate event).
- card share: among the requester's own conversation turns that wrote or proposed a
  write, the share that still showed at least one confirmation card: a candidate event
  not adopted that way, whatever the person did with it later. Target ≤ 10 %.
- undo rate: among instructed writes, the share taken back since: the Run was reverted,
  the task was stepped back (the next version is a ``work.task.revise`` returning it to
  the state before the adopted step), or the memo was retired or withdrawn after the
  adopted revision. Automatic writes count as undone only when their Run was reverted.
  Target ≤ 5 %.
- exceptions: the cards the person had to handle, all triggers included.

Conversation turns are runs with ``trigger = conversation`` whose requester is a human
and that are not DingTalk runs. The database is never written; the transaction is read
only.

Usage:

    server/.venv/bin/python tools/xiaopai_p250_metrics.py \
        --runtime .local/personal-preview/runtime.json --since 2026-12-01
    server/.venv/bin/python tools/xiaopai_p250_metrics.py --database-url "$URL" --json
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARD_TARGET = 0.10
UNDO_TARGET = 0.05

CANDIDATE_TYPES = ("domain_candidate", "claim_candidate", "category_candidate",
                   "snapshot_candidate", "verification_candidate")
ROWS = """
with runs as (
  select r.id, r.tenant_id, r.requester_id, r.reverted_at is not null as reverted,
         to_char(date_trunc('week', r.created_at), 'IYYY-"W"IW') as week,
         (r.trigger = 'conversation' and p.kind = 'human'
          and coalesce(r.versions->>'dingtalk', '') in ('', 'false', 'null')) as conversation
  from agent_runs r
  join principals p on p.tenant_id = r.tenant_id and p.id = r.requester_id
  where r.created_at >= :since
    and (cast(:tenants as text[]) is null or r.tenant_id::text = any(cast(:tenants as text[])))
), offered as (
  select runs.*, e.body->'command'->>'operation' as operation, a.id as receipt_id,
         -- Adopted inside the same tool call: the receipt precedes the Run's next event.
         -- A card confirmed on the page can only follow the reply.
         e.body->>'kind' = 'generic'
         and e.body->'command'->>'operation' = any(cast(:direct as text[]))
         and a.created_at <= coalesce((
           select min(n.created_at) from agent_run_events n
           where n.tenant_id = e.tenant_id and n.run_id = e.run_id and n.sequence > e.sequence
         ), 'infinity') as instructed
  from agent_run_events e
  join runs on runs.tenant_id = e.tenant_id and runs.id = e.run_id
  left join request_keys k
    on k.tenant_id = e.tenant_id and k.actor_id = runs.requester_id
   and k.key = e.body->'command'->>'idempotency_key'
  left join action_receipts a on a.tenant_id = k.tenant_id and a.id = k.receipt_id
  where e.body->>'type' = any(cast(:types as text[]))
)
select week, id::text as run_id, conversation, reverted,
       coalesce(operation, '(其他候选)') as tool,
       coalesce(instructed, false) as instructed, false as automatic,
       coalesce(instructed, false) and (
         -- step_back: the next version is a revise that returns the task to the state it
         -- had before the adopted step (an edit keeps the state; the stored command drops
         -- the payload's action).
         exists (
           select 1 from work_task_versions adopted
           join work_task_versions before
             on before.tenant_id = adopted.tenant_id and before.id = adopted.previous_id
           join work_task_versions back
             on back.tenant_id = adopted.tenant_id and back.previous_id = adopted.id
           where adopted.tenant_id = offered.tenant_id and adopted.receipt_id = offered.receipt_id
             and back.operation = 'work.task.revise' and back.state = before.state
             and back.state <> adopted.state
         )
         or exists (
           select 1 from scope_note_versions s
           join scope_note_versions later
             on later.tenant_id = s.tenant_id and later.note_id = s.note_id
            and later.revision > s.revision and later.lifecycle in ('retired', 'withdrawn')
           where s.tenant_id = offered.tenant_id and s.receipt_id = offered.receipt_id
         )
       ) as stepped_back
from offered
union all
select runs.week, runs.id::text, runs.conversation, runs.reverted, c.tool,
       false, true, false
from agent_tool_calls c join runs on runs.tenant_id = c.tenant_id and runs.id = c.run_id
where c.receipt_id is not null
"""


def direct_operations():
    """The closed list of operations that may be adopted on instruction (D816)."""
    from pdos_next.agent.domain_bindings.instructed_direct import OPERATIONS

    return sorted(OPERATIONS)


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


def collect(engine, since, tenants=None):
    from sqlalchemy import text

    with engine.connect() as connection:
        connection.execute(text("set transaction read only"))
        target = connection.execute(
            text("select current_database(), inet_server_port()")
        ).one()
        params = {"since": since, "tenants": list(tenants) if tenants else None}
        rows = connection.execute(
            text(ROWS), {**params, "types": list(CANDIDATE_TYPES), "direct": direct_operations()}
        ).mappings().all()
        connection.rollback()
    return tuple(target), [dict(row) for row in rows]


def _rate(part, whole):
    return round(part / whole, 3) if whole else None


def summarize(rows):
    """Per week: direct writes, card share of writing conversation turns, undo rate."""
    weeks = defaultdict(lambda: {
        "instructed": 0, "automatic": 0, "instructed_undone": 0, "automatic_undone": 0,
        "exceptions": 0, "writing_turns": set(), "card_turns": set(),
        "instructed_by_tool": defaultdict(int),
    })
    for row in rows:
        week = weeks[row["week"]]
        card = not row["instructed"] and not row["automatic"]
        if row["instructed"]:
            week["instructed"] += 1
            week["instructed_by_tool"][row["tool"]] += 1
            week["instructed_undone"] += bool(row["reverted"] or row["stepped_back"])
        elif row["automatic"]:
            week["automatic"] += 1
            week["automatic_undone"] += bool(row["reverted"])
        if card:
            week["exceptions"] += 1
        if row["conversation"] and (card or row["instructed"] or row["automatic"]):
            week["writing_turns"].add(row["run_id"])
            if card:
                week["card_turns"].add(row["run_id"])
    report = []
    for name in sorted(weeks):
        week = weeks[name]
        writing, cards = len(week["writing_turns"]), len(week["card_turns"])
        report.append({
            "week": name,
            "direct": week["instructed"] + week["automatic"],
            "instructed": week["instructed"],
            "automatic": week["automatic"],
            "instructed_by_tool": dict(sorted(week["instructed_by_tool"].items())),
            "writing_turns": writing,
            "card_turns": cards,
            "card_share": _rate(cards, writing),
            "instructed_undone": week["instructed_undone"],
            "undo_rate": _rate(week["instructed_undone"], week["instructed"]),
            "automatic_undone": week["automatic_undone"],
            "exceptions": week["exceptions"],
        })
    return report


def _percent(value):
    return "—" if value is None else f"{value:.1%}"


def render(report, target, since):
    lines = [
        f"# 小Pai P250 周度量 · {target[0]}:{target[1]} · 自 {since}", "",
        f"目标：出确认卡的对话轮 ≤ {CARD_TARGET:.0%}；"
        f"按指示直接办理的撤销率 ≤ {UNDO_TARGET:.0%}。", "",
        "| 周 | 直接完成（按指示 / 自动） | 写入对话轮 | 出卡对话轮占比 "
        "| 按指示撤销率 | 你处理的例外 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for week in report:
        share, undo = week["card_share"], week["undo_rate"]
        share_flag = " ⚠" if share is not None and share > CARD_TARGET else ""
        undo_flag = " ⚠" if undo is not None and undo > UNDO_TARGET else ""
        lines.append(
            f"| {week['week']} | {week['direct']}（{week['instructed']} / {week['automatic']}） "
            f"| {week['writing_turns']} | {_percent(share)}{share_flag} "
            f"| {_percent(undo)}{undo_flag} | {week['exceptions']} |"
        )
    if not report:
        lines.append("| — | 这段时间没有写入或候选 | | | | |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--runtime", help="local environment runtime.json (marker verified)")
    source.add_argument("--database-url", help="explicit database URL")
    parser.add_argument("--since", default="2026-01-01", help="runs created on or after (date)")
    parser.add_argument("--tenant", action="append", help="only this tenant id (repeatable)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    arguments = parser.parse_args(argv)
    target, rows = collect(connect(arguments), arguments.since, arguments.tenant)
    report = summarize(rows)
    if arguments.json:
        print(json.dumps({"target": target, "since": arguments.since, "weeks": report},
                         ensure_ascii=False, indent=2))
    else:
        print(render(report, target, arguments.since))


if __name__ == "__main__":
    main()
