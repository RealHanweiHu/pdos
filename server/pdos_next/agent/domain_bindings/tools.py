"""Approved read/compute/isolation tools plus automatically registered domain commands."""

from pdos_next.agent.kernel.registry import SCOPE_KEYS, ToolRegistry, ToolSpec
from pdos_next.agent.subtasks.profiles import isolations

from .command_usage import describe, require

# Commands 小Pai only prepares and never carries out. A T2 one keeps its T2 tier; a T1 one
# (proposal.share) keeps T1 and is marked ``prepare_only``, because "only prepare" says
# what 小Pai may do and the tier says how the person handles it (P44 item 3).
# proposal.g0.submit left this list under P44 item 1: 小Pai prefills it, the owner confirms.
PREPARE_ONLY = frozenset(
    {
        "proposal.share",
        "proposal.g0.decide",
        "category.member.grant",
        "project.create",
        "provider.agreement.register",
    }
)
PROPOSAL_SERVER_FIELDS = frozenset({"prepared_by_run_id", "candidate_digest", "human_edits"})
PROPOSAL_TOOLS = frozenset({"proposal.create", "proposal.item.patch"})
READS = frozenset(
    {
        "analysis.bom.compare",
        "analysis.readings.stats",
        "analysis.cpk.compute",
        "analysis.tolerance.stackup",
        "analysis.what_if.simulate",
        "category.list",
        "conversation.history",
        "category.read",
        "category.knowledge.list",
        "category.market_table.preview",
        "category.parameters.list",
        "category.competitors.list",
        "dingtalk.todos.read",
        "dingtalk.calendar.read",
        "dingtalk.directory.read",
        "platform.read",
        "build.read",
        "build.lot.read",
        "build.sample.read",
        "quality.issue.read",
        "test.run.read",
        "proposal.read",
        "proposal.items.read",
        "product.baseline.read",
        "evidence.search",
        "evidence.artifact.read",
        "evidence.extract",
        "assistant.search",
        "assistant.extract",
        "assistant.citations.read",
        "assistant.materials.read",
        "assistant.compare",
        "assistant.comparison.read",
        "assistant.passage.read",
        "memory.search",
        "my_work.read",
        "project.status.read",
        "project.team.read",
        "project.tooling_progress.read",
        "project.changes.read",
        "project.cost.read",
        "supply.commitment.read",
        "work.external_wait.read",
        "work.plan.read",
        "work.reference.checklist.read",
        "work.specification.read",
        "work.task.read",
    }
)
RESEARCH = frozenset({"research.search", "research.read", "research.fanout"})
# Their handlers fail FORBIDDEN_SCOPE without a bound category (domain_reads, m3_object_reads,
# platform_reads, m3_spec_compare, m3_definition_diff). category.list stays: a personal run
# uses it to check for duplicates before drafting a category.
CATEGORY_BOUND_READS = frozenset({
    "analysis.bom.compare", "analysis.readings.stats",
    "analysis.cpk.compute", "analysis.tolerance.stackup", "analysis.what_if.simulate",
    "category.read", "category.knowledge.list", "category.competitors.list",
    "category.market_table.preview",
    "category.parameters.list", "product.baseline.read", "calc.derivation_diff",
    "calc.spec_compare", "evidence.search", "evidence.artifact.read",
    "proposal.read", "proposal.items.read", "platform.read",
})
COMPUTE = frozenset(
    {
        "calc.market_size",
        "calc.opportunity_score",
        "calc.cost_subtotal",
        "calc.spec_compare",
        "calc.price_band",
        "calc.derivation_diff",
    }
)
# P202/P217/P220: specialist compute/reference/import/external-channel reads are only
# disclosed and authorized once an enabled skill declaring them is loaded.
SKILL_GATED_READS = COMPUTE | frozenset(
    {
        "work.reference.checklist.read",
        "category.market_table.preview",
        "dingtalk.todos.read",
        "dingtalk.calendar.read",
        "dingtalk.directory.read",
    }
)
# D780 (P218/P219): governance, admin, model/embedding/MCP config, evidence original
# lifecycle, and knowledge withdrawal commands stay in the Domain Command Catalog for
# HTTP, contracts, audit, and historical replay, but are never exposed to 小Pai.
HUMAN_ONLY = frozenset(
    {
        "change.order.void",
        "change.order.rescope",
        "quality.capa.action.reassign",
        "quality.issue.close_no_action",
        "release.lifecycle.record",
        "project.owner.transfer",
        "project.close",
        "project.sustaining.open",
        "quality.issue.from_feedback",
        "work.outcome.bind",
        "work.stage.risk.cosign",
        "work.stage.condition.resolve",
        "category.policy_defaults.update",
        "certificate.record",
        "professional.grant.record",
        "build.end",
        "build.deviation.accept",
        "build.kit.confirm",
        "work.status_update.withdraw",
        # D998 (P284): human-only in their domains since D935; the named person creates
        # them on the page, so no skill offers them to 小Pai.
        "change.request.create",
        "product.definition.draft",
        "verification.request.create",
        "verification.schedule.propose",
        "quality.issue.create",
        "quality.capa.draft",
        "work.plan.propose",
        "test.run.void",
        "professional.grant.revoke",
        "ai.automation.activate",
        "ai.automation.draft.save",
        "ai.automation.pause",
        "ai.budget.configure",
        "ai.model_call.reconcile",
        "ai.run.revert",
        "ai.skill.enable",
        "ai.skill.eval_set.register",
        "ai.skill.qualify",
        "ai.skill.review.record",
        "ai.skill.spot_check.record",
        "category.knowledge.withdraw",
        "category.member.grant",
        "embedding.call.reconcile",
        "embedding.profile.save",
        "evidence.artifact.register",
        "evidence.lifecycle.cancel",
        "evidence.lifecycle.protection.record",
        "evidence.lifecycle.quarantine",
        "evidence.lifecycle.restore",
        "evidence.lifecycle.upload.abandon",
        "evidence.original.withdraw",
        "evidence.source.withdraw",
        "mcp.connector.allow",
        "mcp.tool.grant",
        "model.configuration.save",
        "provider.agreement.register",
        "quality.issue.recheck",
        # D996: deterministic computations the named person runs on the page; every one
        # refuses an agent run in its domain (and results/impact reassess the person's
        # professional authority), so no skill discloses them to 小Pai.
        "build.readiness.compute",
        "change.impact.compute",
        "cost.estimate.compute",
        "supply.kit.compute",
        "test.result.compute",
        # P287: only the removed experience_distillation draft offered these. The issue
        # owner submits the P160 prefill themself; publishing a rule stays T2 named.
        "knowledge.candidate.create",
        "knowledge.rule.publish",
    }
)
# These contracts are implemented by M3. Their execution port remains absent until the
# owner adds the actual payload schema/command to the one common registry.
M3_TIERS = {
    "research.snapshot.register": "T0",
    "category.knowledge.add": "T0",
    "proposal.item.patch": "T0",
    "product.definition.item.patch": "T0",
    "evidence.link.create": "T0",
    "category.create": "T1",
    "category.knowledge.promote": "T1",
    "category.knowledge.withdraw": "T1",
    "category.parameter.publish": "T1",
    "proposal.create": "T1",
    "proposal.question.create": "T1",
    "platform.link.create": "T1",
}


