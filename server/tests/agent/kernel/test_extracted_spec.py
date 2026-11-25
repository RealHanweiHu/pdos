"""P190: a spec op that names a verified RFQ row is filled from the row, not by the model."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

import pdos_next.core.models  # noqa: F401  # Load ORM models in the app's import order.
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.subtasks import extracted_spec
from pdos_next.domain.categories.preproject.schemas import UNRESOLVED_ROW, ItemPatch
from pdos_next.errors import DomainError

ARTIFACT = str(uuid4())
QUOTE = "Noise level: ≤ 75 dB(A) at 1 m, except during the first 3 s after start-up."
SPEC = {
    "key": "Noise level", "parameter": "Noise level", "value_type": "number",
    "upper": "75", "unit": "dB(A)", "condition_note": "at 1 m", "modality": "unstated",
    "exceptions": [{"text": "except during the first 3 s after start-up",
                    "applies_to": "启动后前 3 s"}],
    "availability": "known",
}


def row(kind="spec", spec=SPEC, locator="line:12"):
    fields = {"kind": kind, "statement": "噪声不超过 75 dB(A)", "missing": ["判据未给出"]}
    if kind == "spec":
        fields["spec"] = dict(spec)
    return {"quote": QUOTE, "fields": fields, "locator": locator, "revision": 1,
            "artifact_id": ARTIFACT, "read_call_ids": [str(uuid4())]}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(row=row(), parameter=SimpleNamespace(
        parameter_id=uuid4(), version=1, key="noise-level", name="充气噪音",
        value_type="number", unit="dB(A)",
    ))
    call = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(extracted_spec, "settled_row", lambda s, r, c, i: (call, state.row))

    def parameter(s, r, identity, version):
        if identity != state.parameter.parameter_id or version != state.parameter.version:
            extracted_spec.fail("VALIDATION_FAILED", "parameter_unreadable",
                                extracted_spec.PARAMETER_UNREADABLE)
        return state.parameter

    monkeypatch.setattr(extracted_spec, "_parameter", parameter)
    state.call = call
    return state


def op(world, **content):
    return {"op": "upsert", "kind": "spec",
            "extraction_ref": {"call_id": str(world.call.id), "row_index": 3},
            "content": content}


def project(world, *ops):
    arguments = {"ops": list(ops), "proposal_id": str(uuid4())}
    return extracted_spec.project_spec_ops(None, None, arguments)


def test_a_mapped_row_takes_its_facts_from_the_row_and_its_identity_from_the_parameter(world):
    p = world.parameter
    filled = project(world, op(world, parameter_id=str(p.parameter_id), parameter_version=1,
                               reason="缺测点与判据"))
    [item] = filled["ops"]
    content = item["content"]
    assert (content["key"], content["parameter"], content["value_type"]) == (
        "noise-level", "充气噪音", "number"
    )
    assert content["parameter_id"] == str(p.parameter_id) and content["parameter_version"] == 1
    assert content["upper"] == "75" and content["unit"] == "dB(A)"
    assert content["condition_note"] == "at 1 m" and content["exceptions"] == SPEC["exceptions"]
    assert content["nature"] == "extracted" and content["item_status"] == "ai_draft"
    assert content["reason"] == "缺测点与判据" and content["availability"] == "known"
    assert item["source_refs"] == [
        {"type": "original", "id": ARTIFACT, "version": 1, "quote": QUOTE, "line": 12}
    ]
    assert "extraction_ref" not in item
    # The filled op is an ordinary patch op: it validates, and a second pass changes nothing.
    assert ItemPatch.model_validate(filled).ops[0].content["key"] == "noise-level"
    assert extracted_spec.project_spec_ops(None, None, filled) is filled


def test_an_unmapped_row_keeps_its_own_key_and_an_expert_can_be_asked(world):
    [item] = project(world, op(world, item_status="expert_pending"))["ops"]
    assert item["content"]["key"] == "Noise level" and item["content"]["parameter_id"] is None
    assert item["content"]["item_status"] == "expert_pending"


@pytest.mark.parametrize("change, reason", [
    ({"unit": "dB"}, "extraction_unit_mismatch"),
    ({"unit": None}, "extraction_unit_mismatch"),
    ({"value_type": "text"}, "extraction_value_shape_mismatch"),
])
def test_a_row_the_parameter_cannot_hold_is_refused_with_the_way_out(world, change, reason):
    for key, value in change.items():
        setattr(world.parameter, key, value)
    p = world.parameter
    with pytest.raises(DomainError) as raised:
        project(world, op(world, parameter_id=str(p.parameter_id), parameter_version=1))
    assert raised.value.code == "VALIDATION_FAILED"
    assert raised.value.detail["reason"] == reason
    assert "待映射" in raised.value.message


def test_the_version_row_id_is_refused_with_which_field_to_use(world):
    with pytest.raises(DomainError) as raised:
        project(world, op(world, parameter_id=str(uuid4()), parameter_version=1))
    assert raised.value.detail["reason"] == "parameter_unreadable"
    assert "不是该项的 id" in raised.value.message


def test_a_row_that_is_not_a_specification_is_refused(world):
    world.row = row(kind="compliance")
    with pytest.raises(DomainError) as raised:
        project(world, op(world))
    assert raised.value.detail["reason"] == "extraction_row_not_spec"


@pytest.mark.parametrize("raw, hint", [
    ({"content": {"upper": 75, "unit": "dB(A)"}}, "只写 parameter_id"),
    ({"kind": "section"}, "只用于 kind=spec"),
    ({"op": "remove"}, "只用于 kind=spec"),
    ({"content": {"parameter_id": str(uuid4())}}, "parameter_version 填它的 version"),
])
def test_a_reference_op_that_also_writes_facts_says_how_to_fix_it(world, raw, hint):
    with pytest.raises(DomainError) as raised:
        project(world, {**op(world), **raw})
    [field] = raised.value.detail["fields"]
    assert field["path"].startswith("ops.0") and hint in field["message"]


def test_other_ops_pass_through_and_the_reference_may_be_tagged_text(world):
    section = {"op": "upsert", "kind": "section",
               "content": {"key": "summary", "text": "要点"}}
    tagged = {**op(world),
              "extraction_ref": f"<call_id>{world.call.id}</call_id><row_index>3</row_index>"}
    filled = project(world, section, tagged)
    assert filled["ops"][0] is section and filled["ops"][1]["content"]["key"] == "Noise level"


def test_extra_sources_are_kept_after_the_row_source(world):
    extra = {"type": "original", "id": ARTIFACT, "version": 1, "line": 17,
             "quote": "说明：表中未写单位的，按行业惯例。"}
    [item] = project(world, {**op(world), "source_refs": [extra]})["ops"]
    assert [ref.get("line") for ref in item["source_refs"]] == [12, 17]


def test_a_person_cannot_submit_an_unresolved_row_reference():
    arguments = {"proposal_id": str(uuid4()), "ops": [
        {"op": "upsert", "kind": "spec", "content": {},
         "extraction_ref": {"call_id": str(uuid4()), "row_index": 0}},
    ]}
    with pytest.raises(DomainError) as raised:
        tool_arguments(ItemPatch, arguments)
    [field] = raised.value.detail["fields"]
    assert UNRESOLVED_ROW in field["message"]


def test_the_tool_definition_shows_the_row_reference():
    from pdos_next.agent.domain_bindings.tools import default_registry

    definition = default_registry().get("proposal.item.patch").input_schema
    defs = definition.get("$defs", {})
    reference = defs["PatchOp"]["properties"]["extraction_ref"]
    assert reference["anyOf"][0] == {"$ref": "#/$defs/ExtractionRowRef"}
    assert defs["ExtractionRowRef"]["required"] == ["call_id", "row_index"]


def test_stored_patch_commands_serialize_as_before():
    """Candidate and command digests made before P190 must still match after it."""
    patch = ItemPatch.model_validate({"proposal_id": str(uuid4()), "ops": [
        {"op": "upsert", "kind": "section", "content": {"key": "summary", "text": "要点"}},
    ]})
    assert "extraction_ref" not in patch.model_dump(mode="json")["ops"][0]


def test_a_refusal_names_the_op_so_the_others_can_be_resent(world):
    """Round 11: one unit mismatch refused the call and four good items with it."""
    world.parameter.unit = "dB"
    p = world.parameter
    good = op(world)
    bad = op(world, parameter_id=str(p.parameter_id), parameter_version=1)
    with pytest.raises(DomainError) as raised:
        project(world, good, bad)
    assert raised.value.message.startswith("ops[1]：")
    assert raised.value.detail["fields"] == [
        {"path": "ops.1", "type": "extraction_unit_mismatch"}
    ]
