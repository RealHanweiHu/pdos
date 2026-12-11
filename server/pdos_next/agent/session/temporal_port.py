"""Durable reference-only transport for the one 小Pai workflow."""

import asyncio
import os
from uuid import UUID

from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from pdos_next.workflows.graph_runtime import workflow_id as workflow_id
from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork

DEFAULT_RPC_TIMEOUT_SECONDS = 3.0


def _configured_rpc_timeout(override: float | None = None) -> float:
    if override is not None:
        return max(0.01, float(override))
    raw = os.environ.get("PDOS_TEMPORAL_RPC_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return DEFAULT_RPC_TIMEOUT_SECONDS


class TemporalPort:
    def __init__(self, client, *, task_queue="pdos-next-domain-v1", rpc_timeout=None):
        self.client, self.task_queue = client, task_queue
        self.rpc_timeout = _configured_rpc_timeout(rpc_timeout)

    async def start(self, reference):
        expected = {"tenant_id", "category_id", "actor_id", "requester_id", "subject_id"}
        if set(reference) != expected:
            raise ValueError("Temporal accepts only the fixed persisted Run reference")
        for key, value in reference.items():
            if key != "category_id" or value:
                UUID(value)
        try:
            return await asyncio.wait_for(
                self.client.start_workflow(
                    XiaopaiGraphWork.run,
                    reference,
                    id=workflow_id(reference["tenant_id"], reference["subject_id"]),
                    task_queue=self.task_queue,
                    id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                ),
                timeout=self.rpc_timeout,
            )
        except TimeoutError:
            from pdos_next.errors import DomainError

            raise DomainError("SOURCE_UNAVAILABLE", "持久执行服务响应超时。", 503) from None
        except WorkflowAlreadyStartedError:
            return self.client.get_workflow_handle(
                workflow_id(reference["tenant_id"], reference["subject_id"])
            )

    async def signal(self, tenant_id, run_id, answer_ref):
        try:
            await asyncio.wait_for(
                self.client.get_workflow_handle(workflow_id(tenant_id, run_id)).signal(
                    XiaopaiGraphWork.resume, str(UUID(str(answer_ref)))
                ),
                timeout=self.rpc_timeout,
            )
        except TimeoutError:
            from pdos_next.errors import DomainError

            raise DomainError("SOURCE_UNAVAILABLE", "持久执行服务响应超时。", 503) from None

    async def cancel(self, tenant_id, run_id):
        try:
            await asyncio.wait_for(
                self.client.get_workflow_handle(workflow_id(tenant_id, run_id)).cancel(),
                timeout=self.rpc_timeout,
            )
        except TimeoutError:
            from pdos_next.errors import DomainError

            raise DomainError("SOURCE_UNAVAILABLE", "持久执行服务响应超时。", 503) from None


class RuntimeTemporal:
    """The API holds a reference transport, never an inference fallback."""

    def __init__(self):
        self.port = None

    def current(self):
        if self.port is None:
            from pdos_next.errors import DomainError

            raise DomainError("SOURCE_UNAVAILABLE", "持久执行服务暂不可用。")
        return self.port

    async def start(self, reference):
        return await self.current().start(reference)

    async def signal(self, tenant_id, run_id, answer_ref):
        return await self.current().signal(tenant_id, run_id, answer_ref)

    async def cancel(self, tenant_id, run_id):
        return await self.current().cancel(tenant_id, run_id)


async def dispatch_pending_runs(engine, tenant_id, port):
    """Recover a crash after Run commit; dispatch role can read only UUID references."""
    from sqlalchemy import text

    from pdos_next.core.database import tenant_session

    with tenant_session(engine, tenant_id) as session:
        rows = (
            session.execute(
                text("SELECT * FROM kernel_pending_run_references(:tenant,100)"),
                {"tenant": tenant_id},
            )
            .mappings()
            .all()
        )
    delivered = unavailable = 0
    for row in rows:
        reference = {
            "tenant_id": str(row["tenant_id"]),
            "category_id": str(row["category_id"]) if row["category_id"] else "",
            "actor_id": str(row["actor_id"]),
            "requester_id": str(row["requester_id"]),
            "subject_id": str(row["run_id"]),
        }
        try:
            await port.start(reference)
        except Exception:
            unavailable += 1
        else:
            delivered += 1
    return {"delivered": delivered, "unavailable": unavailable}


async def dispatch_pending_answers(engine, tenant_id, port):
    """Lease due answer references. Temporal acknowledgement settles an immutable input."""
    from sqlalchemy import text

    from pdos_next.core.database import tenant_session

    with tenant_session(engine, tenant_id) as session:
        rows = session.execute(
            text("SELECT run_id,input_id FROM kernel_claim_answer_deliveries(:tenant)"),
            {"tenant": tenant_id},
        ).all()
    delivered = unavailable = 0
    for run_id, input_id in rows:
        try:
            await port.signal(tenant_id, run_id, input_id)
        except Exception:
            unavailable += 1
            continue
        with tenant_session(engine, tenant_id) as session:
            session.execute(
                text("SELECT kernel_ack_answer_delivery(:tenant,:ref)"),
                {"tenant": tenant_id, "ref": input_id},
            )
        delivered += 1
    return {"delivered": delivered, "unavailable": unavailable}
