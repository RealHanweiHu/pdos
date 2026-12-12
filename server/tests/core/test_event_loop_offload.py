"""D907 / D936: no async function opens a synchronous database session in its own body.

An ``async def`` that runs a SQLAlchemy session inline blocks the whole event loop of its
process (every other request on that API worker waits). Handlers move the transaction into
``asyncio.to_thread`` (P273, D936 ``POST /v1/categories``). The Worker-side background
dispatchers below still do it; they are measured and handled under D908 and may only leave
this list.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "pdos_next"
SYNC_DB = {"tenant_session", "category_transaction", "transaction", "Session", "scoped"}

KNOWN_WORKER_DISPATCHERS = {
    "agent/memory/index.py:dispatch_pending",
    "agent/memory/vectors.py:dispatch_pending",
    "agent/session/temporal_port.py:dispatch_pending_runs",
    "agent/session/temporal_port.py:dispatch_pending_answers",
    "domain/projects/discussions/agent_delivery.py:dispatch_pending",
    "integrations/dingtalk/summary_workflow.py:discover",
    "integrations/dingtalk/workflow.py:discover",
}


def _own_calls(fn):
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            yield node
        stack.extend(ast.iter_child_nodes(node))


def _called(call):
    func = call.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)


def _blocking_async_functions():
    found = set()
    for path in sorted(ROOT.rglob("*.py")):
        for fn in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(fn, ast.AsyncFunctionDef) and any(
                _called(call) in SYNC_DB for call in _own_calls(fn)
            ):
                found.add(f"{path.relative_to(ROOT).as_posix()}:{fn.name}")
    return found


def test_no_new_async_function_runs_a_sync_session_on_the_event_loop():
    found = _blocking_async_functions()
    assert found <= KNOWN_WORKER_DISPATCHERS, sorted(found - KNOWN_WORKER_DISPATCHERS)


def test_known_worker_dispatchers_only_shrink():
    found = _blocking_async_functions()
    assert KNOWN_WORKER_DISPATCHERS <= found, sorted(KNOWN_WORKER_DISPATCHERS - found)
