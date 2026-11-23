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
