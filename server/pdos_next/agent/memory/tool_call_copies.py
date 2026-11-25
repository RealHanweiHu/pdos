"""Copies of deleted personal notes in the tool-call ledger (D484; P94 的同一口径).

When the model reads a note with ``memory.search``, the card (with the note's words)
and any alias expansion are kept in ``agent_tool_calls.result``; ``assistant.search``
keeps the alias expansion it applied, and a ``result.read`` page keeps a slice of
either. Deleting the note clears its versions at once (``notes.purge``) but not these
copies.

They are cleared the way P94 clears checkpoint copies: by the daily per-tenant
maintenance pass (``agent/memory/fanout_workflow.py``), for Runs that have closed, well
inside the 30-day window the deletion notice promises. An open Run that took the
note is stopped before its next model call (``assemble.recheck``) and is cleared
once it has closed. The pass leaves the same trace as checkpoint retention: the
counts it returns, in the maintenance workflow's history.

What is cleared and what stays is decided in the database, by
``memory_clear_tool_call_copies`` (``revision s0_0949``):
only the deleted note's card or expansion is replaced by a stub with its id and
revision; other cards, and every other column of the row, are untouched. What the
model wrote in its answers is conversation record and is not touched here (D520).

No model is called on any path.
"""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import text
from temporalio import activity

from pdos_next.core.database import tenant_session

BATCH = 100
COUNTS = ("calls", "note_cards", "alias_expansions", "result_pages")


def clear(dispatch_engine, tenant_id, *, heartbeat: Callable[[], None] = lambda: None):
    """Clear one tenant's ledger copies of deleted notes; returns what was cleared."""
    tenant_id = UUID(str(tenant_id))
    counts = dict.fromkeys(COUNTS, 0)
    while True:
        with tenant_session(dispatch_engine, tenant_id) as session:
            row = session.execute(
                text(
                    "SELECT calls,note_cards,alias_expansions,result_pages "
                    "FROM memory_clear_tool_call_copies(:tenant,:batch)"
                ),
                {"tenant": tenant_id, "batch": BATCH},
            ).mappings().one()
        for key in COUNTS:
            counts[key] += row[key]
        heartbeat()
        if row["calls"] < BATCH:
            return counts


def daily_clear(reference):
    """Use the worker's dispatch role only inside the maintenance Activity."""
    import os

    from pdos_next.core.database import engine_for

    engine = engine_for(os.environ["DISPATCH_DATABASE_URL"])
    try:
        return clear(engine, reference["tenant_id"], heartbeat=activity.heartbeat)
    finally:
        engine.dispose()
