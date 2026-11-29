"""P0-1 (P202): tool surface diet, append-only disclosure order, cache-preserving cleanup."""

import json
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import COMPUTE, SKILL_GATED_READS, default_registry
from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.kernel.context_runtime import encoded
from pdos_next.agent.kernel.disclosure import (
    CHAIN_KEY,
    check_growth,
    disclosed_in_run,
    disclosed_names,
    disclosure,
    disclosure_digest,
    record_disclosure,
    skill_operations,
)
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.types import ModelTurn, RunScope, ToolCall
from pdos_next.agent.session.context_admission import fit_messages
from pdos_next.agent.session.context_layout import compare, outline
from pdos_next.core.service import digest
from pdos_next.errors import DomainError
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_gateway import configured_route
from tests.agent.kernel.test_graph import Host, final


def _scope(*, category=False, project=False):
    return RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=uuid4() if (category or project) else None,
        product_id=uuid4() if project else None,
        project_id=uuid4() if project else None,
    )


def _tokens(defs):
    return estimate_tokens(json.dumps(defs, ensure_ascii=False, sort_keys=True))


# --- 1. Skill-gated compute & specialist read tools ---


def test_compute_and_checklist_tools_are_skill_gated_and_reduce_zero_skill_tokens():
    registry = default_registry()
    assert SKILL_GATED_READS == COMPUTE | {
        "work.reference.checklist.read",
        "category.market_table.preview",
        "dingtalk.todos.read",
        "dingtalk.calendar.read",
        "dingtalk.directory.read",
    }
    for name in sorted(SKILL_GATED_READS):
        spec = registry.get(name)
        assert spec.skill_gated is True
        assert spec.requires_loaded_skill is True

    personal = _scope()
    category = _scope(category=True)
    project = _scope(project=True)

    for label, bound, min_savings in (
        ("personal", personal, 3_000),
        ("category", category, 4_500),
        ("project", project, 4_500),
    ):
        trimmed = disclosure(registry, "main", (), scope=bound)
        trimmed_names = {item["name"] for item in trimmed}
        assert not (trimmed_names & SKILL_GATED_READS), label
        assert {"skill.load", "conversation.history", "memory.search", "assistant.search"} <= (
            trimmed_names
        )
        # Re-disclosing the gated read/compute tools measures the exact P202 savings.
        untrimmed = disclosure(registry, "main", SKILL_GATED_READS, scope=bound)
        saved = _tokens(untrimmed) - _tokens(trimmed)
        assert saved >= min_savings, f"{label} saved only {saved} tokens"


@pytest.mark.parametrize(
    "tool_name,owning_skill",
    [
        ("calc.market_size", "opportunity_scoring"),
        ("calc.opportunity_score", "opportunity_scoring"),
        ("calc.cost_subtotal", "proposal_drafting"),
        ("calc.price_band", "price_band"),
        ("calc.spec_compare", "rfq_extraction"),
        ("calc.derivation_diff", "derivative_diff"),
        ("work.reference.checklist.read", "work_management"),
        ("category.market_table.preview", "competitor_comparison"),
        ("dingtalk.todos.read", "dingtalk_workspace"),
        ("dingtalk.calendar.read", "dingtalk_workspace"),
        ("dingtalk.directory.read", "dingtalk_workspace"),
    ],
)
def test_skill_gated_non_write_tools_refuse_without_skill_and_allow_with_owning_skill(
    tool_name, owning_skill
):
    registry = default_registry()
    catalog = SkillCatalog()
    skill = catalog.load(owning_skill, None, lambda *_: True)
    bound = _scope(project=True)

    assert tool_name not in disclosed_names(registry, "main", (), scope=bound)
    assert tool_name in disclosed_names(registry, "main", skill_operations([skill]), scope=bound)

    for loaded, enabled in (({}, True), ({skill.key: skill}, False)):
        with pytest.raises(DomainError) as refused:
            registry.authorize(bound, tool_name, {}, loaded, lambda *_, ok=enabled: ok)
        assert refused.value.code == "FORBIDDEN_SCOPE"
        assert refused.value.message == "此工具需要已加载并已启用的技能包。"
        assert refused.value.detail["reason_key"] == "skill_required"

    authorized = registry.authorize(bound, tool_name, {}, {skill.key: skill}, lambda *_: True)
    assert authorized.name == tool_name


