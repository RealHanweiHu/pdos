"""Per-run call sequence from the isolated pdos_test ledger (read-only)."""
import glob, json, subprocess, sys
folder = sys.argv[1]
SEARCH = {"assistant.search", "evidence.search", "category.knowledge.list", "category.parameters.list", "memory.search"}
rows = []
for path in sorted(glob.glob(f"{folder}/[AB]/*.json")):
    o = json.load(open(path))
    sql = ("begin read only; select coalesce(json_agg(json_build_object('tool',tool,'state',state,'err',error_code,"
           "'n', case when jsonb_typeof(result->'items')='array' then jsonb_array_length(result->'items') end,"
           "'cov', result->'coverage'->>'status') order by created_at, call_key),'[]') "
           f"from agent_tool_calls where run_id='{o['run_id']}'; commit;")
    out = subprocess.run(["docker", "exec", "pdos-next-test-20261002-faaae1ae", "psql", "-U", "postgres", "-d", "pdos_test",
                          "-Atc", sql], capture_output=True, text=True).stdout.splitlines()
    calls = json.loads(next(line for line in out if line.startswith("[")))
    seq, models = [], 0
    for c in calls:
        if c["tool"] == "model":
            models += 1; seq.append("|M")
        else:
            mark = "x" if c["err"] or c["state"] != "completed" else ("0" if c["n"] == 0 else ("+" if c["n"] else ""))
            seq.append(f"{c['tool'].split('.')[-1] if c['tool'] not in SEARCH else c['tool']}{mark}")
    summary = (o.get("answer") or "")
    rows.append({"arm": o["arm"], "probe": o["probe"], "repeat": o["repeat"], "status": o["status"], "seconds": o["seconds"],
                 "tokens": o["used_tokens"], "model_calls": models, "stalled_stop": "连续几轮" in summary,
                 "sequence": " ".join(seq), "answer": summary[:160]})
json.dump(rows, open(f"{folder}/rounds.json", "w"), ensure_ascii=False, indent=1)
for r in rows: print(r["arm"], r["probe"], r["repeat"], r["status"], r["model_calls"], r["seconds"], r["tokens"], r["stalled_stop"], "\n   ", r["sequence"])
