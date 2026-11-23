"""Main workflow topology. Activities run bound node bodies and workflows dispatch children."""

import asyncio
from datetime import timedelta

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from temporalio import workflow
from temporalio.common import RetryPolicy, WorkflowIDReusePolicy

from pdos_next.workflows.graph_nodes import activity_node, dependency
from pdos_next.workflows.subtask_graph import SubtaskGraphWork, child_id

from .graph import GraphState

GRAPH = "xiaopai"
# Roll the workflow over to a fresh history before Temporal's limits (P100 §6.3).
ROLLOVER_HISTORY_BYTES = 8 * 1024 * 1024
ROLLOVER_MODEL_TURNS = 6


class State(GraphState, total=False):
    cancel_epoch: int
    rolled_at: int


def _node(name):
    def body(state, context, stop):
        return dependency("kernel_node")(name, state, context, stop)

    body.__name__ = body.__qualname__ = name
    return body


prepare_context = _node("prepare_context")
model = _node("model")
route = _node("route")
tools = _node("tools")
await_resolution = _node("await_resolution")
collect_subtasks = _node("collect_subtasks")
verify = _node("verify")
finalize = _node("finalize")


async def rollover_gate(state):
    """Workflow side. Ask the workflow to continue as new once its history is large."""
    turns = state.get("turns", 0)
    info = workflow.info()
    if turns > state.get("rolled_at", 0) and (
        info.is_continue_as_new_suggested()
        or info.get_current_history_size() >= ROLLOVER_HISTORY_BYTES
        or turns - state.get("rolled_at", 0) >= ROLLOVER_MODEL_TURNS
    ):
        interrupt({"type": "rollover"})
    return {}


async def choose(state):
    if state["calls"]:
        return "tools"
    if not state["output"]:
        return "model"
    return "route" if state["output"].get("status") == "needs_input" else "verify"


async def after_route(state):
    # An answered question clears the output; malformed questions go to verification.
    return "verify" if state["output"] else "model"


async def dispatch_subtasks(state, runtime):
    from temporalio.exceptions import ChildWorkflowError, WorkflowAlreadyStartedError

    async def dispatch(work):
        try:
            return await workflow.execute_child_workflow(
                SubtaskGraphWork.run,
                args=[work, dict(runtime.context), state["cancel_epoch"]],
                id=child_id(state["run_id"], work["execution_key"]),
                parent_close_policy=workflow.ParentClosePolicy.REQUEST_CANCEL,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            # A duplicate delivery can collect only the already committed read.
            return {key: work[key] for key in ("call_id", "execution_key", "tool_call_id")}
        except ChildWorkflowError as error:
            # Propagate cancellation to the parent. Other terminal failures are reconciled
            # by the collection Activity; a failed sibling never supplies a result.
            if workflow.cancellation_reason() is not None or isinstance(
                error.cause, asyncio.CancelledError
            ):
                raise
            return {**work, "failed": True}

    return {
        "pending_subtasks": list(
            await asyncio.gather(*(dispatch(work) for work in state["pending_subtasks"]))
        )
    }


async def after_tools(state):
    if state.get("pending_subtasks"):
        return "dispatch_subtasks"
    return "await_resolution" if state.get("pending_resolutions") else "rollover_gate"


async def after_verify(state):
    return "finalize" if state["output"] else "model"


def _options(minutes, *, heartbeat=True, attempts=3):
    return {
        "execute_in": "activity",
        "start_to_close_timeout": timedelta(minutes=minutes),
        **({"heartbeat_timeout": timedelta(seconds=45)} if heartbeat else {}),
        "retry_policy": (
            RetryPolicy(maximum_attempts=attempts)
            if attempts
            else RetryPolicy(maximum_interval=timedelta(minutes=1))
        ),
    }


def build(*, gate=rollover_gate, dispatch=dispatch_subtasks):
    """Bind the workflow nodes to the main graph topology."""
    graph = StateGraph(State)
    for name, body, options in (
        ("prepare_context", prepare_context, _options(5)),
        ("model", model, _options(20)),
        ("route", route, _options(1)),
        ("tools", tools, _options(3)),
        ("collect_subtasks", collect_subtasks, _options(1)),
        ("await_resolution", await_resolution, _options(1)),
        ("verify", verify, _options(5)),
        # Technical closure must survive a database outage; finish is idempotent.
        ("finalize", finalize, _options(1, attempts=None)),
    ):
        graph.add_node(name, activity_node(body), metadata=options)
    graph.add_node("dispatch_subtasks", dispatch, metadata={"execute_in": "workflow"})
    graph.add_node("rollover_gate", gate, metadata={"execute_in": "workflow"})
    return wire(graph)


def wire(graph):
    """Connect the registered activity and workflow nodes."""
    graph.add_edge(START, "prepare_context")
    graph.add_edge("prepare_context", "model")
    graph.add_conditional_edges("model", choose, ["tools", "model", "route", "verify"])
    graph.add_conditional_edges("route", after_route, ["model", "verify"])
    graph.add_conditional_edges(
        "tools", after_tools, ["dispatch_subtasks", "await_resolution", "rollover_gate"]
    )
    graph.add_edge("dispatch_subtasks", "collect_subtasks")
    graph.add_conditional_edges(
        "collect_subtasks", after_tools, ["await_resolution", "rollover_gate"]
    )
    graph.add_conditional_edges(
        "await_resolution", after_tools, ["await_resolution", "rollover_gate"]
    )
    graph.add_edge("rollover_gate", "model")
    graph.add_conditional_edges("verify", after_verify, ["finalize", "model"])
    graph.add_edge("finalize", END)
    return graph
