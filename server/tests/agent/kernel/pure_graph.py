"""Drive the main graph's node bodies in-process, for unit tests with a scripted host.

Same wiring as production (``plugin_graph.wire``) and the same node bodies
(``AgentKernel.nodes``); only the hooks differ: a resume carries the answer itself, and
an adoption witness is handed over directly, because there is no database to read them
from. Durable behaviour (waiting, references, recovery) is tested on the plugin path.
"""

import asyncio

from langgraph.graph import StateGraph
from langgraph.types import Command
from pdos_agent_runtime.graph import registered_graph_context

from pdos_next.agent.kernel import plugin_graph
from pdos_next.agent.kernel.graph import VerifiedResolution
from pdos_next.errors import DomainError

_MISSING = object()


class NodeHooks:
    """Keep synthetic unit-test messages and outputs directly in the graph state."""

    def answer(self, scope, wait):
        return wait()

    def resolution(self, scope, wait):
        # (answer, server-verified adoption). No witness exists without the database.
        return wait(), None

    def hydrate(self, scope, messages):
        return messages

    def dehydrate(self, scope, messages):
        return messages

    def pack(self, scope, entry):
        return entry

    def unpack(self, scope, entries):
        return entries

    def final(self, scope, output):
        return output


class _Direct(NodeHooks):
    def __init__(self, trusted):
        self.trusted = trusted

    def resolution(self, scope, wait):
        return wait(), self.trusted


async def _gate(_state):
    return {}


def execute(
    kernel, scope, *, goal=None, answer=_MISSING, checkpointer=None, preload=(), execution_key=None
):
    trusted = answer if isinstance(answer, VerifiedResolution) else None
    resume = trusted.envelope() if trusted else answer
    kernel.ports.current(scope)
    graph = StateGraph(plugin_graph.State)
    for name, node in kernel.nodes(scope, preload=preload, hooks=_Direct(trusted)).items():
        graph.add_node(name, node)

    def dispatch(state):
        from pdos_next.agent.subtasks.plugin_graph import choose
        from pdos_next.agent.subtasks.runtime import step

        results = []
        for work in state["pending_subtasks"]:
            try:
                for _ in range(200):
                    if "profiles" not in work:
                        break
                    name = asyncio.run(choose({"work": work}))
                    work = step(kernel.ports, scope, work, name)
                else:
                    raise AssertionError("Isolated graph exceeded the workflow recursion limit")
            except DomainError as error:
                if error.code == "CANCELLED_RUN":
                    raise
                work = {**work, "failed": True}
            results.append(work)
        return {"pending_subtasks": results}

    graph.add_node("dispatch_subtasks", dispatch)
    graph.add_node("rollover_gate", _gate)
    app = plugin_graph.wire(graph).compile(checkpointer=checkpointer)
    config = {
        "configurable": {
            "thread_id": (
                str(scope.run_id) if execution_key is None else str((scope.run_id, execution_key))
            )
        },
        "recursion_limit": 200,
    }
    saved = app.get_state(config) if checkpointer is not None else None
    if saved and saved.values:
        if not saved.next:
            return saved.values
        interruptions = [i for task in saved.tasks for i in task.interrupts]
        if answer is _MISSING:
            if interruptions:
                return {**saved.values, "__interrupt__": interruptions}
            payload = None
        else:
            payload = Command(resume=resume)
    else:
        if answer is not _MISSING:
            raise DomainError("SOURCE_UNAVAILABLE", "恢复输入缺少原运行的检查点。")
        payload = {"goal": goal, "run_id": str(scope.run_id)}
    with registered_graph_context("xiaopai"):
        return asyncio.run(app.ainvoke(payload, config))
