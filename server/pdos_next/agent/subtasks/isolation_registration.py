"""Register isolation agent bindings."""


def register_agent_bindings(registrar):
    owner, adapters = registrar.owner, registrar.adapters
    from pdos_next.agent.domain_bindings.host import BoundHost
    from pdos_next.agent.subtasks.extract_profile import ExtractProfile
    from pdos_next.agent.subtasks.mcp_profile import McpProfile

    from .extract_adapter import ExtractReadAdapter
    from .extract_service import ExtractionService
    from .mcp_adapter import McpReadAdapter

    mcp_adapter = McpReadAdapter(
        owner.store,
        owner.catalog,
        resolve_secret=owner.ports.mcp_resolve_secret,
        transport=owner.ports.mcp_transport,
        artifacts=owner.ports.mcp_artifacts,
        graph=McpProfile(BoundHost(owner.store, adapters)),
    )
    adapters.read_tools.update(mcp_adapter.handlers())
    adapters.read_resumes.update(mcp_adapter.resumes())
    adapters.read_restores["mcp.read"] = mcp_adapter.restore

    extract_adapter = ExtractReadAdapter(
        ExtractionService(owner.store, owner.commands, owner.catalog),
        ExtractProfile(
            BoundHost(owner.store, adapters),
            artifact_read=adapters.read_tools["evidence.artifact.read"],
        ),
    )
    adapters.read_tools.update(extract_adapter.handlers())
    adapters.read_restores.update(extract_adapter.restores())
    adapters.read_resumes.update(extract_adapter.resumes())
