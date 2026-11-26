"""Print a line whenever the D681 run's state, model-call count or cost changes (read-only)."""
import json
import time
from pathlib import Path

import psycopg

PREVIEW = Path("/Users/huhanwei/Developer/ai-native-R&D-platform/.local/personal-preview")
RUN = "993ff345-8754-463b-998c-c8f26a23c033"
state = json.loads((PREVIEW / "runtime.json").read_text())
last = None
deadline = time.time() + 3 * 3600
while time.time() < deadline:
    try:
        with psycopg.connect(state["admin_url"].replace("+psycopg", ""), connect_timeout=3) as c:
            c.execute("SET TRANSACTION READ ONLY")
            run_state, used = c.execute("select state, used_tokens from agent_runs where id=%s",
                                        (RUN,)).fetchone()
            calls, cost, pending = c.execute(
                """select count(*) filter (where tool='model'),
                          coalesce(sum(cost_charged_micro_usd), 0),
                          count(*) filter (where tool='model' and state not in ('completed','failed'))
                   from agent_tool_calls where run_id=%s""", (RUN,)).fetchone()
        now = (run_state, calls, cost)
        if now != last:
            print(time.strftime("%H:%M:%S"), run_state, "model_calls", calls, "in_flight", pending,
                  "used", used, "usd", round(cost / 1e6, 4), flush=True)
            last = now
        if run_state in {"completed", "partial", "failed", "cancelled", "reverted",
                         "waiting_input", "needs_input"}:
            break
    except Exception as error:  # a transient DB hiccup must not end the watch
        print(time.strftime("%H:%M:%S"), "watch error", type(error).__name__, flush=True)
    time.sleep(15)
print("watch ended", flush=True)
