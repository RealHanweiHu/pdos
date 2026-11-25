"""D757: how long each statement of a session-runs read with the page check takes."""

import collections
import re
import time
import os
from pathlib import Path

from sqlalchemy import event

from tests.agent.enterprise_search.test_assistant_pg import SyntheticClient, execute, fixture
from tests.agent.enterprise_search.test_retrieval_pg import index, register

OUT = Path(os.environ["D757_OUT"])


def test_d757_cprofile(setup):
    identity = register(setup, "漏气历史记录", "更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)
    owner, scope, host, _ = fixture(setup, SyntheticClient())
    assert execute(owner, scope, host)["status"] == "completed"
    with owner.store.transaction(scope) as (_session, run):
        session_id = run.session_id
    previous = scope.run_id
    for _ in range(9):
        owner, scope, host, _ = fixture(
            setup, SyntheticClient(), session_id=session_id, continued_from_id=previous
        )
        assert execute(owner, scope, host)["status"] == "completed"
        previous = scope.run_id
    route = f"/v1/personal/agent-sessions/{session_id}/runs"
    for _ in range(3):
        assert setup.client.get(route, headers=setup.headers).status_code == 200
    timings = collections.defaultdict(list)
    started = {}

    def before(_conn, cursor, statement, *_args):
        started[id(cursor)] = time.perf_counter()

    def after(_conn, cursor, statement, *_args):
        head = re.sub(r"\s+", " ", statement)[:150]
        timings[head].append((time.perf_counter() - started.pop(id(cursor))) * 1000)

    event.listen(setup.engine, "before_cursor_execute", before)
    event.listen(setup.engine, "after_cursor_execute", after)
    try:
        for _ in range(10):
            assert setup.client.get(route, headers=setup.headers).status_code == 200
    finally:
        event.remove(setup.engine, "before_cursor_execute", before)
        event.remove(setup.engine, "after_cursor_execute", after)
    rows = sorted(timings.items(), key=lambda item: -sum(item[1]))
    OUT.write_text("\n".join(
        f"{sum(v) / 10:7.1f} ms/req  n/req={len(v) / 10:4.1f}  max={max(v):6.1f}  {k}" for k, v in rows
    ))
