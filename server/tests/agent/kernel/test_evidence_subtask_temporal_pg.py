"""A mounted original is read and verified by a Temporal child of the actual 小Pai graph."""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import select
from temporalio.client import Client

from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.session.activities import configure_agent_kernel
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.agent.session.temporal_port import TemporalPort, workflow_id
from pdos_next.agent.subtasks.research_adapter import ResearchArtifacts
from tests.agent.kernel.graph_inline import graph_worker
from tests.agent.kernel.test_extract_dispatch_pg import fixture, quote_row
from tests.agent.kernel.test_gateway import ProviderUsage
from tests.agent.kernel.test_m3_original_binding_pg import QUOTE
from tests.categories.preproject.test_g0 import work as work
from tests.originals.test_original_security import security_work as security_work


@pytest.mark.skipif(not os.environ.get("PDOS_TEMPORAL_ADDRESS"), reason="Local Temporal required")
def test_evidence_extract_settles_once_from_the_childs_verified_original(
    work,
    security_work,
    tmp_path,
    monkeypatch,
):
    owner, scope, host, client, calls, _, _, _, args = fixture(
        work,
        security_work,
        rows_factory=quote_row,
        active_prompt=True,
    )
    profile = client.callback

    def model(request):
        if {tool["name"] for tool in request["tools"]} == {"evidence.artifact.read", "result.read"}:
            return profile(request)
        results = [json.loads(m["content"]) for m in request["messages"] if m["role"] == "tool"]
        if not results:
            return ModelTurn(
                calls=(ToolCall(id="extract", name="evidence.extract", arguments=args),),
                usage=ProviderUsage(10, 2),
            )
        assert results[-1]["rows"][0]["quote"] == QUOTE
        return ModelTurn(
            structured={
                "status": "completed",
                "result": {},
                "summary": "已核对",
                "questions": [],
                "unfinished": [],
            },
            usage=ProviderUsage(10, 2),
        )

    client.callback = model
    adapter = host.adapters.read_tools["evidence.extract"]
    adapters = replace(
        host.adapters,
        preload=lambda _: ("rfq_extraction",),
        read_resumes=adapter.resumes(),
        skill_catalog=owner.catalog,
        subtask_artifacts=ResearchArtifacts(tmp_path, current=owner.store.current),
    )
    monkeypatch.setattr(work.engine, "_pdos_agent_kernel_adapters", None, raising=False)
    configure_agent_kernel(work.engine, adapters)
    reference = dict(
        tenant_id=str(scope.tenant_id),
        requester_id=str(scope.requester_id),
        actor_id=str(scope.requester_id),
        category_id=str(scope.category_id),
        subject_id=str(scope.run_id),
    )

    async def actual():
        address = os.environ["PDOS_TEMPORAL_ADDRESS"]
        assert address.split(":")[0] in {"localhost", "127.0.0.1"}
        temporal = await Client.connect(address, namespace=os.environ["PDOS_TEMPORAL_NAMESPACE"])
        port = TemporalPort(temporal, task_queue="evidence-child-" + str(uuid4()))
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with (
                graph_worker(
                    temporal, port.task_queue, work.engine, executor, technical_engine=work.dispatch
                ),
                asyncio.timeout(600),
            ):
                await port.start(reference)
                handle = temporal.get_workflow_handle(workflow_id(scope.tenant_id, scope.run_id))
                outcome = await handle.result()
                history = await handle.fetch_history()
                assert outcome["status"] == "completed"
                children = [
                    e.child_workflow_execution_started_event_attributes
                    for e in history.events
                    if e.HasField("child_workflow_execution_started_event_attributes")
                ]
                assert [c.workflow_type.name for c in children] == ["SubtaskGraphWork"]

    asyncio.run(actual())
    with owner.store.transaction(scope) as (session, _):
        outer = session.scalars(
            select(AgentToolCall).where(
                AgentToolCall.run_id == scope.run_id,
                AgentToolCall.tool == "evidence.extract",
            )
        ).one()
        assert outer.state == "completed" and outer.result["rows"][0]["quote"] == QUOTE
    assert sum(name == "child-read" for name, _ in calls) == 1
