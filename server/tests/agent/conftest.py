"""An in-process node driver for isolated profile unit tests with scripted hosts."""

import pytest
from pdos_agent_runtime.graph import registered_graph_context

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.subtasks.profiles import drive_profiles
from pdos_next.agent.subtasks.runtime import PrivateMessages, next_node
from pdos_next.core.service import digest
from pdos_next.errors import DomainError


@pytest.fixture
def isolated_profiles():
    class Driver:
        paused = False

        def __init__(self):
            self.states = {}

        def bind_claim(self, call_id):
            # Unit fixtures can drive independent claimed reads against the same test host.
            pass

        def external_read(self, request_digest):
            pass

        def source_read_time(self, observed_at):
            return observed_at  # The inline fixture performs a single read.

        def settlement(self, result):
            pass

        def references(self):
            return {}

        def visit(self, profile):
            host, scope = profile.host, profile.scope
            host.current(scope)
            key = digest([str(scope.run_id), scope.isolation, profile.execution_key])
            seal = digest(host.context(scope, profile.goal))
            state, node, original = self.states.get(
                key,
                ({"goal": profile.goal, "run_id": str(scope.run_id)}, "prepare_context", seal),
            )
            if seal != original:
                raise DomainError("VERSION_CONFLICT", "固定子任务说明已经变化。")
            restore = getattr(host, "restore_sources", None)
            if restore and key in self.states:
                restore(scope, state)
            with registered_graph_context("xiaopai"):
                nodes = AgentKernel(host, default_registry(), budget=profile.budget).nodes(
                    scope,
                    hooks=PrivateMessages(),
                )
                while node != "done":
                    state = {**state, **nodes[node](state)}
                    node = next_node(node, state)
                    self.states[key] = state, node, seal
            return state

    with drive_profiles(Driver()):
        yield
