"""Recover a committed vector batch through two workers and replay its history."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from langgraph.pregel import Pregel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Replayer

from pdos_next.agent.enterprise_search.embedding_activities import EmbeddingActivities
from pdos_next.agent.enterprise_search.embedding_models import (
    ChunkEmbedding, EmbeddingBudget, EmbeddingCall,
)
from pdos_next.agent.enterprise_search.embedding_workflow import (
    EnterpriseEmbedding,
    EnterpriseEmbeddingProjection,
)
from pdos_next.agent.enterprise_search.events import ProjectionSender
from pdos_next.core.dispatch.outbox import Envelope
from pdos_next.errors import DomainError
from pdos_next.workflows.graph_worker import GraphWorker
from tests.agent.enterprise_search.embedding_harness import (
    command_for,
    ports_for,
    reference_for,
    save_profile,
)
from tests.agent.enterprise_search.test_retrieval_pg import index, register
from tests.agent.kernel.graph_inline import embedding_plugin

pytestmark = pytest.mark.skipif(
    not all(
        os.environ.get(name)
        for name in (
            "TEST_DATABASE_URL",
            "PDOS_TEMPORAL_ADDRESS",
            "PDOS_TEMPORAL_NAMESPACE",
        )
    ),
    reason="Explicit verified local PostgreSQL and Temporal required",
)


def test_confirmed_embedding_committed_batch_recovers_without_provider_reissue(setup, monkeypatch):
    identity = register(setup, "Synthetic projection", "SYNTHETIC_EMBEDDING_INPUT_NOT_IN_HISTORY")
    index(setup, identity)
    provider, ports = ports_for(setup)
    receipt, _ = save_profile(setup, ports, command_for(setup))
    assert not provider.calls
    reference = reference_for(setup, receipt)
    reference["event_type"] = "embedding.profile_saved"
    address, namespace = os.environ["PDOS_TEMPORAL_ADDRESS"], os.environ["PDOS_TEMPORAL_NAMESPACE"]
    endpoint = urlsplit("//" + address)
    assert endpoint.hostname in {"localhost", "127.0.0.1", "::1"} and endpoint.port
    import pdos_next.agent.enterprise_search.embedding_activities as module

    original = module.execute_batch
    attempts = []

    def committed_ack_lost(*args, **kwargs):
        result = original(*args, **kwargs)
        attempts.append(result)
        if len(attempts) == 1:
            # The first worker must stop intake before the retry becomes eligible.
            activity.wait_for_worker_shutdown_sync(timeout=60)
            assert activity.is_worker_shutdown()
            raise DomainError("SOURCE_UNAVAILABLE", "Synthetic committed acknowledgement loss")
        return result

    monkeypatch.setattr(module, "execute_batch", committed_ack_lost)

    # Keep the actual iterator reachable so this check is independent of when
    # CPython's cyclic GC happens to finalize the abandoned workflow.
    streams = []
    astream = Pregel.astream

    def observe_stream(*args, **kwargs):
        stream = astream(*args, **kwargs)
        streams.append(stream)
        return stream

    monkeypatch.setattr(Pregel, "astream", observe_stream)

    async def actual():
        client = await Client.connect(address, namespace=namespace)
        queue = "embedding-recovery-" + str(uuid4())
        sender = ProjectionSender(client, task_queue=queue, embedding=True)
        event = Envelope(**reference)
        workflow_id = await sender.event(event)
        handle = client.get_workflow_handle(workflow_id)
        executor = ThreadPoolExecutor(max_workers=3)

        def worker():
            # A new worker reconstructs the Activity from its committed batch ID.
            activities = EmbeddingActivities(
                setup.engine, ports
            )
            return GraphWorker(
                client,
                task_queue=queue,
                workflows=[EnterpriseEmbedding, EnterpriseEmbeddingProjection],
                plugins=[embedding_plugin(activities)], activities=[activities.plan, activities.embed],
                activity_executor=executor,
                graceful_shutdown_timeout=timedelta(seconds=3),
            )

        try:
            async with worker(), asyncio.timeout(60):
                while True:
                    description = await handle.describe()
                    if description.raw_description.pending_activities and provider.calls:
                        with Session(setup.admin) as session:
                            committed = session.scalar(
                                select(func.count())
                                .select_from(ChunkEmbedding)
                                .where(ChunkEmbedding.tenant_id == setup.tenant)
                            )
                        if committed:
                            break
                    await asyncio.sleep(0.05)
            assert len(provider.calls) == len(attempts) == 1
            assert streams and all(stream.ag_frame is None for stream in streams)
            async with worker(), asyncio.timeout(120):
                result = await handle.result()
            assert result["status"] == "ready" and result["processed_batches"] == 1
            assert len(provider.calls) == 1 and len(attempts) == 2
            assert attempts[0]["batch_id"] == attempts[1]["batch_id"]
            assert [row["replayed"] for row in attempts] == [False, True]
            with Session(setup.admin) as session:
                charge = session.scalars(
                    select(EmbeddingCall).where(EmbeddingCall.tenant_id == setup.tenant)
                ).one()
                budget = session.get(EmbeddingBudget, setup.tenant)
                assert charge.state == "completed" and str(charge.batch_id) == attempts[0]["batch_id"]
                assert budget.held_micro_usd == 0
                assert budget.spent_micro_usd == charge.charged_micro_usd > 0
            assert await sender.event(replace(event, lease_id=str(uuid4()))) == workflow_id
            assert await client.get_workflow_handle(workflow_id).result() == result
            recorded = await handle.fetch_history()
            from pdos_next.workflows.worker import registered_graph_plugin

            await Replayer(
                workflows=[EnterpriseEmbedding, EnterpriseEmbeddingProjection],
                plugins=[registered_graph_plugin()],
            ).replay_workflow(recorded)
            history = str(recorded.events)
            assert "Synthetic committed acknowledgement loss" not in history
            assert "SYNTHETIC_EMBEDDING_INPUT_NOT_IN_HISTORY" not in history
            assert "synthetic-embedding-only" not in history
        finally:
            executor.shutdown(wait=True)

    asyncio.run(actual())
