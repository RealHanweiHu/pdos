"""Register research agent bindings."""

from pdos_next.errors import DomainError


def register_agent_bindings(registrar):
    owner, adapters = registrar.owner, registrar.adapters
    if owner.ports.research_service is not None:
        from pdos_next.agent.domain_bindings.category_research_refs import CategoryResearchRefs
        from pdos_next.agent.domain_bindings.host import BoundHost
        from pdos_next.agent.research.tools import ResearchToolHost
        from pdos_next.agent.subtasks.research_profile import ResearchProfile

        from .registered_snapshot_reads import RegisteredSnapshotReads
        from .research_adapter import ResearchReadAdapter
        from .research_instruction import ResearchInstruction

        artifacts = owner.ports.research_artifacts
        if artifacts is None:
            raise DomainError("SOURCE_UNAVAILABLE", "研究作业存储尚未绑定。")
        researcher = ResearchProfile(
            BoundHost(owner.store, adapters),
            artifacts=artifacts,
            registered_reads=RegisteredSnapshotReads(owner.store),
            instruction_for=ResearchInstruction(owner.store, owner.catalog),
        )
        tool_host = ResearchToolHost(
            owner.ports.research_service,
            researcher=researcher,
            parameter_versions=owner.research_parameters,
        )
        research_adapter = ResearchReadAdapter(
            tool_host,
            artifacts,
            user_messages=owner.research_messages,
            read_refs=CategoryResearchRefs(owner.store, artifacts),
            observed_search_urls=owner.research_observed_urls,
        )
        adapters.read_tools.update(research_adapter.handlers())
        owner._history_readers.update(
            {
                name: (
                    lambda scope, args, previous, consumer, restore=restore: restore(
                        scope, args, previous
                    )
                )
                for name, restore in research_adapter.restores().items()
            }
        )
        owner._history_readers["research.fanout"] = research_adapter.admit_history
        adapters.read_restores.update(research_adapter.restores())
        adapters.read_resumes["research.fanout"] = research_adapter.resume
