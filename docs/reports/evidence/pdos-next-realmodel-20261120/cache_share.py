"""Cache-read share and first-call hits per arm, from the server's context_observed events.

usage: cache_share.py <env.json> <output dir> [<output dir> ...]
"""
import collections
import glob
import json
import sys

from sqlalchemy import create_engine, text

from pdos_next.agent.kernel.models import AgentEvent

T = AgentEvent.__table__.fullname
engine = create_engine(json.load(open(sys.argv[1]))["MIGRATION_DATABASE_URL"])
for folder in sys.argv[2:]:
    total = collections.defaultdict(collections.Counter)
    with engine.connect() as c:
        for path in glob.glob(f"{folder}/[A-Z]/*.json"):
            obs = json.load(open(path))
            runs = [*(t["run_id"] for t in obs.get("before", [])), obs.get("run_id")]
            for run in filter(None, runs):
                first = True
                for (body,) in c.execute(text(
                        f"select body from {T} where run_id=:r and body->>'type'='context_observed' "
                        "order by sequence"), {"r": run}):
                    t = total[obs["arm"]]
                    inp = body.get("actual_input_tokens") or 0
                    read = (body.get("cache") or {}).get("read_tokens") or 0
                    t["input"] += inp
                    t["read"] += read
                    t["calls"] += 1
                    if first:
                        t["first_calls"] += 1
                        t["first_hit"] += 1 if inp and read / inp > .5 else 0
                        first = False
                    if (body.get("cleanup") or {}).get("applied"):
                        t["cleanups"] += 1
                    if body.get("reductions"):
                        t["reductions"] += 1
    print(folder.rstrip("/").split("/")[-1])
    for arm in sorted(total):
        t = total[arm]
        print(f"  {arm}: calls {t['calls']}, input {t['input']}, cache read {t['read']} "
              f"({100 * t['read'] / max(t['input'], 1):.1f}%), not cached {t['input'] - t['read']}, "
              f"first calls hit {t['first_hit']}/{t['first_calls']}, "
              f"cleanups {t['cleanups']}, reductions {t['reductions']}")
