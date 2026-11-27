"""Tenant maintenance without a database or Temporal service (D58)."""

import asyncio
import logging
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from temporalio.exceptions import ActivityError, ApplicationError, WorkflowAlreadyStartedError

from pdos_next.workflows import maintenance

TENANT, SESSION, RUN, OTHER = (str(uuid4()) for _ in range(4))
DIGEST = "a" * 64


@pytest.mark.parametrize(
    "reference",
    [
        {"tenant_id": "not-a-uuid", "job": "original_rescan"},
        {"tenant_id": TENANT, "job": "unknown"},
        {"tenant_id": TENANT},
        {"tenant_id": TENANT, "job": "original_rescan", "run_id": RUN},
    ],
)
def test_maintenance_accepts_only_a_tenant_and_a_known_job(monkeypatch, reference):
    execute = AsyncMock()
    monkeypatch.setattr(maintenance.workflow, "execute_activity", execute)
    with pytest.raises(ApplicationError) as error:
        asyncio.run(maintenance.TenantMaintenance().run(reference))
    assert error.value.type == "MAINTENANCE_REFERENCE_INVALID" and error.value.non_retryable
    execute.assert_not_awaited()


class ContinuedAsNew(Exception):
    pass


def test_daily_passes_survive_a_failed_pass_and_bound_their_history(monkeypatch):
    calls, sleeps = [], []

    async def execute(name, payload, **options):
        calls.append((name, payload))
        assert options["retry_policy"].maximum_attempts == 3
        if len(calls) == 2:
            raise ActivityError(
                "failed", scheduled_event_id=1, started_event_id=2, identity="x",
                activity_type=name, activity_id="1", retry_state=None,
            )
        return {"owners_deleted": 0}

    async def sleep(period):
        sleeps.append(period)

    def continue_as_new(value):
        raise ContinuedAsNew(value)

    monkeypatch.setattr(maintenance.workflow, "execute_activity", execute)
    monkeypatch.setattr(maintenance.workflow, "sleep", sleep)
    monkeypatch.setattr(maintenance.workflow, "continue_as_new", continue_as_new)
    monkeypatch.setattr(maintenance.workflow, "logger", logging.getLogger("maintenance-test"))
    reference = {"tenant_id": TENANT, "job": "original_rescan"}
    with pytest.raises(ContinuedAsNew) as continued:
        asyncio.run(maintenance.TenantMaintenance().run(reference))
    assert continued.value.args[0] == reference
    assert len(calls) == len(sleeps) == maintenance.PASSES_PER_HISTORY
    assert set(calls[0][1]) == {"tenant_id"} and calls[0][0] == "rescan_expired_originals"
    assert set(sleeps) == {timedelta(hours=1)}


def test_sender_starts_each_tenant_job_once_and_tolerates_existing_runs():
    client = AsyncMock()
    client.start_workflow.side_effect = [None, WorkflowAlreadyStartedError("x", "y"), None, None]
    sender = maintenance.MaintenanceSender(client, task_queue="q")
    other = str(uuid4())
    for tenant in (TENANT, TENANT, other, other):
        asyncio.run(sender.discover(tenant))
    assert client.start_workflow.await_count == 2 * len(maintenance.JOBS)
    started = {(call.args[1]["job"], call.args[1]["tenant_id"]): call.kwargs
               for call in client.start_workflow.await_args_list}
    assert set(started) == {(job, t) for job in maintenance.JOBS for t in (TENANT, other)}
    for (job, tenant), options in started.items():
        assert options["id"] == f"pdos-next:maintenance:{job}:{tenant}"
        assert options["task_queue"] == "q"


def test_jobs_and_periods_are_the_decided_ones():
    assert maintenance.JOBS == {
        "memory_retention": ("purge_memory_retention", timedelta(days=1)),
        "original_rescan": ("rescan_expired_originals", timedelta(hours=1)),
    }


def test_superseded_checkpoint_job_finishes_without_scheduling_an_activity(monkeypatch):
    execute = AsyncMock()
    monkeypatch.setattr(maintenance.workflow, "patched", lambda _marker: True)
    monkeypatch.setattr(maintenance.workflow, "execute_activity", execute)
    result = asyncio.run(maintenance.TenantMaintenance().run(
        {"tenant_id": TENANT, "job": "checkpoint_retention"},
    ))
    assert result == {"status": "retired"}
    execute.assert_not_called()
