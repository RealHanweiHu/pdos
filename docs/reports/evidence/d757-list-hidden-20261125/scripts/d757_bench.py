"""D757 step 2: p95 of the Session list, Session runs, history and single read.

Builds synthetic runs whose answers carry real ledger citations (the offline synthetic
provider of test_assistant_pg), then times each read with the new batch source check and
with it switched off (``hidden_runs`` returning nothing), alternating the two per round.
Then withdraws the cited source and times the all-hidden case. Not a repository test.

    D757_OUT=... python -m pytest --rootdir=. -c pyproject.toml -p tests.conftest d757_bench.py -s
"""

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.orm import Session

from pdos_next.agent.enterprise_search import assistant_answer
from pdos_next.core.models import Artifact
from tests.agent.enterprise_search.test_assistant_pg import SyntheticClient, execute, fixture
from tests.agent.enterprise_search.test_retrieval_pg import index, register

SESSIONS = int(os.environ.get("D757_SESSIONS", "20"))
CHAIN = int(os.environ.get("D757_CHAIN", "10"))
ROUNDS = int(os.environ.get("D757_ROUNDS", "40"))
OUT = Path(os.environ["D757_OUT"])


def quantile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def summary(values):
    return {"n": len(values), "p50_ms": round(quantile(values, 0.5), 1),
            "p95_ms": round(quantile(values, 0.95), 1), "max_ms": round(max(values), 1)}


def test_d757_bench(setup):
    statements = []
    event.listen(setup.engine, "before_cursor_execute",
                 lambda *_args, **_kw: statements.append(1))
    identity = register(setup, "漏气历史记录", "更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)
    built = time.perf_counter()
    first = None
    for _ in range(SESSIONS):
        owner, scope, host, _adapter = fixture(setup, SyntheticClient())
        assert execute(owner, scope, host)["status"] == "completed"
        first = first or (owner, scope)
    owner, scope = first
    with owner.store.transaction(scope) as (_session, run):
        session_id = run.session_id
    previous = scope.run_id
    for _ in range(CHAIN):
        owner, scope, host, _adapter = fixture(
            setup, SyntheticClient(), session_id=session_id, continued_from_id=previous
        )
        output = execute(owner, scope, host)
        assert output["status"] == "completed", output
        previous = scope.run_id
    built = time.perf_counter() - built
    routes = {
        "session_list_20": ("/v1/personal/agent-sessions", {"page_size": 20}),
        "session_runs_20": (f"/v1/personal/agent-sessions/{session_id}/runs", {"page_size": 20}),
        "history_50": ("/v1/personal/agent-runs", {"page_size": 50}),
        "single_read": (f"/v1/personal/agent-runs/{previous}", {}),
    }

    def one(route, params):
        statements.clear()
        start = time.perf_counter()
        response = setup.client.get(route, headers=setup.headers, params=params)
        elapsed = (time.perf_counter() - start) * 1000
        assert response.status_code == 200, response.text
        return elapsed, len(statements), response.json()

    def measure(modes):
        timings = {(name, mode): [] for name in routes for mode in modes}
        counts, shapes = {}, {}
        for index_round in range(ROUNDS + 3):
            for name, (route, params) in routes.items():
                for mode in modes:
                    if mode == "off":
                        with patch.object(assistant_answer, "hidden_runs", lambda *_: set()):
                            elapsed, count, body = one(route, params)
                    else:
                        elapsed, count, body = one(route, params)
                    if index_round >= 3:  # warm-up rounds are not counted
                        timings[(name, mode)].append(elapsed)
                    counts[(name, mode)] = count
                    if mode == "on":
                        shapes[name] = body
        return {f"{name}/{mode}": {**summary(values), "sql_statements": counts[(name, mode)]}
                for (name, mode), values in timings.items()}, shapes

    readable, shapes = measure(("on", "off"))
    listed = shapes["session_list_20"]["items"]
    assert len(listed) == min(SESSIONS, 20)
    assert all(item["latest_run"]["status"] == "completed" for item in listed)
    with Session(setup.admin) as session, session.begin():
        session.get(Artifact, identity).status = "withdrawn"
    hidden, shapes = measure(("on", "off"))
    listed = shapes["session_list_20"]["items"]
    assert all(item["latest_run"]["status"] == "hidden" for item in listed)
    assert shapes["single_read"]["status"] == "hidden"
    result = {"sessions": SESSIONS, "chain": CHAIN, "runs": SESSIONS + CHAIN,
              "rounds": ROUNDS, "build_seconds": round(built, 1),
              "readable": readable, "all_hidden": hidden}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