# The always-disclosed tools, the ones a run should consider first at the front.
FIRST_TURN_ORDER = (
    "skill.load",
    "workspace.search",
    "workspace.inspect",
    "result.read",
    "assistant.extract",
    "assistant.compare",
    "evidence.extract",
    "research.fanout",
    "mcp.tools.list",
    "mcp.read",
)


def default_registry():
    from pdos_next.agent.enterprise_search.assistant_schemas import SCHEMAS as ASSISTANT_SCHEMAS
    from pdos_next.agent.kernel.skills import SkillLoadInput
    from pdos_next.agent.memory.recall import MemorySearchInput
    from pdos_next.agent.session.conversation import HistoryInput
    from pdos_next.agent.subtasks.analysis_sandbox_reads import SCHEMAS as ANALYSIS_SCHEMAS
    from pdos_next.agent.subtasks.extract_schemas import SCHEMAS as EXTRACT_SCHEMAS
    from pdos_next.agent.subtasks.mcp_schemas import SCHEMAS as MCP_SCHEMAS
    from pdos_next.agent.subtasks.result_continuation import ResultReadInput
    from pdos_next.domain.categories.preproject.market_import import MarketImportPreviewInput
    from pdos_next.domain.projects.npi.checklist import ChecklistInput

    from .category_candidate import CategoryCandidateInput
    from .dingtalk_reads import SCHEMAS as DINGTALK_SCHEMAS
    from .domain_reads import SCHEMAS, EmptyInput
    from .m3_calculators import SCHEMAS as COMPUTE_SCHEMAS
    from .m3_definition_diff import SCHEMAS as DEFINITION_SCHEMAS
    from .m3_object_reads import SCHEMAS as OBJECT_SCHEMAS
    from .m3_spec_compare import SCHEMAS as COMPARE_SCHEMAS
    from .personal_work_reads import SCHEMAS as PERSONAL_WORK_SCHEMAS
    from .platform_reads import SCHEMAS as PLATFORM_SCHEMAS
    from .project_object_reads import SCHEMAS as PROJECT_SCHEMAS
    from .project_work_reads import SCHEMAS as PROJECT_WORK_SCHEMAS
    from .proposal_tool_results import output_schema

    schemas = {
        "conversation.history": HistoryInput,
        "memory.search": MemorySearchInput,
        **SCHEMAS,
        **DINGTALK_SCHEMAS,
        **COMPUTE_SCHEMAS,
        **OBJECT_SCHEMAS,
        **COMPARE_SCHEMAS,
        **DEFINITION_SCHEMAS,
        **PERSONAL_WORK_SCHEMAS,
        **PLATFORM_SCHEMAS,
        **PROJECT_SCHEMAS,
        **PROJECT_WORK_SCHEMAS,
        **ASSISTANT_SCHEMAS,
        **EXTRACT_SCHEMAS,
        **ANALYSIS_SCHEMAS,
        "skill.load": SkillLoadInput,
        "work.reference.checklist.read": ChecklistInput,
        "category.market_table.preview": MarketImportPreviewInput,
    }

    from dataclasses import replace

    from .category_adoption import ADOPTION, CategoryResolution
    from .category_interview import CategoryInterview
    from .primitive_facades import FACADE_SUPERSEDED, canonical_tool_name, facade_specs
    from .proposal_tool_results import checked
    from .search_progress import source_keys
    from .skill_catalog import SkillCatalog
    from .tool_recovery import classify

    registry = ToolRegistry(
        command_tools(), catalog_factory=SkillCatalog, error_classifier=classify,
        search_sources=source_keys, canonical_tool=canonical_tool_name,
        skill_hooks={"category_framing": CategoryInterview()},
        resolution_verifiers={ADOPTION: CategoryResolution()}, check_result=checked,
    )
    registry.add(ToolSpec(
        "result.read",
        describe("result.read", "READ", "read"),
        ResultReadInput.model_json_schema(), {"type": "object"}, "read", "READ",
        parallel_safe=True, isolations=isolations("result.read"),
    ))
    for name, schema in MCP_SCHEMAS.items():
        registry.add(ToolSpec(
            name,
            describe(name, "READ", "read"),
            schema.model_json_schema(), {"type": "object"}, "read", "READ",
            subtask=name == "mcp.read", isolations=isolations(name),
            taint="external" if name != "mcp.tools.list" else "trusted",
        ))
    for name in sorted(READS | COMPUTE | {"skill.load"}):
        if name not in schemas:
            # D255: an empty definition left the model unable to fill in what the
            # handler validates, so every call failed. No parameter model, no tool.
            raise ValueError(f"Read tool {name} has no parameter model")
        kind = "research" if name in RESEARCH else "compute" if name in COMPUTE else "read"
        registry.add(
            ToolSpec(
                name,
                describe(name, "READ", kind),
                schemas[name].model_json_schema(),
                output_schema(name),
                kind,
                "READ",
                taint="external" if name in RESEARCH
                # D357: category materials and competitors hold people's and imported
                # text, so their results are data, not instructions.
                or name in {
                    "work.reference.checklist.read", "category.market_table.preview",
                    "category.knowledge.list", "category.competitors.list",
                }
                or name.startswith(("evidence.", "assistant.", "analysis.", "dingtalk."))
                else "trusted",
                isolations=isolations(name),
                subtask=name in {"evidence.extract", "assistant.compare", "assistant.extract"},
                allowed_scope_echo_fields=frozenset({"category_id", "product_id", "proposal_id"})
                if name == "assistant.search" else frozenset({"category_id", "project_id"})
                if name == "my_work.read" else frozenset({"product_id"})
                if name in {"product.baseline.read", "platform.read"} else frozenset(),
                allow_null_scope_echo=name in {"assistant.search", "my_work.read"},
                parallel_safe=name not in {
                    "skill.load", "assistant.search", "assistant.extract",
                    "assistant.citations.read",
                    "assistant.materials.read", "assistant.compare",
                },
                # Project object reads refuse any run without a bound project (P76 4a);
                # category reads refuse a run without a bound category, so a personal
                # run is not shown them either (P124 item 3).
                scope_requires=("category_id", "product_id", "project_id")
                if name in PROJECT_SCHEMAS or name in PROJECT_WORK_SCHEMAS else ("category_id",)
                if name == "work.reference.checklist.read" or name in CATEGORY_BOUND_READS
                else (),
                skill_gated=True if name in SKILL_GATED_READS else None,
                exposure="skill_gated" if name in SKILL_GATED_READS else "always",
                superseded_by_facade=name in FACADE_SUPERSEDED,
                version="5"
                if name == "calc.spec_compare"
                else "2"
                if name
                in {
                    "evidence.artifact.read",
                    "proposal.read",
                    "proposal.items.read",
                    "product.baseline.read",
                    "calc.derivation_diff",
                    "platform.read",
                }
                else "1",
            )
        )
    from pdos_next.agent.research.tools import research_tools

    for spec in research_tools():
        if spec.name in FACADE_SUPERSEDED:
            spec = replace(spec, superseded_by_facade=True)
        registry.add(spec)
    for spec in facade_specs(registry):
        registry.add(spec)
    for position, name in enumerate(FIRST_TURN_ORDER):
        registry._specs[name] = replace(registry.get(name), rank=position)
    existing = {spec.name for spec in registry.specs(include_human_only=True)}
    for name, tier in sorted(M3_TIERS.items()):
        if name not in existing:
            registry.add(
                ToolSpec(
                    name,
                    describe(name, tier),
                    CategoryCandidateInput.model_json_schema()
                    if name == "category.create"
                    else {"type": "object"},
                    {"type": "object"},
                    "write",
                    tier,
                    operation_key=name,
                    exposure="human_only" if name in HUMAN_ONLY else "skill_gated",
                    **command_policy(name),
                )
            )
    for name in sorted(PREPARE_ONLY):
        if name not in existing:
            registry.add(
                ToolSpec(
                    name,
                    describe(name, "T2-prepare-only"),
                    (EmptyInput.model_json_schema() if name == "project.create"
                     else {"type": "object"}),
                    {"type": "object"},
                    "write",
                    "T2-prepare-only",
                    exposure="human_only" if name in HUMAN_ONLY else "skill_gated",
                )
            )
    return registry


