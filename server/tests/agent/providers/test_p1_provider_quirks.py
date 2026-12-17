"""P206: schema-driven provider quirks adapter. Synthetic wire, never an external call."""

import ast
import json
from dataclasses import replace
from pathlib import Path

import pytest

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.domain.categories.preproject.category_schemas import CONTENT_TYPES
from pdos_next.providers import agent_wire, quirks
from pdos_next.providers.agent_client import parse_turn, tool_name
from pdos_next.providers.quirks import (
    ALL_RULES,
    CATEGORY_CONTENT_ARRAYS,
    MINIMAX_CODEC,
    QuirkProfile,
    Quirks,
    allowed_types,
    inline_refs,
    quirks_for,
)
from tests.agent.kernel.test_native_protocols import reply, route

M3 = Quirks(argument_rules=ALL_RULES)


def minimax(model="MiniMax-M3"):
    return replace(route("openai-compatible"), base_url="https://api.minimax.cn/v1",
                   model=model, version=model)


def schema(name):
    return default_registry().get(name).input_schema


def test_core_wire_names_no_model_and_no_business_tool():
    source = Path(agent_wire.__file__).read_text()
    constants = [node.value for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    body = [value for value in constants if not value.startswith(("Native assistant", "\n"))]
    assert not [value for value in body if "MiniMax-M3" in value
                or value in {"category.create", "proposal.create"}]
    assert "def _category_arguments" not in source and "def _proposal_list" not in source


def test_profiles_are_selected_by_route_and_union_their_repairs():
    assert quirks_for(route("openai-compatible")) == Quirks(
        argument_rules=(quirks.DECIMAL_TEXT,))
    other = quirks_for(minimax("MiniMax-M3.1-Flash"))
    assert other.keys == ("minimax-functions",) and other.inline_schema_refs
    assert other.argument_rules == (quirks.DECIMAL_TEXT,) and not other.protocol_example
    m3 = quirks_for(minimax())
    assert m3.keys == ("minimax-functions", "minimax-m3")
    assert m3.argument_rules == ALL_RULES and m3.protocol_example
    assert m3.overlays == (CATEGORY_CONTENT_ARRAYS,)


def test_a_registered_profile_plugs_in_without_touching_the_wire(monkeypatch):
    monkeypatch.setattr(quirks, "PROFILES", list(quirks.PROFILES))
    custom = replace(route("openai-compatible"), model="example-model")
    quirks.register(QuirkProfile(key="example", codec=custom.agent_response_codec,
                                 models=frozenset({"example-model"}),
                                 argument_rules=(quirks.ITEM_ENVELOPE,)))
    with pytest.raises(ValueError):
        quirks.register(QuirkProfile(key="example", codec=MINIMAX_CODEC))
    tool = {"type": "object", "properties": {"tags": {"type": "array",
                                                      "items": {"type": "string"}}}}
    assert agent_wire.business_arguments(custom, "any.tool", {"tags": {"item": ["a"]}},
                                         tool) == {"tags": ["a"]}
    assert agent_wire.business_arguments(route("openai-compatible"), "any.tool",
                                         {"tags": {"item": ["a"]}}, tool) == {
        "tags": {"item": ["a"]}}


@pytest.mark.parametrize(("value", "declared", "expected"), [
    ({"item": ["a", "b"]}, {"type": "array"}, ["a", "b"]),
    ({"item": {"k": 1}}, {"type": "array"}, [{"k": 1}]),
    ("", {"type": "array"}, []),
    ({}, {"type": "array"}, []),
    ({}, {"anyOf": [{"type": "string"}, {"type": "null"}]}, None),
    ({}, {"anyOf": [{"type": "array"}, {"type": "null"}]}, None),
    ('["x"]', {"type": "array"}, ["x"]),
    ('{"a": 1}', {"type": "object", "properties": {"a": {"type": "integer"}}}, {"a": 1}),
])
def test_each_repair_applies_only_to_a_value_the_schema_can_never_accept(value, declared,
                                                                       expected):
    wrapped = {"type": "object", "properties": {"field": declared}}
    assert M3.decode_arguments("t", {"field": value}, wrapped) == {"field": expected}


@pytest.mark.parametrize(("value", "declared"), [
    ({"item": ["a"]}, {"type": "object"}),  # an object is allowed: kept
    ({"item": ["a"]}, {}),  # nothing is known: kept
    ("", {"type": "string"}),
    ('["x"]', {"anyOf": [{"type": "string"}, {"type": "array"}]}),
    ({}, {"type": "string"}),  # neither null nor array: the domain refuses it
    ({"item": ["a"], "extra": 1}, {"type": "array"}),
    ("not json", {"type": "array"}),
    ('{"a": 1}', {"type": "array"}),  # decodes, but to the wrong container
])
def test_values_the_schema_accepts_or_cannot_explain_are_never_changed(value, declared):
    wrapped = {"type": "object", "properties": {"field": declared}}
    assert M3.decode_arguments("t", {"field": value}, wrapped) == {"field": value}


def test_valid_registered_arguments_pass_through_unchanged():
    valid = {"title": "合成提案", "entry_kind": "new_product", "source_refs": [],
             "groups": {"items": [{"kind": "section", "content": {"key": "worth_it",
                                                                  "text": "合成"},
                                   "source_refs": []}], "questions": []}}
    assert M3.decode_arguments("proposal.create", valid, schema("proposal.create")) == valid
    category = {"key": "portable-tool", "name": "便携工具", "purpose": "维护", "groups": {
        "knowledge": [{"kind": "boundary", "content": {"definition": "便携", "includes": ["整机"],
                                                       "material": {"item": ["原文"]}}}],
        "parameters": [{"key": "p", "name": "压力", "value_type": "number",
                        "direction": "higher", "change_note": "首版", "unit": None}],
    }}
    assert M3.decode_arguments("category.create", category,
                               schema("category.create")) == category


def test_undeclared_tools_and_fields_are_left_to_domain_validation():
    groups = {"items": {"item": []}}
    assert M3.decode_arguments("proposal.item.patch", {"groups": groups},
                               schema("proposal.item.patch")) == {"groups": groups}
    assert M3.decode_arguments("proposal.create", {"groups": groups}, None) == {"groups": groups}


def test_category_overlay_matches_the_domain_content_models():
    for kind, model in CONTENT_TYPES.items():
        declared = inline_refs(model.model_json_schema()).get("properties", {})
        arrays = {name for name, field in declared.items()
                  if "array" in (allowed_types(field) or set())}
        assert set(CATEGORY_CONTENT_ARRAYS.arrays.get(kind, ())) == arrays, kind


def test_new_array_fields_decode_from_the_registered_schema_alone():
    # Top-level proposal arrays were never in the old hard-coded list.
    arguments = {"title": "合成", "entry_kind": "new_product", "source_refs": "",
                 "context_refs": {"item": []}, "groups": json.dumps({"questions": ""})}
    decoded = M3.decode_arguments("proposal.create", arguments, schema("proposal.create"))
    assert decoded["source_refs"] == [] and decoded["context_refs"] == []
    assert decoded["groups"] == {"questions": []}


def test_parse_turn_repairs_against_the_tools_sent_and_replay_matches_old_ledgers():
    args = {"groups": {"knowledge": [{"kind": "competitor", "content": {
        "metrics": {}, "segment_refs": {"item": []}}}]}}
    value = reply("openai-compatible", tools=True)
    native = value["choices"][0]["message"]
    native["tool_calls"][0]["function"] = {"name": tool_name("category.create"),
                                           "arguments": json.dumps(args)}
    tools = [default_registry().get("category.create").definition()]
    turn = parse_turn(value, minimax(), tools=tools)
    content = turn.calls[0].arguments["groups"]["knowledge"][0]["content"]
    assert content == {"metrics": [], "segment_refs": []}
    assert parse_turn(value, minimax()).calls[0].arguments == args
    recorded = {"role": "assistant", "content": turn.text,
                "tool_calls": [call.model_dump(mode="json") for call in turn.calls],
                "provider_continuation": turn.continuation}
    assert agent_wire.restore_assistant(minimax(), recorded, tools=tools) == [native]
    # An older ledger that only repaired the array envelopes still replays.
    recorded["tool_calls"][0]["arguments"] = {"groups": {"knowledge": [{
        "kind": "competitor", "content": {"metrics": {}, "segment_refs": []}}]}}
    assert agent_wire.restore_assistant(minimax(), recorded, tools=tools) == [native]


@pytest.mark.parametrize("model_name", ["qwen3.8-flash", "qwen3.8-max"])
@pytest.mark.parametrize("mode", ["tools", "auto"])
def test_qwen38_repairs_json_encoded_container_arguments(model_name, mode):
    qwen = replace(
        route("openai-compatible"),
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        model=model_name,
        version=model_name,
        openai_response_mode=mode,
    )
    selected = quirks_for(qwen)
    assert selected.argument_rules == (quirks.JSON_CONTAINER, quirks.DECIMAL_TEXT)
    assert not selected.inline_schema_refs and not selected.protocol_example
    tool = {
        "type": "object",
        "properties": {
            "citation_ids": {"type": "array", "items": {"type": "string"}},
            "params": {"type": "object"},
            "question": {"type": "string"},
        },
    }
    repaired = agent_wire.business_arguments(
        qwen,
        "assistant.extract",
        {
            "citation_ids": '["f472bda2-f790-5b31-81ea-3b490b681df3"]',
            "params": '{"reference_id": "f472bda2-f790-5b31-81ea-3b490b681df3"}',
            "question": "提取测试压力",
        },
        tool,
    )
    assert repaired == {
        "citation_ids": ["f472bda2-f790-5b31-81ea-3b490b681df3"],
        "params": {"reference_id": "f472bda2-f790-5b31-81ea-3b490b681df3"},
        "question": "提取测试压力",
    }


def test_fractional_numbers_become_decimal_text_where_the_schema_allows_it_on_every_route():
    """12-17 Qwen BIZ-03: weight 0.25 as a JSON number failed the read proof and the run."""
    arguments = {"criteria": [{"key": "market_size", "score": 4, "weight": 0.25},
                              {"key": "feasibility", "score": 3.5, "weight": 1e-05}]}
    for selected in (route("openai-compatible"), minimax()):
        repaired = agent_wire.business_arguments(
            selected, "calc.opportunity_score", arguments, schema("calc.opportunity_score"))
        assert repaired == {"criteria": [
            {"key": "market_size", "score": 4, "weight": "0.25"},
            {"key": "feasibility", "score": "3.5", "weight": "0.00001"}]}
    number_only = {"type": "object", "properties": {"x": {"type": "number"}}}
    assert agent_wire.business_arguments(route("openai-compatible"), "t", {"x": 0.5},
                                         number_only) == {"x": 0.5}
    # More than 15 significant digits may have lost digits: left for the domain to refuse.
    long = 0.12345678901234567
    assert agent_wire.business_arguments(
        route("openai-compatible"), "calc.opportunity_score",
        {"criteria": [{"key": "k", "score": long}]}, schema("calc.opportunity_score"),
    )["criteria"][0]["score"] == long
    # A ledger recorded before the rule keeps the number and still replays.
    assert agent_wire.business_arguments(
        route("openai-compatible"), "calc.opportunity_score", arguments,
        schema("calc.opportunity_score"), rules=quirks.BEFORE_DECIMAL_RULES) == arguments
