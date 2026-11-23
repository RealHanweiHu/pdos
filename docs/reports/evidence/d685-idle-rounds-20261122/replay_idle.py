"""Replay recorded tool results through idle_progress: where would the stop fire? No provider calls."""
import glob, json, subprocess, sys
from types import SimpleNamespace
root = "/Users/huhanwei/Developer/ai-native-R&D-platform"
sys.path[:0] = [f"{root}/server", f"{root}/packages/pdos-agent-runtime/src"]
from pdos_next.agent.kernel.context_runtime import idle_progress
from pdos_next.agent.domain_bindings.search_progress import source_keys
STALL = 3
out = []
for folder in sys.argv[1:]:
    for path in sorted(glob.glob(f"{folder}/[AB]/*.json")):
        o = json.load(open(path))
        sql = ("begin read only; select coalesce(json_agg(json_build_object('tool',tool,'state',state,'err',error_code,'args',execution_binding,'result',result) order by created_at, call_key),'[]') "
               f"from agent_tool_calls where run_id='{o['run_id']}'; commit;")
        lines = subprocess.run(["docker","exec","pdos-next-test-20261002-faaae1ae","psql","-U","postgres","-d","pdos_test","-Atc",sql],capture_output=True,text=True).stdout.splitlines()
        calls = json.loads(next(l for l in lines if l.startswith("[")))
        rounds, current = [], None
        for c in calls:
            if c["tool"] == "model":
                current = []; rounds.append(current)
            elif current is not None:
                current.append(c)
        progress, stop_at = {}, None
        for index, batch in enumerate(rounds, 1):
            if not batch: continue
            fakes = [SimpleNamespace(id=str(i), name=c["tool"], arguments={}) for i, c in enumerate(batch)]
            answers = {str(i): (c["result"] if c["state"] == "completed" and not c["err"] else {"error": {"code": c["err"] or c["state"]}}) for i, c in enumerate(batch)}
            progress = idle_progress(progress, fakes, answers, source_keys)
            if progress["idle_rounds"] >= STALL and stop_at is None:
                stop_at = index + 1  # the next model call is the last
        actual = len(rounds)
        out.append((folder.split("/")[-1][5:17], o["arm"], o["probe"], o["repeat"], actual, stop_at))
for row in out:
    folder, arm, probe, rep, actual, stop = row
    print(f"{folder:14} {arm} {probe} r{rep}: actual {actual:2} model calls; stop would make call {stop or '-'} the last")
