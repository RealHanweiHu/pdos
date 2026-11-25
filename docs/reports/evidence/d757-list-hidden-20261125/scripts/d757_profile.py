"""D757: which statements the batch source check issues per list read (small dataset)."""

import collections
import json
import os
import re
from pathlib import Path

from sqlalchemy import event

from tests.agent.enterprise_search.test_assistant_pg import SyntheticClient, execute, fixture
from tests.agent.enterprise_search.test_retrieval_pg import index, register

OUT = Path(os.environ["D757_OUT"])


def test_d757_profile(setup):
    statements = []
    event.listen(setup.engine, "before_cursor_execute",
                 lambda _c, _cur, sql, *_a: statements.append(sql))
    identity = register(setup, "漏气历史记录", "更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)
    first = None
    for _ in range(4):
        owner, scope, host, _adapter = fixture(setup, SyntheticClient())
        assert execute(owner, scope, host)["status"] == "completed"
        first = first or (owner, scope)
    owner, scope = first
    with owner.store.transaction(scope) as (_session, run):
        session_id = run.session_id
    previous = scope.run_id
    for _ in range(4):
        owner, scope, host, _adapter = fixture(
            setup, SyntheticClient(), session_id=session_id, continued_from_id=previous
        )
        assert execute(owner, scope, host)["status"] == "completed"
        previous = scope.run_id
    result = {}
    for name, route in (("session_list", "/v1/personal/agent-sessions"),
                        ("session_runs", f"/v1/personal/agent-sessions/{session_id}/runs"),
                        ("history", "/v1/personal/agent-runs")):
        statements.clear()
        response = setup.client.get(route, headers=setup.headers)
        assert response.status_code == 200, response.text
        groups = collections.Counter()
        for sql in statements:
            match = re.search(r"\bFROM\s+(\w+)", sql)
            head = sql.split()[0].upper() if sql.split() else "?"
            groups[f"{head} {match.group(1) if match else ''}".strip()] += 1
        result[name] = {"items": len(response.json()["items"]), "total": len(statements),
                        "groups": groups.most_common(12)}
        if name == "session_list":
            Path(str(OUT) + ".sql").write_text("\n----\n".join(
                " ".join(sql.split())[:400] for sql in statements))
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
