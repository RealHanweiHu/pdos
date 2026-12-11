"""P273 tests: W21 hot indexes, board concurrency cap, event-loop offload & RPC timeout."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.agent.session.temporal_port import DEFAULT_RPC_TIMEOUT_SECONDS, TemporalPort
from pdos_next.core.agent_records import AgentRun
from pdos_next.domain.manufacturing.cost_execution.models import CostEstimate
from pdos_next.domain.my_work import boards, run_decisions
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.errors import DomainError


def test_p273_orm_declares_all_six_w21_hot_indexes():
    names = {
        idx.name
        for model in (WorkTaskVersion, WorkTaskCurrent, AgentRun, CostEstimate)
        for idx in model.__table__.indexes
    }
    expected = {
        "ix_work_task_versions_open_assignee",
        "ix_work_task_versions_verify_recipient",
        "ix_work_task_currents_tenant_version",
        "ix_agent_runs_requester_recent",
        "ix_agent_runs_waiting_input",
        "ix_cost_estimates_project_recent",
    }
    assert expected <= names


def test_p273_board_and_run_decisions_concurrency_bounded(monkeypatch):
    assert boards.BOARD_WORKERS == 2
    assert run_decisions.CATEGORY_WORKERS == 2
    seen = {}

    def fake_decisions(_engine, _ctx, **kwargs):
        seen["category_workers"] = kwargs.get("category_workers")
        return {"groups": [], "truncated": False, "unavailable_count": 0}

    monkeypatch.setattr(boards.run_decisions, "read", fake_decisions)
    monkeypatch.setattr(boards, "_attention_group", lambda _e, _c: {})
    monkeypatch.setattr(boards, "_work_group", lambda _e, _c: {})
    monkeypatch.setattr(boards, "_portfolio_meta", lambda _e, _c: ("2026-12-10T00:00:00Z", {}))
    monkeypatch.setattr(boards, "_portfolio_projects", lambda _e, _c, _w: {"items": []})
    monkeypatch.setattr(boards, "_compose", lambda *args, **kwargs: {"ok": True})

    out = boards.read(object(), SimpleNamespace(tenant_id=uuid4(), requester_id=uuid4()))
    assert out == {"ok": True}
    assert seen["category_workers"] == 1


def test_p273_temporal_port_enforces_rpc_timeout():
    class SlowHandle:
        async def signal(self, *_args, **_kwargs):
            await asyncio.sleep(1.0)

        async def cancel(self):
            await asyncio.sleep(1.0)

    class SlowClient:
        async def start_workflow(self, *_args, **_kwargs):
            await asyncio.sleep(1.0)

        def get_workflow_handle(self, _wf_id):
            return SlowHandle()

    assert DEFAULT_RPC_TIMEOUT_SECONDS == 3.0
    port = TemporalPort(SlowClient(), rpc_timeout=0.05)
    ref = {
        "tenant_id": str(uuid4()),
        "category_id": "",
        "actor_id": str(uuid4()),
        "requester_id": str(uuid4()),
        "subject_id": str(uuid4()),
    }

    async def check():
        with pytest.raises(DomainError) as exc1:
            await port.start(ref)
        assert exc1.value.code == "SOURCE_UNAVAILABLE" and exc1.value.status == 503

        with pytest.raises(DomainError) as exc2:
            await port.signal(uuid4(), uuid4(), uuid4())
        assert exc2.value.code == "SOURCE_UNAVAILABLE" and exc2.value.status == 503

        with pytest.raises(DomainError) as exc3:
            await port.cancel(uuid4(), uuid4())
        assert exc3.value.code == "SOURCE_UNAVAILABLE" and exc3.value.status == 503

    asyncio.run(check())
