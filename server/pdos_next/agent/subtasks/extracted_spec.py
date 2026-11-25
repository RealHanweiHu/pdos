"""P190: fill a reference-only RFQ spec item from its settled, host-verified extraction row.

The model names the row and makes only its own decisions (which parameter version the
row maps to, whether an expert must look, a short reason). Values, unit, condition,
modality, exceptions, method, criterion, availability and the source quote come from
the row, the way P175 fills a reference-only Claim. The filled op is an ordinary
``proposal.item.patch`` op, so every existing domain check still applies, and it no
longer carries the reference, so passing through a second entry point changes nothing.
"""

from typing import Literal
from uuid import UUID

from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy import select

from pdos_next.core.schema_base import StrictModel
from pdos_next.domain.categories.preproject.access import fail
from pdos_next.domain.categories.preproject.schemas import ExtractionRowRef, Reference, SpecItem

from .extracted_claim import _deny, settled_row

DECISIONS = ("parameter_id", "parameter_version", "item_status", "reason")
# Model-facing corrections. They name fields only, so the D245 echo filter keeps them.
DECISIONS_ONLY = (
    "只传 extraction_ref 时，content 里只写 parameter_id 与 parameter_version"
    "（成对，不写即待映射）、item_status（ai_draft 或 expert_pending）和 reason；"
    "值、单位、工况、措辞、例外、方法、判据和来源由服务器从已核对的行补全，不要再写。"
)
SPEC_ONLY = (
    "extraction_ref 只用于 kind=spec 的 upsert：功能、合规、包装和商务类的行"
    "用 evidence.link.create 关联到对应段落。"
)
NOT_SPEC_ROW = (
    "这一行不是规格行，不能写成 spec 条目：用 evidence.link.create 把它的 Claim 关联到对应段落。"
)
PARAMETER_UNREADABLE = (
    "parameter_id 填 category.parameters.list 每项的 parameter_id（不是该项的 id），"
    "parameter_version 填它的 version；字典里没有对应参数就不写这两项，写成待映射条目。"
)
UNIT_MISMATCH = (
    "原文单位与字典参数的单位不同（原文没写单位也算）：不写成这个参数的规格条目。"
    "可以不带 parameter_id 写成待映射条目，或只登记 Claim 并在客户问题里问清单位。"
)
SHAPE_MISMATCH = (
    "原文数值的形状与字典参数的值类型不合（例如原文是单值、字典是范围，或原文是文字、字典是数值）："
    "不带 parameter_id 写成待映射条目，或只登记 Claim。"
)


class SpecDecisions(StrictModel):
    parameter_id: UUID | None = None
    parameter_version: int | None = Field(default=None, gt=0)
    item_status: Literal["ai_draft", "expert_pending"] = "ai_draft"
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def decisions_only(cls, data):
        if isinstance(data, dict) and set(data) - set(DECISIONS):
            raise ValueError(DECISIONS_ONLY)
        return data

    @model_validator(mode="after")
    def paired(self):
        if (self.parameter_id is None) != (self.parameter_version is None):
            raise ValueError(PARAMETER_UNREADABLE)
        return self


class ReferenceSpecOp(StrictModel):
    op: Literal["upsert"] = "upsert"
    kind: Literal["spec"]
    item_id: UUID | None = None
    base_version: int | None = Field(default=None, gt=0)
    extraction_ref: ExtractionRowRef
    content: SpecDecisions = Field(default_factory=SpecDecisions)
    source_refs: list[Reference] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def spec_upsert(cls, data):
        if isinstance(data, dict) and (
            data.get("kind") != "spec" or data.get("op", "upsert") != "upsert"
        ):
            raise ValueError(SPEC_ONLY)
        return data

    @field_validator("extraction_ref", mode="before")
    @classmethod
    def reference_object(cls, value):
        # The same text forms P189 turns into an object for evidence.claim.record.
        if isinstance(value, str):
            from pdos_next.domain.categories.preproject.evidence_schemas import _object_text

            parsed = _object_text(value)
            if parsed is None:
                raise ValueError("extraction_ref 要写成对象 {call_id, row_index}，不要写成文本。")
            return parsed
        return value


def referenced(arguments):
    ops = arguments.get("ops") if isinstance(arguments, dict) else None
    return isinstance(ops, list) and any(
        isinstance(op, dict) and op.get("extraction_ref") is not None for op in ops
    )


