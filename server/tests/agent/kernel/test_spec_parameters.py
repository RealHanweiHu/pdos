"""P198: a mapped spec item takes key, value type and unit from its parameter version."""

import json
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest

import pdos_next.core.models  # noqa: F401  # Load ORM models in the app's import order.
from pdos_next.agent.domain_bindings import spec_parameters
from pdos_next.agent.kernel.skills import SkillCatalog
from pdos_next.domain.categories.preproject.schemas import ItemPatch, ProposalCreate
from pdos_next.errors import DomainError


@pytest.fixture
def parameter(monkeypatch):
    version = SimpleNamespace(parameter_id=uuid4(), version=1, key="endurance_tires",
                              name="续航补气次数", value_type="number", unit="次")

    def lookup(session, run, identity, number, path):
        if identity != version.parameter_id or number != version.version:
            spec_parameters.fail("VALIDATION_FAILED", "parameter_unreadable",
                                 f"{path}.content.parameter_id：{spec_parameters.PARAMETER_UNREADABLE}",
                                 fields=[{"path": f"{path}.content.parameter_id",
                                          "type": "parameter_unreadable"}])
        return version

    monkeypatch.setattr(spec_parameters, "_parameter", lookup)
    return version


def spec(version, **content):
    return {"op": "upsert", "kind": "spec", "content": {
        "parameter_id": str(version.parameter_id), "parameter_version": 1, "value": 8,
        "availability": "known", "item_status": "ai_draft", **content,
    }}


def fill(operation, arguments):
    return spec_parameters.fill_spec_parameters(None, None, operation, arguments)


def test_a_mapped_patch_item_is_completed_from_its_parameter_version(parameter):
    arguments = {"proposal_id": str(uuid4()), "ops": [spec(parameter, parameter_version="1")]}
    filled = fill("proposal.item.patch", arguments)
    content = filled["ops"][0]["content"]
    assert (content["key"], content["parameter"], content["value_type"], content["unit"]) == (
        "endurance_tires", "续航补气次数", "number", "次",
    )
    assert "key" not in arguments["ops"][0]["content"]  # The model's arguments stay as sent.
    assert ItemPatch.model_validate(filled).ops[0].content["key"] == "endurance_tires"


def test_a_mapped_create_item_is_completed_too_and_other_items_are_left_alone(parameter):
    section = {"kind": "section", "content": {"key": "summary", "text": "要点"}}
    unmapped = {"kind": "spec", "content": {"key": "standby_days", "parameter": "待机天数",
                                            "value_type": "number", "unit": "天",
                                            "availability": "unknown"}}
    arguments = {"title": "提案", "entry_kind": "new_product", "groups": {
        "items": [section, {k: v for k, v in spec(parameter).items() if k != "op"}, unmapped],
        "questions": []}}
    filled = fill("proposal.create", arguments)
    items = filled["groups"]["items"]
    assert items[0] == section and items[2] == unmapped
    assert items[1]["content"]["key"] == "endurance_tires"
    ProposalCreate.model_validate(filled)


@pytest.mark.parametrize("field, value", [
    ("key", "endurance"), ("value_type", "range"), ("unit", "times"),
])
def test_a_written_field_that_disagrees_is_refused_with_the_way_out(parameter, field, value):
    arguments = {"ops": [{"op": "upsert", "kind": "section", "content": {}},
                         spec(parameter, **{field: value})]}
    with pytest.raises(DomainError) as raised:
        fill("proposal.item.patch", arguments)
    assert raised.value.detail["reason"] == "spec_parameter_mismatch"
    assert raised.value.detail["fields"] == [
        {"path": f"ops.1.content.{field}", "type": "spec_parameter_mismatch"}
    ]
    assert "可以省略" in raised.value.message


def test_written_fields_that_agree_are_kept(parameter):
    arguments = {"ops": [spec(parameter, key="endurance_tires", unit="次", parameter="续航")]}
    content = fill("proposal.item.patch", arguments)["ops"][0]["content"]
    assert content["parameter"] == "续航" and content["value_type"] == "number"


def test_a_version_row_id_is_refused_with_which_field_to_use(parameter):
    arguments = {"ops": [spec(parameter, parameter_id=str(uuid4()))]}
    with pytest.raises(DomainError) as raised:
        fill("proposal.item.patch", arguments)
    assert raised.value.detail["reason"] == "parameter_unreadable"
    assert "不是该项的 id" in raised.value.message


def test_removals_malformed_identities_and_other_operations_pass_through(parameter):
    removal = {"op": "remove", "kind": "spec", "item_id": str(uuid4()), "base_version": 1,
               "content": {"parameter_id": str(uuid4()), "parameter_version": 1}}
    malformed = spec(parameter, parameter_id="not-a-uuid")
    arguments = {"ops": [removal, malformed]}
    assert fill("proposal.item.patch", arguments) == arguments
    assert fill("evidence.claim.record", {"content": {}}) == {"content": {}}


def skill_example(contract):
    content = SkillCatalog().load("proposal_drafting", None, lambda *_: True).content
    [raw] = re.findall(rf"```json {re.escape(contract)}\n(.*?)\n```", content, re.S)
    return raw


def test_the_skill_creates_only_a_skeleton_in_the_actual_dto():
    """D680: the documented create shape must be the DTO, with no spec or commercial item."""
    created = ProposalCreate.model_validate(json.loads(skill_example("proposal.create")))
    assert {item.kind for item in created.groups.items} <= {
        "section", "option", "assumption", "risk"
    }


def test_the_skill_patch_example_is_valid_after_the_server_fills_it(parameter):
    raw = skill_example("proposal.item.patch").replace(
        "<parameter_id>", str(parameter.parameter_id)
    )
    arguments = {"proposal_id": str(uuid4()), **json.loads(raw)}
    patch = ItemPatch.model_validate(fill("proposal.item.patch", arguments))
    assert [op.content["key"] for op in patch.ops] == ["endurance_tires", "standby_days"]


def test_a_boolean_written_as_json_true_is_kept_as_the_dto_string(monkeypatch):
    version = SimpleNamespace(parameter_id=uuid4(), version=1, key="auto_stop",
                              name="达压自动停机", value_type="boolean", unit=None)
    monkeypatch.setattr(spec_parameters, "_parameter", lambda *args: version)
    arguments = {"proposal_id": str(uuid4()), "ops": [{"op": "upsert", "kind": "spec", "content": {
        "parameter_id": str(version.parameter_id), "parameter_version": 1, "text_value": True,
        "availability": "known", "item_status": "ai_draft"}}]}
    filled = fill("proposal.item.patch", arguments)
    assert filled["ops"][0]["content"]["text_value"] == "true"
    ItemPatch.model_validate(filled)