def test_write_tool_refusal_message_and_reason_key_remain_unchanged():
    registry = default_registry()
    bound = _scope(project=True)
    with pytest.raises(DomainError) as refused:
        registry.authorize(bound, "work.task.create", {}, {}, lambda *_: True)
    assert refused.value.code == "FORBIDDEN_SCOPE"
    assert refused.value.message == "写工具需要已加载并已启用的技能包。"
    assert refused.value.detail["reason_key"] == "write_skill_required"


# --- 2. Append-only disclosure order for KV Prompt Cache stability ---


def test_append_only_disclosure_order_preserves_prefix_across_skill_and_group_loads():
    registry = default_registry()
    catalog = SkillCatalog()
    bound = _scope(project=True)

    build_skill = catalog.configuration("build_execution")
    test_skill = catalog.configuration("test_verification")

    step0_defs = disclosure(registry, "main", (), scope=bound)
    step0_names = tuple(item["name"] for item in step0_defs)
    assert step0_names == disclosed_names(registry, "main", (), scope=bound)
    assert list(step0_names) == sorted(step0_names)

    ops1 = set(build_skill.visible_operations(()))
    step1_defs = disclosure(registry, "main", ops1, scope=bound, previous_order=step0_names)
    step1_names = tuple(item["name"] for item in step1_defs)
    assert step1_names[: len(step0_names)] == step0_names
    assert step1_defs[: len(step0_defs)] == step0_defs
    added1 = step1_names[len(step0_names) :]
    assert added1 and list(added1) == sorted(added1)
    assert "build.create" in added1 and "calc.cost_subtotal" in added1
    # Alphabetical order would have inserted build.create before skill.load, breaking cache.
    alpha_names = disclosed_names(registry, "main", ops1, scope=bound)
    assert step1_names != alpha_names
    assert set(step1_names) == set(alpha_names)
    assert disclosure_digest(registry, "main", ops1, scope=bound, previous_order=step0_names) == (
        digest(step1_defs)
    )

    ops2 = set(build_skill.visible_operations(("execution",)))
    step2_defs = disclosure(registry, "main", ops2, scope=bound, previous_order=step1_names)
    step2_names = tuple(item["name"] for item in step2_defs)
    assert step2_names[: len(step1_names)] == step1_names
    assert step2_defs[: len(step1_defs)] == step1_defs
    added2 = step2_names[len(step1_names) :]
    assert added2 and list(added2) == sorted(added2)

    ops3 = ops2 | set(test_skill.visible_operations(("handoff",)))
    step3_defs = disclosure(registry, "main", ops3, scope=bound, previous_order=step2_names)
    step3_names = tuple(item["name"] for item in step3_defs)
    assert step3_names[: len(step2_names)] == step2_names
    assert step3_defs[: len(step2_defs)] == step2_defs
    added3 = step3_names[len(step2_names) :]
    assert added3 and list(added3) == sorted(added3)

    # Chain recording enforces append-only order when preserve_order=True.
    versions = {"tool_definitions": {}}
    for names, defs in (
        (step0_names, step0_defs),
        (step1_names, step1_defs),
        (step2_names, step2_defs),
        (step3_names, step3_defs),
    ):
        value = digest(defs)
        chain = record_disclosure(versions, "main", names, value, preserve_order=True)
        versions = {**versions, CHAIN_KEY: chain, "tool_definitions": {"main": value}}
    assert len(versions[CHAIN_KEY]["main"]["chain"]) == 4
    assert versions[CHAIN_KEY]["main"]["names"] == list(step3_names)
    assert disclosed_in_run(versions, "main", digest(step0_defs))
    assert disclosed_in_run(versions, "main", digest(step3_defs))

    # Re-sorting existing tools fails when preserve_order=True, passes under default False.
    check_growth(step0_names, alpha_names, preserve_order=False)
    with pytest.raises(DomainError) as conflict:
        check_growth(step0_names, alpha_names, preserve_order=True)
    assert conflict.value.code == "VERSION_CONFLICT"
    assert conflict.value.detail["reason_key"] == "disclosure_order_changed"


def test_previous_order_never_smuggles_ineligible_or_duplicate_tools():
    registry = default_registry()
    bound = _scope()  # personal scope: category/project/write tools are ineligible
    names = disclosed_names(
        registry,
        "main",
        (),
        scope=bound,
        previous_order=("skill.load", "skill.load", "build.create", "category.read"),
    )
    assert names[0] == "skill.load"
    assert names.count("skill.load") == 1
    assert "build.create" not in names and "category.read" not in names


# --- 3. Lazy tool_group disclosure on the 4 large engineering skills ---


