"""D681: start ONE A3 first-plan retry on the personal preview (owner's own session).

Reads ids read-only from the preview DB, then POSTs the retry once. Never prints the token.
"""
import json
import sys
from pathlib import Path

import httpx
import psycopg

ROOT = Path("/Users/huhanwei/Developer/ai-native-R&D-platform")
PREVIEW = ROOT / ".local/personal-preview"
API = "http://127.0.0.1:8901"
PROJECT_PREFIX = "d46d6312"
EXPECTED_PREVIOUS = "bd078f1c"

state = json.loads((PREVIEW / "runtime.json").read_text())
account = json.loads((PREVIEW / "account.json").read_text())
with psycopg.connect(state["admin_url"].replace("+psycopg", ""), connect_timeout=3) as c:
    c.execute("SET TRANSACTION READ ONLY")
    assert c.execute("select marker::text from environment_guard").fetchone()[0] == state["marker"]
    project, category, product, owner, revision, plan = c.execute(
        """select id, category_id, product_id, owner_id, revision, current_plan_id
           from projects where id::text like %s""", (PROJECT_PREFIX + "%",)).fetchone()
    latest, latest_state = c.execute(
        "select id, state from agent_runs where project_id=%s order by created_at desc limit 1",
        (project,)).fetchone()
assert str(owner) == account["person"], "account is not the project owner"
assert plan is None, "project already has a plan"
assert str(latest).startswith(EXPECTED_PREVIOUS) and latest_state == "failed", (
    f"latest run is {str(latest)[:8]} {latest_state}; refusing to start")
if "--go" not in sys.argv:
    print("dry run ok:", str(project)[:8], "revision", revision, "previous", str(latest)[:8])
    sys.exit(0)
response = httpx.post(
    f"{API}/v1/categories/{category}/products/{product}/projects/{project}/npi/retry",
    json={"expected_project_revision": revision, "previous_run_id": str(latest)},
    headers={"Authorization": f"Bearer {account['token']}"}, timeout=30)
print("status", response.status_code)
body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
run = body.get("run") or body
print(json.dumps({k: run.get(k) for k in ("id", "state", "status", "run_id") if k in run},
                 ensure_ascii=False) if isinstance(run, dict) else str(body)[:300])
if response.status_code >= 400:
    print(str(body)[:500])
