"""Register native agent bindings."""


def register_agent_bindings(registrar):
    owner, adapters = registrar.owner, registrar.adapters
    from pdos_next.agent.subtasks.analysis_sandbox_reads import AnalysisReads

    from .dingtalk_reads import DingTalkReads
    from .domain_reads import DomainReads
    from .m3_calculators import ENGINES, handlers
    from .m3_definition_diff import DefinitionDiffReads
    from .m3_object_reads import M3ObjectReads
    from .m3_spec_compare import SpecCompareReads
    from .market_table_reads import MarketTableReads
    from .npi_reference_reads import NpiReferenceReads
    from .personal_work_reads import PersonalWorkReads
    from .platform_reads import PlatformReads
    from .project_object_reads import ProjectObjectReads
    from .project_work_reads import ProjectWorkReads

    domain_reads = DomainReads(owner.store, owner.commands)
    definition_diff = DefinitionDiffReads(owner.store, owner.commands, domain_reads)
    spec_compare = SpecCompareReads(owner.store, owner.commands, owner.catalog)
    personal_work_reads = PersonalWorkReads(owner.store, owner.commands)
    platform_reads = PlatformReads(owner.store, owner.commands)
    project_reads = ProjectObjectReads(owner.store, owner.commands)
    project_work_reads = ProjectWorkReads(owner.store, owner.commands)
    npi_references = NpiReferenceReads(owner.store, owner.commands)
    market_tables = MarketTableReads(owner.store, owner.commands)
    analysis = AnalysisReads(owner.store, owner.commands)
    dingtalk_reads = DingTalkReads(owner.store, owner.commands)
    local_reads = {
        **analysis.handlers(),
        **domain_reads.handlers(),
        **definition_diff.handlers(),
        **M3ObjectReads(owner.store, owner.commands).handlers(),
        **handlers,
        **spec_compare.handlers(),
        **personal_work_reads.handlers(),
        **platform_reads.handlers(),
        **project_reads.handlers(),
        **project_work_reads.handlers(),
        **npi_references.handlers(),
        **market_tables.handlers(),
    }

    owner._history_readers = {
        name: (lambda scope, args, previous, consumer, callback=callback: callback(scope, args))
        for name, callback in local_reads.items()
        if name not in owner.ports.read_tools  # Custom host callbacks are not proven local.
    }
    owner._history_readers.update(
        {
            name: (lambda scope, args, previous, consumer, engine=engine: engine.calculate(args))
            for name, engine in ENGINES.items()
        }
    )
    adapters.read_tools.update(
        {**local_reads, **dingtalk_reads.handlers(), **owner.ports.read_tools}
    )
    adapters.compute_engines.update(ENGINES)
    for reader in (
        analysis,
        dingtalk_reads,
        domain_reads,
        spec_compare,
        definition_diff,
        personal_work_reads,
        platform_reads,
        project_reads,
        project_work_reads,
        npi_references,
        market_tables,
    ):
        adapters.read_restores.update(
            {
                name: callback
                for name, callback in reader.restores().items()
                if reader is not domain_reads or name not in owner.ports.read_tools
            }
        )