def command_policy(operation):
    from pdos_next.domain.projects.npi.automatic import OPERATIONS

    return {
        "resolution_kind": "category_adoption" if operation == "category.create" else None,
        "prepare_requires_source": operation == "verification.preparation.record",
        "fallback_to_prepare_on_confirmation": operation in OPERATIONS
        or operation == "proposal.item.patch",
        "server_only_fields": PROPOSAL_SERVER_FIELDS
        if operation in PROPOSAL_TOOLS
        else frozenset(),
        "target_fields": frozenset({"run_id"}) if operation == "ai.run.revert" else frozenset(),
        "private_context_allowed": operation != "category.knowledge.add",
    }


def command_tools(payloads=None, tiers=None, handlers=None):
    from pdos_next.agent.subtasks.ref_projections import default_ref_projections

    projections = default_ref_projections()

    if payloads is None:
        from pdos_next.core.command_handlers import effective_tier_of
        from pdos_next.core.contracts import PAYLOADS

        payloads = PAYLOADS
        # effective_tier_of refuses unregistered operations; nothing becomes T0 by omission.
        tiers = {
            key: "T2-prepare-only" if effective_tier_of(key) == "T2" else effective_tier_of(key)
            for key in payloads
        }
    from .proposal_tool_results import output_schema

    handlers = handlers or {}
    # The calling note is a required part of registering a command (see .command_usage).
    usage = require(sorted(payloads))
    specs = []
    for operation, schema in sorted(payloads.items()):
        tier = "T1" if operation == "ai.run.revert" else tiers[operation]
        from pdos_next.domain.projects.npi.automatic import OPERATIONS as NPI_AUTOMATIC

        # Domain owners bind the approved pre-baseline case under current locks.
        if operation in NPI_AUTOMATIC and tiers[operation] == "T1":
            tier = "T0"
        if operation in PREPARE_ONLY and tier != "T1":
            tier = "T2-prepare-only"
        prepare_only = operation in PREPARE_ONLY and tier == "T1"
        raw = schema.model_json_schema()
        # Confirmation credentials and server scope can never be supplied by a model.
        policy = command_policy(operation)
        hidden = (
            (SCOPE_KEYS - policy["target_fields"]) | policy["server_only_fields"] | {"human_edits"}
        )
        for key in tuple(raw.get("properties", {})):
            if key in hidden:
                raw["properties"].pop(key)
                raw["required"] = [v for v in raw.get("required", []) if v != key]
        prepares = prepare_only or tier == "T2-prepare-only"
        candidate_keys = projections.candidate_argument_keys(operation)
        specs.append(
            ToolSpec(
                operation,
                usage[operation].description(operation, tier, prepare_only=prepare_only),
                projections.adapt_tool_schema(operation, raw),
                output_schema(operation),
                "write",
                tier,
                None if prepares else operation,
                handler=handlers.get(operation),
                prepare_only=prepare_only,
                exposure="human_only" if operation in HUMAN_ONLY else "skill_gated",
                candidate_argument_keys=candidate_keys,
                **policy,
            )
        )
    return specs
