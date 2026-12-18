"""Re-pair the W19 timings. Require a verified, read-only preview connection."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from analyze import stats
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
import xiaopai_trace

assert os.environ.get("PGOPTIONS") == "-c default_transaction_read_only=on"
engine = xiaopai_trace.connect(SimpleNamespace(runtime=sys.argv[1], database_url=None))
assert (engine.url.host, engine.url.port, engine.url.database) == ("127.0.0.1", 65166, "pdos_test")
# The server computes adjacent durations, without returning run identifiers, dates or payloads.
query = """
with recent as (
    select id,state from agent_runs where created_at >= '2026-11-28'
    order by created_at desc limit 600
), finished as (
    select id from recent where state in ('completed','partial')
), focus as (
    select e.run_id, e.sequence, e.created_at, e.body->>'type' as kind,
           coalesce(e.body#>>'{latency,total_ms}', c.result#>>'{timing,total_ms}')::int as provider,
           e.body->>'isolation' as isolation
    from agent_run_events e join finished f on f.id=e.run_id
    left join agent_tool_calls c on e.run_id=c.run_id
        and e.body->>'model_call_id'=c.id::text and c.tool='model'
    where e.body->>'type' in ('model_started','egress_checked','context_observed','tool_started',
                              'model_resent','model_failover','node_span')
), events as (
    select e.*, lag(kind,2) over w as prev2, lag(kind) over w as prev,
           lag(e.created_at) over w as t1, lag(e.created_at,2) over w as t0,
           e.sequence-lag(e.sequence,2) over w as distance,
           count(*) filter (where kind='model_started') over (partition by e.run_id) as calls,
           count(*) filter (where kind='tool_started') over (partition by e.run_id) as tools,
           count(*) filter (where kind='model_resent') over (partition by e.run_id) as resends,
           count(*) filter (where kind='node_span') over (partition by e.run_id) as nodes
    from focus e
    window w as (partition by e.run_id order by e.sequence)
)
select (select count(*) from finished) as n, calls,tools,resends,nodes,distance,isolation,
       extract(epoch from (t1-t0))*1000 as before_egress,
       extract(epoch from (created_at-t1))*1000-provider as after_egress
from events where prev2='model_started' and prev='egress_checked'
    and kind='context_observed' and provider is not null
order by calls,tools,before_egress
"""
with engine.connect() as c:
    c.execute(text("SET TRANSACTION READ ONLY"))
    assert c.scalar(text("SHOW transaction_read_only")) == "on"
    rows = c.execute(text(query)).all()
    c.rollback()
assert rows and all(r.n == 19 for r in rows)


def group(sample):
    return dict(
        n=len(sample),
        pre_ms=stats([float(r.before_egress) for r in sample]),
        tail_ms=stats([float(r.after_egress) for r in sample]),
        fixed_ms=stats([float(r.before_egress + r.after_egress) for r in sample]),
    )


print(
    json.dumps(
        dict(
            finished=19,
            all=group(rows),
            adjacent_only=group([r for r in rows if r.distance == 2]),
            main=group([r for r in rows if r.isolation == "main"]),
            no_resend=group([r for r in rows if r.resends == 0]),
            two_calls_one_tool=group([r for r in rows if r.calls == 2 and r.tools == 1]),
            with_spans=sum(r.nodes > 0 for r in rows),
            pairs_ms=[[float(r.before_egress), float(r.after_egress)] for r in rows],
        ),
        indent=2,
    )
)
