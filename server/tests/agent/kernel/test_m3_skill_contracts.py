"""Executable skill examples and native wire contracts; no DB, model or network."""

import json
import re
from copy import deepcopy

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings.answer_schema import BusinessAnswer
from pdos_next.agent.domain_bindings.category_candidate import CategoryCandidateInput
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.prompts import PromptCatalog, capabilities
from pdos_next.agent.kernel.types import Clarification, WireAgentOutput, reply_channels
from pdos_next.agent.research.tools import FanoutInput
from pdos_next.domain.categories.preproject.evidence_schemas import ClaimWithdraw

SKILLS = ("category_framing", "proposal_drafting", "public_research")


def skill(key, *, prompt_version=None):
    return SkillCatalog(prompt_version=prompt_version).load(key, None, lambda *_: True)


def example(key, contract, *, prompt_version=None):
    matches = re.findall(
        rf"```json {re.escape(contract)}\n(.*?)\n```",
        skill(key, prompt_version=prompt_version).content,
        re.S,
    )
    assert len(matches) == 1, f"Expected one executable {contract} example"
    return json.loads(matches[0])


@pytest.mark.parametrize("key", SKILLS)
def test_skill_declares_actual_native_wire_schema(key):
    active_version = PromptCatalog().active_version
    current = skill(key)
    expected_schema = (
        reply_channels(BusinessAnswer, version=active_version)
        if capabilities(active_version).native_output
        else WireAgentOutput.model_json_schema()
    )
    assert current.metadata["output_schema"] == expected_schema
    legacy_schema = skill(key, prompt_version="1.0.0").metadata["output_schema"]
    assert legacy_schema == WireAgentOutput.model_json_schema()
    expected = {
        "category_framing": "0.5.0-draft", "proposal_drafting": "0.2.5-draft",
        "public_research": "0.2.4-draft",
    }
    assert current.version == expected.get(key, "0.2.3-draft")
    registry = default_registry()
    for operation in current.metadata["allowed_operations"]:
        assert registry.get(operation["tool"]).tier == operation["tier"]
    SkillCatalog().validate_registry(registry)


def test_documented_clarification_round_trip_and_three_question_limit():
    raw = example("category_framing", "wire")
    if capabilities(PromptCatalog().active_version).native_output:
        clarification = Clarification.model_validate(raw)
        question = clarification.questions[0]
        assert question.recommended.value in {o.value for o in question.options}
        assert question.recommended.reason
        assert "answer" not in raw["questions"][0]
        assert "preselected" not in raw["questions"][0]
        over = deepcopy(raw)
        over["questions"] *= 4
        with pytest.raises(ValidationError):
            Clarification.model_validate(over)

    legacy_raw = example("category_framing", "wire", prompt_version="1.0.0")
    wire = WireAgentOutput.model_validate(legacy_raw)
    question = wire.questions[0]
    assert wire.status == "needs_input"
    assert question.recommended.value in {o.value for o in question.options}
    assert question.recommended.reason
    assert "assumptions" in json.loads(wire.result_json)
    assert "answer" not in legacy_raw["questions"][0]
    assert "preselected" not in legacy_raw["questions"][0]
    legacy_raw["questions"] *= 4
    with pytest.raises(ValidationError):
        WireAgentOutput.model_validate(legacy_raw)


def test_documented_category_maps_boundary_scenario_assumption_and_unknown_parameters():
    raw = example("category_framing", "category.create")
    candidate = CategoryCandidateInput.model_validate(raw)
    assert set(raw) == {"key", "name", "purpose", "groups"}
    knowledge = {entry.kind: entry for entry in candidate.groups.knowledge}
    assert knowledge["boundary"].content["definition"]
    assert knowledge["boundary"].content["edge_cases"]
    assert knowledge["segment"].content["jtbd"]
    assert set(knowledge["research_question"].content["assumption"]) == {
        "statement", "basis", "validation", "related",
    }
    parameter = candidate.groups.parameters[0]
    assert parameter.change_note
    assert parameter.standard_condition is None
    assert parameter.method is None
    assert parameter.acceptance_criterion is None
    assert candidate.groups.snapshot_refs == []


@pytest.mark.parametrize("invalid_field", ["parameter_skeleton", "assumptions", "research"])
def test_display_fields_cannot_be_passed_as_category_tool_arguments(invalid_field):
    raw = example("category_framing", "category.create")
    raw[invalid_field] = []
    with pytest.raises(ValidationError):
        CategoryCandidateInput.model_validate(raw)


