"""The daily cleanup has a durable identity independent of the other memory jobs."""

import asyncio
from datetime import date
from unittest.mock import AsyncMock
from uuid import uuid4

from pdos_next.agent.memory import fanout, fanout_workflow


def test_daily_discovery_schedules_and_executes_the_copy_cleanup_once(monkeypatch):
    client = AsyncMock()
    tenant, day = uuid4(), date(2026, 11, 24)
    identity = asyncio.run(fanout.start_daily(client, "queue", tenant, today=day))
    assert asyncio.run(fanout.start_daily(client, "queue", tenant, today=day)) is None
    normal, cleanup = client.start_workflow.await_args_list
    assert normal.kwargs["id"] == identity
    assert cleanup.kwargs["id"] == f"{identity}:tool_call_copies"
    run, reference = cleanup.args
    assert reference == {"tenant_id": str(tenant), "day": day.isoformat(),
                         "task": "tool_call_copies"}
    execute = AsyncMock(return_value={"calls": 1})
    monkeypatch.setattr(fanout_workflow.workflow, "execute_activity", execute)
    assert asyncio.run(run(fanout_workflow.MemoryDailyMaintenance(), reference)) == {"calls": 1}
    assert execute.await_args.args == ("memory_daily_task", reference)
