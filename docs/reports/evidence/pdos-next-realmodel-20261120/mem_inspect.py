"""Server-side records for evaluation conversations, read from this task's own test database.

usage: mem_inspect.py <env.json> <output dir>   -> writes <output dir>/server-records.json
For every observation: each turn's memory candidates, void marks, rejected proposals and the
work state the server kept. Nothing here comes from the model's answer text.
"""
import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

from pdos_next.agent.kernel.models import AgentRun
from pdos_next.agent.memory.models import MemoryCandidate, MemoryProposalVoid

env, out = json.load(open(sys.argv[1])), Path(sys.argv[2])
engine = create_engine(env["MIGRATION_DATABASE_URL"])
RUN, CAND, VOID = (m.__table__.fullname for m in (AgentRun, MemoryCandidate, MemoryProposalVoid))
records = []
with engine.connect() as c:
    for path in sorted(out.glob("[A-Z]/*.json")):
        obs = json.loads(path.read_text())
        turns = [*(t["run_id"] for t in obs.get("before", [])), obs.get("run_id")]
        row = {"arm": obs["arm"], "probe": obs["probe"], "repeat": obs["repeat"], "turns": []}
        for position, run_id in enumerate(turns):
            if not run_id:
                row["turns"].append(None)
                continue
            versions = c.execute(text(f"select versions from {RUN} where id=:r"),
                                 {"r": run_id}).scalar() or {}
            state = versions.get("work_state") or {}
            proposals = versions.get("work_state_proposals") or {}
            row["turns"].append({
                "position": position, "run_id": run_id,
                "candidates": [dict(r._mapping) for r in c.execute(text(
                    f"select origin, kind, text, trigger, prompt_version from {CAND} "
                    "where run_id=:r order by created_at"), {"r": run_id})],
                "void_marked": bool(c.execute(text(
                    f"select count(*) from {VOID} where run_id=:r"), {"r": run_id}).scalar()),
                "rejected": [item.get("reason") for item in proposals.get("rejected", [])],
                "work_state": {key: state.get(key) for key in
                               ("constraints", "pending", "focus", "unfinished", "root_goal")
                               if key in state},
                "work_state_keys": sorted(state),
            })
        records.append(row)
(out / "server-records.json").write_text(json.dumps(records, ensure_ascii=False, indent=1) + "\n")
print(len(records), "observations ->", out / "server-records.json")
