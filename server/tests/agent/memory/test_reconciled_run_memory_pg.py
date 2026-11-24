"""D746: a Run closed by reconciliation stays findable from the owner's other Sessions.

Preview run c2983089 ("创建品类并调研竞品 锂电池自行车泵") stopped with an unknown
outcome and was closed by reconciliation. Like all 24 reconciled Runs on the preview,
it wrote no work state, so it had no memory episode and memory.search from the next
Session could not find it. No model or provider calls; real roles and row-level security.
"""

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.governance.run_reconciliation import finalize, mark_required
from pdos_next.agent.memory.tool import memory_search
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.agent.session.work_state_models import AgentWorkState
from tests.agent.memory.support import episode, scope, start
from tests.agent.memory.test_memory_recall_pg import indexed

GOAL = "创建品类并调研竞品\n锂电池自行车泵"


def reconcile(setup, run_id):
    store, bound = KernelStore(setup.engine), scope(setup, run_id, personal=True)
    with store.transaction(bound, lock=True) as (_session, run):
        run.state, run.error_code = "waiting_input", "EXTERNAL_OUTCOME_UNKNOWN"
    mark_required(store, bound)
    return finalize(setup.engine, replace(setup.ctx, category_id=None), run_id, automatic=True)


def test_a_reconciled_run_leaves_work_state_and_is_found_from_a_new_session(setup):
    stopped, started = start(setup, personal=True, goal=GOAL)
    closed = reconcile(setup, stopped)
    assert closed["status"] == "failed"

    with Session(setup.admin) as session:
        [state] = session.scalars(
            select(AgentWorkState).where(AgentWorkState.run_id == stopped)).all()
    assert state.body["current_goal"] == {"run_id": str(stopped), "text": GOAL}
    assert [item[:9] for item in state.body["unfinished"]] == ["原目标尚未全部完成"]
    row = episode(setup, stopped)
    assert row is not None and row.status == "failed"
    assert str(row.session_id) == started["session_id"]

    indexed(setup, stopped)
    current, again = start(setup, personal=True, goal="你怎么停了")
    assert again["session_id"] != started["session_id"]
    found = memory_search(KernelStore(setup.engine))(
        scope(setup, current, personal=True), {"query": "锂电池自行车泵"})
    assert [item["run_id"] for item in found["items"]] == [str(stopped)]


def test_closing_twice_writes_one_work_state(setup):
    stopped, _ = start(setup, personal=True, goal=GOAL)
    reconcile(setup, stopped)
    again = finalize(setup.engine, replace(setup.ctx, category_id=None), stopped, automatic=True)
    assert again["status"] == "failed"
    with Session(setup.admin) as session:
        rows = session.scalars(
            select(AgentWorkState).where(AgentWorkState.run_id == stopped)).all()
    assert len(rows) == 1
