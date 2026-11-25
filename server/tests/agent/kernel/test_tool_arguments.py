"""Model tool arguments that pass the tool definition but fail stricter validators (D245).

In W1 these raised a bare pydantic ValidationError that ended the whole run as
INTERNAL_ERROR. They must come back to the model as VALIDATION_FAILED instead.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator
from pydantic import field_validator

import pdos_next.core.models  # noqa: F401  # Load ORM models in the app's import order.
from pdos_next.agent.domain_bindings.platform_reads import PlatformReads
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.enterprise_search.assistant_adapter import AssistantReadAdapter
from pdos_next.agent.enterprise_search.assistant_schemas import PassageInput
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.subtasks.extract_service import ExtractionService
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

SCOPE = SimpleNamespace()  # Validation runs before any scope, store or database use.
DUPLICATE = str(uuid4())


def passes_definition(tool, arguments):
    schema = default_registry().get(tool).input_schema
    assert not list(Draft202012Validator(schema).iter_errors(arguments))


@pytest.mark.parametrize(
    "tool,call,arguments,expected",
    [
        (
            "evidence.extract",
            lambda args: ExtractionService(None, None, None).extract(SCOPE, args, graph=None),
            {"row_schema": {"kind": "spec_row", "version": "1"},
             "artifact_version_ids": [DUPLICATE, DUPLICATE]},
            "must be unique",
        ),
        (
            "platform.read",
            lambda args: PlatformReads(None, None).call(SCOPE, args),
            {"variant_id": str(uuid4())},
            "Select a product for the variant",
        ),
        (
            "assistant.passage.read",
            lambda args: AssistantReadAdapter(None, None).passage(SCOPE, args),
            {"citation_id": "citation-7"},
            None,
        ),
    ],
)
def test_w1_crash_sites_return_a_tool_error(tool, call, arguments, expected):
    passes_definition(tool, arguments)
    with pytest.raises(DomainError) as caught:
        call(arguments)
    error = caught.value
    assert error.code == "VALIDATION_FAILED" and error.status == 422
    assert error.detail["fields"]
    if expected is not None:
        assert any(expected in field.get("message", "") for field in error.detail["fields"])


class Echoing(StrictModel):
    name: str
    size: int

    @field_validator("name")
    @classmethod
    def plain(cls, value):
        raise ValueError(f"name {value} is not allowed")


def test_fields_list_path_and_type_without_echoing_submitted_text():
    with pytest.raises(DomainError) as caught:
        tool_arguments(Echoing, {"name": "PRIVATE_SECRET", "size": "PRIVATE_SIZE"})
    fields = {field["path"]: field for field in caught.value.detail["fields"]}
    assert fields["name"]["type"] == "value_error" and "message" not in fields["name"]
    assert fields["size"]["type"] == "int_parsing" and "message" in fields["size"]
    assert "PRIVATE_" not in str(caught.value.payload())


def test_valid_arguments_return_the_model():
    value = tool_arguments(PassageInput, {"citation_id": str(uuid4()), "cursor": 3})
    assert value.cursor == 3 and value.page_chars == 1600


def test_a_mixed_claim_shape_says_how_to_fix_it():
    """D718: kind="artifact" hid this message, and MiniMax repeated the mistake 20 times."""
    from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord

    arguments = {
        "source": {"kind": "artifact", "id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957",
                   "version": 1, "line": 2, "quote": "Customer quote kept private"},
        "line": 2, "quote": "Customer quote kept private", "statement": "最大压力至少 120 psi",
        "nature": "extracted",
    }
    with pytest.raises(DomainError) as raised:
        tool_arguments(ClaimRecord, arguments)
    [field] = raised.value.detail["fields"]
    assert "写了 source 就不要再写" in field["message"]
    assert "Customer quote kept private" not in str(raised.value.detail)


def test_a_claim_may_name_only_its_extraction_row():
    """P175 (D732): the row reference alone validates; the server fills the rest."""
    from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord

    call_id = uuid4()
    claim = tool_arguments(
        ClaimRecord, {"extraction_ref": {"call_id": str(call_id), "row_index": 3}},
    )
    assert claim.extraction_row == (call_id, 3)
    assert claim.source is None and claim.content == {} and claim.visibility is None
    # MiniMax-M3 wrote the index as a string in the first P175 run; it is stored as an int.
    written = tool_arguments(
        ClaimRecord,
        {"extraction_ref": {"call_id": str(call_id).upper(), "row_index": "3"},
         "nature": "extracted"},
    )
    assert written.extraction_ref == {"call_id": str(call_id), "row_index": 3}
    full = {
        "source": {"kind": "artifact", "id": str(uuid4()), "version": 1, "line": 2,
                   "quote": "Customer quote kept private"},
        "content": {"text": "最大压力至少 120 psi"},
        "extraction_ref": {"call_id": str(call_id), "row_index": 3},
    }
    assert tool_arguments(ClaimRecord, full).extraction_row is None


@pytest.mark.parametrize(
    "arguments, hint",
    [
        ({"extraction_ref": "9e4b362b-c03f-42e6-89f8-9020f7ae4957"}, "row_index"),
        ({"extraction_ref": {"call_id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957"}}, "row_index"),
        ({"extraction_ref": {"call_id": "not-a-call", "row_index": 0}}, "execution_ref.call_id"),
        ({"extraction_ref": {"call_id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957",
                             "row_index": -1}}, "从 0 开始"),
        ({"extraction_ref": {"call_id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957",
                             "row_index": "１"}}, "row_index 是整数"),
        ({"extraction_ref": {"call_id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957", "row_index": 0},
          "content": {"text": "Customer quote kept private"}}, "服务器从已核对的行补全"),
        ({"extraction_ref": {"call_id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957", "row_index": 0},
          "availability": "known", "visibility": "private"}, "不要再写 content"),
        ({"extraction_ref": {"call_id": "9e4b362b-c03f-42e6-89f8-9020f7ae4957", "row_index": 0},
          "quote": "Customer quote kept private", "line": 6}, "只传 extraction_ref"),
    ],
)
def test_a_mixed_reference_claim_says_how_to_fix_it(arguments, hint):
    from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord

    with pytest.raises(DomainError) as raised:
        tool_arguments(ClaimRecord, arguments)
    [field] = raised.value.detail["fields"]
    assert hint in field["message"]
    assert "Customer quote kept private" not in str(raised.value.detail)


def test_a_reference_written_as_text_becomes_the_object():
    """D745: with text allowed, MiniMax-M3 wrote the reference as tagged text 14 times in a row."""
    from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord

    call_id = uuid4()
    for text in (
        f"<call_id>{call_id}</call_id><row_index>2</row_index>",
        f" <call_id>{call_id}</call_id>\n<row_index> 2 </row_index> ",
        f'{{"call_id": "{call_id}", "row_index": 2}}',
    ):
        claim = tool_arguments(ClaimRecord, {"extraction_ref": text})
        assert claim.extraction_ref == {"call_id": str(call_id), "row_index": 2}
        assert claim.extraction_row == (call_id, 2)


@pytest.mark.parametrize(
    "text",
    [
        "9e4b362b-c03f-42e6-89f8-9020f7ae4957",
        "<call_id>9e4b362b-c03f-42e6-89f8-9020f7ae4957</call_id>row 2",
        "<call_id>9e4b362b-c03f-42e6-89f8-9020f7ae4957</call_id>"
        "<call_id>9e4b362b-c03f-42e6-89f8-9020f7ae4957</call_id>",
        "<ref><call_id>9e4b362b-c03f-42e6-89f8-9020f7ae4957</call_id></ref>",
        "[0]",
        "",
    ],
)
def test_other_reference_text_is_refused_with_the_object_shape(text):
    from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord

    with pytest.raises(DomainError) as raised:
        tool_arguments(ClaimRecord, {"extraction_ref": text})
    [field] = raised.value.detail["fields"]
    assert field["path"] == "extraction_ref" and "要写成对象" in field["message"]


def test_the_tool_definition_offers_the_reference_only_as_an_object():
    from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord

    schema = ClaimRecord.model_json_schema()["properties"]["extraction_ref"]
    shapes = schema["anyOf"]
    assert [shape["type"] for shape in shapes] == ["object", "null"]
    assert shapes[0]["properties"]["row_index"]["type"] == "integer"


def test_the_model_is_shown_a_short_view_of_a_claim_candidate():
    """D745: a filled candidate echoed about 1.1k characters a row into the main loop."""
    from pdos_next.agent.domain_bindings.host import BoundHost

    reference = {"call_id": str(uuid4()), "row_index": 4}
    command = {"operation": "evidence.claim.record", "payload": {
        "source": {"kind": "artifact", "quote": "Customer quote kept private"},
        "content": {"text": "Customer quote kept private"}, "extraction_ref": reference,
    }}
    candidate = {"command": command, "requires_human": True, "write_tier": "T1",
                 "state": "candidate", "event_id": str(uuid4())}
    spec = SimpleNamespace(name="evidence.claim.record", max_result_tokens=4_000, tier="T0")
    shown = BoundHost.tool_message(object(), None, spec, candidate)
    assert shown == {"state": "candidate", "requires_human": True, "write_tier": "T1",
                     "event_id": candidate["event_id"], "operation": "evidence.claim.record",
                     "extraction_ref": reference}
    assert "command" in candidate  # The run keeps the full value; only the message is short.
    failure = {"error": {"code": "VALIDATION_FAILED"}}
    assert BoundHost.tool_message(object(), None, spec, failure) == failure