@pytest.mark.parametrize(
    "skill_key,expected_version,expected_groups,expected_core_writes",
    [
        (
            "build_execution",
            "0.1.6-draft",
            {"execution", "supply_cost", "manufacturing", "authority"},
            {"build.readiness.compute", "build.create", "build.configuration.actual.record"},
        ),
        (
            "test_verification",
            "0.1.3-draft",
            {"handoff", "execution"},
            {
                "verification.preparation.record",
                "verification.request.create",
                "verification.schedule.propose",
            },
        ),
        (
            "change_control",
            "0.1.3-draft",
            {"order", "engineering"},
            {"change.request.create", "change.impact.compute"},
        ),
        (
            "quality_issue",
            "0.1.4-draft",
            {"capa"},
            {
                "quality.issue.create",
                "quality.issue.triage",
                "quality.issue.containment.record",
                "quality.issue.merge",
            },
        ),
    ],
)
def test_four_engineering_skills_use_lazy_tool_groups_and_expand_cleanly(
    skill_key, expected_version, expected_groups, expected_core_writes
):
    registry = default_registry()
    catalog = SkillCatalog()
    skill = catalog.configuration(skill_key)
    bound = _scope(project=True)

    assert skill.version == expected_version
    assert set(skill.group_by_tool.values()) == expected_groups

    all_writes = {n for n in skill.operations if registry.get(n).kind == "write"}
    all_reads = skill.operations - all_writes
    initial_visible = skill.visible_operations(())

    # Every read/compute tool is immediately visible; only core entry writes are ungrouped.
    assert all_reads <= initial_visible
    assert (initial_visible & all_writes) == expected_core_writes
    assert len(expected_core_writes) <= len(all_writes) * 0.4  # >= 60% write reduction
    assert skill.visible_operations(tuple(expected_groups)) == skill.operations

    # Verify real AgentKernel group expansion: initial surface is reduced, group loads widen.
    ordered_groups = sorted(expected_groups)
    turns = [
        ModelTurn(
            calls=(
                ToolCall(
                    id=f"load-{group}",
                    name="skill.load",
                    arguments={"name": f"{skill_key}/{group}"},
                ),
            )
        )
        for group in ordered_groups
    ]
    turns.append(final())
    host = Host(turns)
    kernel = AgentKernel(host, registry)
    pure_graph.execute(kernel, bound, goal="工程技能分组检查", preload=[skill_key])

    visible = [{item["name"] for item in tools} for _, tools in host.prefixes]
    use_facades = kernel.prompt.capabilities.facade_primitives
    expected_now = set(
        disclosed_names(
            registry, operations=initial_visible, scope=bound, facade_primitives=use_facades
        )
    )
    assert visible[0] == expected_now
    for index, group in enumerate(ordered_groups, start=1):
        expected_now |= {n for n, owner in skill.group_by_tool.items() if owner == group}
        assert visible[index] == expected_now
    assert visible[-1] == set(
        disclosed_names(
            registry, operations=skill.operations, scope=bound, facade_primitives=use_facades
        )
    )


# --- 4. Cache-preserving tool-only context cleanup ---


def _cleanup_route():
    return replace(configured_route(), context_window_tokens=12_000, max_output_tokens=1_000)


def _envelope_msg(extra_context=None):
    return {
        "role": "user",
        "content": json.dumps(
            {"goal": "本轮问题原话", "context_ref": str(uuid4()), "context": extra_context or {}},
            ensure_ascii=False,
        ),
    }


def _tool_round(call_id, value, name="category.read"):
    return [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": call_id, "name": name, "arguments": {}}],
        },
        {"role": "tool", "tool_call_id": call_id, "content": encoded(value)},
    ]


def _compact(name, value):
    handle = "synthetic-p202:" + value["label"]
    return {
        "omitted": True,
        "result_handle": handle,
        "read_more": {"tool": "result.read", "arguments": {"handle": handle, "page": 1}},
    }


