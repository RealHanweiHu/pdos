"""Compose the server-owned capabilities of the registered agent."""

from dataclasses import dataclass, field
from types import SimpleNamespace

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.governance.model_routes import ModelBindings
from pdos_next.agent.session.api import ApiPorts
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.agent.session.session_context import SessionBindings

from .command_bindings import CommandBindings
from .domain_adapter import DomainCommands
from .host import KernelAdapters
from .tools import default_registry


@dataclass(frozen=True)
class RuntimePorts:
    secrets: object | None = None
    rate_card_for: object | None = None
    provider_for: object | None = None
    provider_client: object | None = None
    egress_for: object | None = None
    output_limit_for: object | None = None
    development_budget_for: object | None = None
    subtask_model_for: object | None = None
    read_tools: dict = field(default_factory=dict)
    embedding_query: object | None = None
    reranker: object | None = None
    # Episode vectors' query port (D300). None derives it from the trusted secrets
    # host; a test may pass its own EmbeddingPorts here.
    memory_embedding: object | None = None
    preload: object | None = None
    research_service: object | None = None
    research_artifacts: object | None = None
    mcp_resolve_secret: object | None = None
    mcp_transport: object | None = None
    mcp_artifacts: object | None = None
    routing_configuration: object | None = None


class Bootstrap(ModelBindings, SessionBindings, CommandBindings):
    def __init__(self, engine, *, ports=None):
        from pdos_next.agent.model_configuration.host import runtime_ports

        self.engine, self.ports = engine, ports if ports is not None else runtime_ports(engine)
        self.store = KernelStore(engine)
        self.catalog, self.registry = SkillCatalog(), default_registry()
        self.commands = DomainCommands(
            engine,
            catalog=self.catalog,
            registry=self.registry,
            route=self.route,
            artifacts=self.ports.research_artifacts,
        )
        self.engine._pdos_category_candidate_owner = self
        if self.ports.research_artifacts is not None:
            self.engine._pdos_research_artifacts = self.ports.research_artifacts

    def adapters(self):
        from pdos_next.agent.subtasks.profile_registry import default_profile_registry
        from pdos_next.agent.subtasks.storage import material_store

        from . import enterprise_registration, native_registration

        adapters = KernelAdapters(
            subtask_artifacts=material_store(self),
            route_for=self.route_for,
            project_context=self.project_context,
            verify_result=self.verify_result,
            prepare_candidate=self.prepare_candidate,
            execute_command=self.commands.execute,
            recover_command=self.commands.recover,
            read_tools=dict(self.ports.read_tools),
            provider_client=self.ports.provider_client,
            egress_for=self.ports.egress_for,
            provider_for=self.provider_for,
            preload=self.ports.preload or self.default_preload,
            rate_card_for=self.ports.rate_card_for,
            cost_required=True,
            context_guard=self.check_conversation,
            skill_catalog=self.catalog,
            tool_registry=self.registry,
            skeleton_offload=True,
        )
        registrar = SimpleNamespace(owner=self, adapters=adapters)
        for module in (native_registration, enterprise_registration):
            module.register_agent_bindings(registrar)
        default_profile_registry().register_all_bindings(registrar)
        return registrar.adapters

    def api_ports(self, temporal):
        return ApiPorts(
            writer_for=self.writer_for,
            binding_for=self.binding_for,
            start_workflow=temporal.start,
            signal_workflow=temporal.signal,
            cancel_workflow=temporal.cancel,
            recover_call=self.recover_call,
            routing_configuration=self.ports.routing_configuration,
        )