def project_spec_ops(session, run, arguments):
    """Arguments with each reference-only spec op filled from its row; others unchanged."""
    if not referenced(arguments):
        return arguments
    from pdos_next.errors import DomainError

    ops = []
    for index, op in enumerate(arguments["ops"]):
        if isinstance(op, dict) and op.get("extraction_ref") is not None:
            validated = _validated(op, index)
            try:
                op = _project(session, run, validated)
            except DomainError as error:
                # The whole call is refused; say which op, so only that one is rewritten
                # (round 11: one unit mismatch took four good spec items down with it).
                if error.code == "VALIDATION_FAILED" and "fields" not in error.detail:
                    error.message = f"ops[{index}]：{error.message}"
                    error.detail["fields"] = [
                        {"path": f"ops.{index}", "type": error.detail["reason"]}
                    ]
                raise
        ops.append(op)
    return {**arguments, "ops": ops}


def _validated(raw, index):
    from pdos_next.agent.kernel.tool_arguments import tool_arguments
    from pdos_next.errors import DomainError

    try:
        return tool_arguments(ReferenceSpecOp, raw)
    except DomainError as error:
        for field in error.detail.get("fields", []):
            field["path"] = ".".join(part for part in ("ops", str(index), field["path"]) if part)
        raise


def _project(session, run, op):
    _call, row = settled_row(
        session, run, op.extraction_ref.call_id, op.extraction_ref.row_index
    )
    fields = row.get("fields")
    if not isinstance(fields, dict) or fields.get("kind") != "spec":
        fail("VALIDATION_FAILED", "extraction_row_not_spec", NOT_SPEC_ROW)
    spec = fields.get("spec")
    if not isinstance(spec, dict):
        _deny("extraction_row_invalid")
    decided = op.content
    content = {
        **spec,
        "parameter_id": None,
        "parameter_version": None,
        "nature": "extracted",
        "item_status": decided.item_status,
        "owner_id": None,
    }
    if decided.reason is not None:
        content["reason"] = decided.reason
    if decided.parameter_id is not None:
        parameter = _parameter(session, run, decided.parameter_id, decided.parameter_version)
        if (spec.get("unit") or None) != (parameter.unit or None):
            fail("VALIDATION_FAILED", "extraction_unit_mismatch", UNIT_MISMATCH)
        content.update(
            parameter_id=str(parameter.parameter_id),
            parameter_version=parameter.version,
            key=parameter.key,
            parameter=parameter.name,
            value_type=parameter.value_type,
        )
    try:
        content = SpecItem.model_validate(content).model_dump(mode="json")
    except ValidationError:
        if decided.parameter_id is None:
            _deny("extraction_row_invalid")
        fail("VALIDATION_FAILED", "extraction_value_shape_mismatch", SHAPE_MISMATCH)
    filled = {"op": "upsert", "kind": "spec", "content": content}
    if op.item_id is not None:
        filled["item_id"] = str(op.item_id)
    if op.base_version is not None:
        filled["base_version"] = op.base_version
    source = _source(row)
    extra = [ref.model_dump(mode="json", exclude_none=True) for ref in op.source_refs]
    filled["source_refs"] = [source, *(ref for ref in extra if ref != source)]
    return filled


def _parameter(session, run, identity, version):
    from pdos_next.domain.categories.preproject.category_models import ParameterVersion

    row = session.scalar(
        select(ParameterVersion).where(
            ParameterVersion.tenant_id == run.tenant_id,
            ParameterVersion.category_id == run.category_id,
            ParameterVersion.parameter_id == identity,
            ParameterVersion.version == version,
        )
    )
    if row is None:
        fail("VALIDATION_FAILED", "parameter_unreadable", PARAMETER_UNREADABLE)
    return row


def _source(row):
    """The row's own original, revision, line and literal quote."""
    locator = row.get("locator")
    source = {
        "type": "original",
        "id": row.get("artifact_id"),
        "version": row.get("revision"),
        "quote": row.get("quote"),
    }
    if isinstance(locator, str) and locator.startswith("line:"):
        number = locator.removeprefix("line:")
        if number.isascii() and number.isdecimal() and int(number) > 0:
            source["line"] = int(number)
    return source
