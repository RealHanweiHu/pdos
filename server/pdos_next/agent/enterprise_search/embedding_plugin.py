"""Plugin graph for the two ledger-backed embedding projections."""

import asyncio
from contextvars import copy_context
from datetime import timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

from pdos_next.errors import DomainError
from pdos_next.workflows.graph_nodes import dependency, lane_executor


class State(TypedDict, total=False):
    reference: dict
    result: dict


async def _project(method, reference):
    try:
        batch = getattr(dependency("embedding_activities"), method)
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(lane_executor(), copy_context().run, batch, reference)
        return {"result": result}
    except DomainError as error:
        code = error.code
    except Exception:
        code = "INTERNAL_ERROR"
    # Raise outside the handler: Temporal serializes exception chains into history.
    raise ApplicationError("嵌入批次未完成，重试时将核对已发布的账本。", type=code)


async def project_enterprise(state):
    return await _project("embed", state["reference"])


async def project_memory(state):
    return await _project("embed_memory", state["reference"])


def build(kind):
    graph = StateGraph(State)
    project = project_enterprise if kind == "enterprise-embedding" else project_memory
    graph.add_node(
        "project",
        project,
        metadata={
            "execute_in": "activity",
            "start_to_close_timeout": timedelta(minutes=5),
            "retry_policy": RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=1)),
        },
    )
    graph.add_edge(START, "project")
    graph.add_edge("project", END)
    return graph


def graphs():
    return {key: build(key) for key in ("enterprise-embedding", "memory-embedding")}