def test_parameter_expert_pending_is_a_research_question_not_a_parameter_field():
    raw = example("category_framing", "category.create")
    invalid = deepcopy(raw)
    invalid["groups"]["parameters"][0]["expert_pending"] = True
    with pytest.raises(ValidationError):
        CategoryCandidateInput.model_validate(invalid)
    del raw["groups"]["parameters"][0]["change_note"]
    with pytest.raises(ValidationError):
        CategoryCandidateInput.model_validate(raw)


def test_research_example_has_only_actual_task_inputs():
    raw = example("public_research", "research.fanout")
    assert FanoutInput.model_validate(raw).tasks[0].focus
    raw["tasks"][0]["parameter_refs"] = []
    with pytest.raises(ValidationError):
        FanoutInput.model_validate(raw)


def test_claim_withdraw_example_is_actual_t1_without_confirmation_fabrication():
    raw = example("proposal_drafting", "evidence.claim.withdraw")
    assert ClaimWithdraw.model_validate(raw).confirmation_token is None
    assert "evidence.claim.withdraw" in skill("proposal_drafting").operations
    assert default_registry().get("evidence.claim.withdraw").tier == "T1"


PROJECT_SKILLS = (
    "work_management",
    "build_execution",
    "quality_issue",
    "test_verification",
    "change_control",
    "release_handover",
)
# Administrator and human_only surfaces stay outside every skill's authorization.
# D780 (P218/P219): project.create is owned by proposal_drafting strictly as T2-prepare-only.
GOVERNANCE = ("ai.", "mcp.connector", "mcp.tool.grant", "model.", "provider.")


# Strictness of a declared tier. P241 moved 12 internal decisions from T2 to T1 in the
# registry; a skill that still declares the stricter T2-prepare-only is safe (the label is
# metadata, never shown to the model nor read at run time), while one declaring a looser
# tier than the registry would be wrong (D898). Re-labelling would change the skill
# digest and void every tenant's T0 qualification of that skill for a no-op.
STRICTNESS = {"READ": 0, "T0": 1, "T1": 2, "T2-prepare-only": 3}


@pytest.mark.parametrize("key", [entry["key"] for entry in SkillCatalog().index])
def test_every_skill_operation_declares_the_registered_tier(key):
    registry = default_registry()
    for operation in skill(key).metadata["allowed_operations"]:
        registered = registry.get(operation["tool"]).tier
        assert STRICTNESS[operation["tier"]] >= STRICTNESS[registered], (
            key, operation["tool"], operation["tier"], registered)


@pytest.mark.parametrize("key", PROJECT_SKILLS)
def test_project_skills_bind_the_project_context_profile(key):
    current = skill(key)
    profile = SkillCatalog().contexts["profiles"]["project"]
    assert current.metadata["context_schema"]["properties"] == profile["properties"]
    assert current.metadata["context_schema"]["required"] == profile["required"]


@pytest.mark.parametrize("key", [entry["key"] for entry in SkillCatalog().index])
def test_no_skill_authorizes_governance_or_t2_execution(key):
    # Policy drift check over every package (D29): non-negotiable 1 keeps T2 human-only.
    registry = default_registry()
    for operation in skill(key).metadata["allowed_operations"]:
        name = operation["tool"]
        assert not name.startswith(GOVERNANCE), name
        assert registry.get(name).tier in {"READ", "T0", "T1", "T2-prepare-only"}
        if registry.get(name).tier == "T2-prepare-only":
            assert registry.get(name).operation_key is None, name


def test_project_skills_cover_the_registered_manufacturing_chain():
    """The S2–S5 write commands are reachable through a declared method, not by tool presence."""
    catalog = SkillCatalog()
    authorized = set()
    for entry in catalog.index:
        authorized |= catalog.configuration(entry["key"]).operations
    families = ("work.", "build.", "npi.", "supply.", "cost.", "quality.", "test.", "verification.",
                "change.", "release.", "integration.", "engineering.")
    registry = default_registry()
    registered = {
        definition["name"] for definition in registry.definitions()
        if definition["name"].startswith(families)
        and registry.get(definition["name"]).requires_loaded_skill
    }
    assert registered and registered <= authorized
