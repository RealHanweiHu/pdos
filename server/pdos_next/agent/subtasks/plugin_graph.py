"""The plugin schedules each isolated model, read and verification step independently."""

from typing import TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from pdos_next.agent.domain_bindings.host import BoundHost
from pdos_next.agent.domain_bindings.node_host import bound_scope
from pdos_next.agent.kernel.plugin_graph import _options
from pdos_next.agent.kernel.run_lease import attempt_scope, check_attempt, lease_watch, run_lease
from pdos_next.agent.session.node_spans import node_span
from pdos_next.workflows.graph_nodes import activity_node, dependency

from .runtime import step

GRAPH = "xiaopai-subtask"


class State(TypedDict):
    work: dict
    epoch: int


def _activity(name):
    def body(state, context, stop):
        store = dependency("kernel_store")
        scope = bound_scope(store, context, state["epoch"])
        host = BoundHost(store, store.engine._pdos_agent_kernel_adapters)
        host.superseded = stop
        try:
            with (
                node_span(
                    store, scope, name, graph="subtask", work_call_id=state["work"]["call_id"],
                ) as span,
                run_lease(
                    store.engine,
                    UUID(state["work"]["call_id"]),
                    waiting=lambda: check_attempt(stop),
                ) as lease,
                lease_watch(lease, stop),
                attempt_scope(stop),
            ):
                span.leased()
                return {"work": step(host, scope, state["work"], name)}
        finally:
            host.gateway.close()

    body.__name__ = body.__qualname__ = name
    return activity_node(body)


async def choose(state):
    work = state["work"]
    if not work["profiles"]:
        seals = work.get("seals", {})
        return (
            "prepare_context"
            if "external_request" in seals and "structured_result" not in seals
            else "settle"
        )
    pending = {row["next"] for row in work["profiles"].values()}
    return next((name for name in ("tools", "verify", "model") if name in pending), "settle")


def build():
    graph = StateGraph(State)
    for name, minutes in (
        ("prepare_context", 3),
        ("model", 20),
        ("tools", 3),
        ("verify", 3),
        ("settle", 3),
    ):
        graph.add_node(name, _activity(name), metadata=_options(minutes))
    graph.add_conditional_edges(START, choose, ["prepare_context", "model", "settle"])
    graph.add_conditional_edges("prepare_context", choose, ["model", "settle"])
    for name in ("tools", "model", "verify"):
        graph.add_conditional_edges(name, choose, ["model", "tools", "verify", "settle"])
    graph.add_edge("settle", END)
    return graph