def test_pure_tool_cleanup_preserves_envelope_and_reports_loop_invalidation():
    original = [
        _envelope_msg(),
        *_tool_round("r1", {"label": "r1", "body": "原文" * 1_400}),
        *_tool_round("r2", {"label": "r2", "body": "原文" * 1_400}),
        *_tool_round("r3", {"label": "r3", "body": "原文" * 1_400}),
        *_tool_round("latest", {"receipt_id": str(uuid4()), "body": "终"}),
    ]
    saved = deepcopy(original)
    reduced, budget = fit_messages(
        _cleanup_route(), "fixed", [], original, compact_tool=_compact, allow_envelope=True
    )
    assert original == saved
    # Envelope is byte-for-byte preserved; invalidation starts at first cleaned tool (index 2).
    assert reduced[0] == original[0]
    assert reduced[1] == original[1]
    assert reduced[2] != original[2]
    assert reduced[-2] == original[-1]
    assert budget["cleanup"]["applied"] is True
    assert budget["cleanup"]["cache_invalidation_from_message"] == 2
    assert len(reduced) == len(original) + 1
    assert reduced[-1]["role"] == "user"
    tail = json.loads(reduced[-1]["content"])
    assert tail == {
        "type": "context_reductions",
        "source": "runtime_state",
        "reductions": budget["reductions"],
    }
    assert all(item["kind"] == "older_tool_result" for item in budget["reductions"])

    # Prefix layout comparison recognizes the preserved envelope and names "tool_cleanup".
    segments = {"system": 40, "tools": 20}
    before_outline = outline(
        prompt_digest="a" * 64, tools_digest="b" * 64, segments=segments, messages=original
    )
    after_outline = outline(
        prompt_digest="a" * 64, tools_digest="b" * 64, segments=segments, messages=reduced
    )
    diff = compare(
        before_outline,
        after_outline,
        cleanup_applied=True,
        reductions=budget["reductions"],
    )
    assert diff["reason"] == "tool_cleanup"
    assert diff["first_changed"] == "loop"
    assert diff["first_changed_message"] == 2
    assert diff["shared_chunks"] == 4  # system, tools, envelope, assistant(r1)

    # Re-admitting the compacted checkpoint is a no-op.
    repeated, next_budget = fit_messages(
        _cleanup_route(), "fixed", [], reduced, compact_tool=_compact, allow_envelope=True
    )
    assert repeated == reduced and not next_budget["cleanup"]["applied"]


def test_second_tool_cleanup_batch_preserves_envelope_and_first_compacted_prefix():
    first_state = [
        _envelope_msg(),
        *_tool_round("r1", {"label": "r1", "body": "原文" * 1_400}),
        *_tool_round("r2", {"label": "r2", "body": "原文" * 1_400}),
        *_tool_round("r3", {"label": "r3", "body": "原文" * 1_400}),
        *_tool_round("r4", {"label": "r4", "body": "原文" * 400}),
    ]
    after_first, budget1 = fit_messages(
        _cleanup_route(), "fixed", [], first_state, compact_tool=_compact, allow_envelope=True
    )
    assert after_first[0] == first_state[0]
    assert budget1["cleanup"]["cache_invalidation_from_message"] == 2
    # Add more tool rounds until a second overflow occurs.
    second_state = [
        *after_first,
        *_tool_round("r5", {"label": "r5", "body": "原文" * 1_400}),
        *_tool_round("r6", {"label": "r6", "body": "原文" * 1_400}),
        *_tool_round("latest", {"receipt_id": str(uuid4()), "body": "终"}),
    ]
    after_second, budget2 = fit_messages(
        _cleanup_route(), "fixed", [], second_state, compact_tool=_compact, allow_envelope=True
    )
    assert after_second[0] == second_state[0] == first_state[0]
    assert budget2["cleanup"]["applied"] is True
    # Already-compacted messages stay untouched, so invalidation starts later than index 2.
    assert budget2["cleanup"]["cache_invalidation_from_message"] > 2
    assert json.loads(after_second[-1]["content"])["type"] == "context_reductions"


def test_post_tool_envelope_reduction_moves_notices_into_envelope_without_duplication():
    # Tool cleanup frees >= 20%F, yet proposal detail keeps the request over focus so the
    # envelope must still shrink: notices consolidate into messages[0], no tail duplicate.
    state = [
        _envelope_msg(
            {
                "proposal": {
                    "id": "prop-1",
                    "items": [{"item_id": "item-1", "content": {"body": "详" * 6_500}}],
                }
            }
        ),
        *_tool_round("r1", {"label": "r1", "body": "原文" * 1_600}),
        *_tool_round("latest", {"receipt_id": str(uuid4()), "body": "终"}),
    ]
    reduced, budget = fit_messages(
        _cleanup_route(), "fixed", [], state, compact_tool=_compact, allow_envelope=True
    )
    assert not budget["over_focus"]
    assert reduced[0] != state[0]
    assert budget["cleanup"]["cache_invalidation_from_message"] == 0
    assert len(reduced) == len(state)
    assert reduced[-1] == state[-1]
    envelope = json.loads(reduced[0]["content"])
    assert envelope["context_reductions"] == budget["reductions"]
    assert {item["kind"] for item in budget["reductions"]} == {
        "older_tool_result",
        "object_detail_directory",
    }
