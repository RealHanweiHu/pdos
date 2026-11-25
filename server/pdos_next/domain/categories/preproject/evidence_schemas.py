"""Evidence command inputs; identity, provenance and privacy stay server-bound."""

import json
import re
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pdos_next.core.schema_base import StrictModel
from pydantic import (
    ConfigDict,
    Field,
    StrictBool,
    WithJsonSchema,
    field_validator,
    model_serializer,
    model_validator,
)

ClaimNature = Literal["observed", "extracted", "computed", "inferred", "decided"]
Availability = Literal["known", "unknown", "conflicted", "not_applicable"]

# Model-facing corrections (P175). They name fields only, so the D245 echo filter keeps them.
REFERENCE_SHAPE = (
    "extraction_ref 写成 {call_id, row_index}：call_id 是 evidence.extract 返回的 "
    "execution_ref.call_id，row_index 是整数，即该行在 rows 里的位置，从 0 开始。"
)
REFERENCE_ONLY = (
    "只传 extraction_ref 时，不要再写 content、availability 或 visibility，nature 只能是 "
    "extracted：来源、引文和内容由服务器从已核对的行补全。"
)
REFERENCE_OR_SOURCE = (
    "登记 evidence.extract 交回的行：只传 extraction_ref={call_id, row_index}（可另传 "
    "proposal_id），不要再写 artifact_id、line、quote、statement。其他来源写 source 和 content，"
    "或者把 artifact_id、line、quote、statement 四项写全。"
)
REFERENCE_OBJECT = (
    "extraction_ref 要写成对象 {call_id, row_index}，不要写成文本：call_id 是 evidence.extract "
    "返回的 execution_ref.call_id，row_index 是整数，即该行在 rows 里的位置，从 0 开始。"
)
# One <key>value</key> pair; MiniMax-M3 wrote the whole reference this way (D745).
TAGGED_PAIR = re.compile(r"\s*<([a-z_]+)>([^<>]*)</\1>\s*")
REFERENCE_SCHEMA = {
    "type": "object",
    "properties": {
        "call_id": {
            "type": "string", "description": "evidence.extract 返回的 execution_ref.call_id",
        },
        "row_index": {
            "type": "integer", "minimum": 0, "description": "该行在 rows 里的位置，从 0 开始",
        },
    },
    "required": ["call_id"],
}


class ClaimSource(StrictModel):
    # Quotes are literal source substrings: preserve spaces and line endings.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    kind: Literal["artifact", "snapshot"]
    id: UUID
    version: int = Field(gt=0)
    locator: str | None = Field(default=None, min_length=1)
    line: int | None = Field(default=None, gt=0)
    quote: str = Field(min_length=1)

    @model_validator(mode="after")
    def located_source(self):
        if self.locator is None:
            if self.line is None:
                raise ValueError("A source locator or line is required")
            self.locator = f"line:{self.line}"
        if not self.locator.strip() or not self.quote.strip():
            raise ValueError("Source locator and quote must not be blank")
        if self.locator.startswith("line:"):
            try:
                located_line = int(self.locator.removeprefix("line:"))
            except ValueError as exc:
                raise ValueError("Invalid line locator") from exc
            if located_line < 1 or (self.line is not None and self.line != located_line):
                raise ValueError("Source line and locator disagree")
            self.line = located_line
        return self


class ClaimContent(StrictModel):
    parameter_id: UUID | None = None
    parameter_version: int | None = Field(default=None, gt=0)
    value: Decimal | str | bool | None = None
    lower: Decimal | None = None
    upper: Decimal | None = None
    unit: str | None = None
    condition_note: str | None = None
    modality: Literal["must", "should", "may", "prohibited", "unstated"] | None = None
    exceptions: list[dict] = Field(default_factory=list)
    verification_method: str | None = None
    acceptance_criterion: str | None = None
    text: str | None = None

    @model_validator(mode="after")
    def coherent_values(self):
        if (self.parameter_id is None) != (self.parameter_version is None):
            raise ValueError("Parameter identity and version must be supplied together")
        if self.lower is not None or self.upper is not None:
            if self.lower is not None and self.upper is not None and self.lower > self.upper:
                raise ValueError("Lower bound exceeds upper bound")
            if self.value is not None:
                raise ValueError("Choose a scalar value or a range")
        for value in (self.value, self.lower, self.upper):
            if isinstance(value, Decimal) and not value.is_finite():
                raise ValueError("Numeric evidence must be finite")
        return self


class ClaimRecord(StrictModel):
    """One record, accepting either canonical source or the existing S0 input.

    Legacy source revision is deliberately not inferred here: the command's
    authoritative read set supplies it. Legacy visibility is only a requested
    restriction; the handler must reject enlargement of source/Run privacy.
    """

    source: ClaimSource | None = None
    artifact_id: UUID | None = None
    line: int | None = Field(default=None, gt=0)
    quote: str | None = Field(default=None, min_length=1)
    statement: str | None = Field(default=None, min_length=1)
    visibility: Literal["private", "category", "audience"] | None = None
    nature: ClaimNature = "extracted"
    availability: Availability = "known"
    vendor_claimed: StrictBool = False
    content: dict = Field(default_factory=dict)
    extraction_ref: Annotated[dict, WithJsonSchema(REFERENCE_SCHEMA)] | None = Field(
        default=None,
        description=(
            "登记 evidence.extract 已核对的行时只传这一项（可另传 proposal_id）："
            "{call_id: execution_ref.call_id, row_index: 整数，该行在 rows 里的位置，从 0 开始}。"
        ),
    )
    proposal_id: UUID | None = None
    prepared_event_id: UUID | None = None
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)

    @field_validator("extraction_ref", mode="before")
    @classmethod
    def reference_object(cls, value):
        """Accept only an object; turn an object the model wrote out as text into one.

        No consumer reads a text reference: extracted rows use {call_id, row_index} and
        computed claims {call_id, result_path}. With text allowed by the tool definition,
        MiniMax-M3 wrote "<call_id>…</call_id><row_index>2</row_index>" and all 14
        registrations of round 10 A1 were refused (D745).
        """
        if not isinstance(value, str):
            return value
        parsed = _object_text(value)
        if parsed is None:
            raise ValueError(REFERENCE_OBJECT)
        return parsed

    @property
    def extraction_row(self):
        """(call_id, row_index) of a P175 reference-only claim, else None.

        Such a claim names one host-verified evidence.extract row and nothing else;
        the agent command adapter fills source, content and availability from it.
        """
        legacy = (self.artifact_id, self.line, self.quote, self.statement)
        if self.source is not None or any(value is not None for value in legacy):
            return None
        reference = self.extraction_ref
        if not isinstance(reference, dict) or set(reference) != {"call_id", "row_index"}:
            return None
        return UUID(str(reference["call_id"])), reference["row_index"]

    @model_validator(mode="after")
    def source_and_content(self):
        legacy = (self.artifact_id, self.line, self.quote, self.statement)
        if self.source is None and all(value is None for value in legacy) and (
            self.extraction_ref is not None
        ):
            return self._reference_only()
        if self.source is None:
            if any(value is None for value in legacy):
                raise ValueError(REFERENCE_OR_SOURCE)
            if self.visibility is None:
                self.visibility = "private"
        elif any(value is not None for value in legacy) or "visibility" in self.model_fields_set:
            # D718: the model mixed both shapes 20 times in a row on 2026-11-23; say how to fix it.
            raise ValueError(
                "写了 source 就不要再写 artifact_id、line、quote、statement 或 visibility："
                "原件、定位和引文都放在 source 里（kind、id、version、line 或 locator、quote），"
                "需求内容放在 content 里；不写 source 时才用 artifact_id、line、quote、statement。"
                "登记 evidence.extract 交回的行时更简单：只传 extraction_ref={call_id, row_index}。"
            )
        if self.vendor_claimed and self.nature != "extracted":
            raise ValueError("Only extracted claims can be vendor-claimed")
        if self.content:
            typed = ClaimContent.model_validate(self.content)
            self.content = typed.model_dump(mode="json", exclude_unset=True)
            if self.availability in {"unknown", "not_applicable"} and any(
                value is not None for value in (typed.value, typed.lower, typed.upper)
            ):
                raise ValueError("Unavailable evidence must not assert a numeric or scalar value")
        if self.source is not None and self.availability == "known" and not self.content:
            raise ValueError("Known canonical claims require content")
        return self

    def _reference_only(self):
        # P175 (D732): the model copied extraction rows into this command field by field
        # and was refused up to 57 times a case; it now names the row instead.
        reference = self.extraction_ref
        if not isinstance(reference, dict) or set(reference) != {"call_id", "row_index"}:
            raise ValueError(REFERENCE_SHAPE)
        try:
            UUID(str(reference["call_id"]))
        except ValueError:
            raise ValueError(REFERENCE_SHAPE) from None
        index = reference["row_index"]
        if isinstance(index, str) and index.isascii() and index.isdecimal():
            # MiniMax-M3 wrote "0" for 0 in the first P175 run; keep the stored form an int.
            index = int(index)
        if type(index) is not int or index < 0:
            raise ValueError(REFERENCE_SHAPE)
        self.extraction_ref = {"call_id": str(UUID(str(reference["call_id"]))), "row_index": index}
        if (
            self.content
            or {"availability", "visibility"} & self.model_fields_set
            or self.nature != "extracted"
        ):
            raise ValueError(REFERENCE_ONLY)
        return self

    @model_serializer(mode="wrap")
    def preserve_legacy_semantics(self, handler):
        values = handler(self)
        if self.source is None:
            defaults = {
                "source": None,
                "vendor_claimed": False,
                "content": {},
                "extraction_ref": None,
                "proposal_id": None,
            }
            for field, default in defaults.items():
                if values.get(field) == default:
                    values.pop(field, None)
        else:
            for field in ("artifact_id", "line", "quote", "statement", "visibility"):
                values.pop(field, None)
        return values


def _object_text(text):
    """The object a model wrote as JSON text or as <key>value</key> pairs, else None.

    Pair values stay text; the reference checks normalise a decimal row_index (P175).
    """
    text = text.strip()
    if text.startswith("{"):
        try:
            value = json.loads(text)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    pairs, end = {}, 0
    while end < len(text):
        match = TAGGED_PAIR.match(text, end)
        if match is None or match.group(1) in pairs:
            return None
        pairs[match.group(1)] = match.group(2).strip()
        end = match.end()
    return pairs or None


class ClaimRecordBatch(StrictModel):
    claims: list[ClaimRecord] = Field(min_length=1)


class EvidenceReference(StrictModel):
    type: Literal["claim", "snapshot", "artifact"]
    id: UUID
    version: int = Field(gt=0)
    locator: str | None = Field(default=None, min_length=1)


class EvidenceTarget(StrictModel):
    type: Literal["proposal_item", "knowledge_entry", "definition_spec"]
    id: UUID
    version: int = Field(gt=0)


class EvidenceLinkCreate(StrictModel):
    evidence: EvidenceReference
    target: EvidenceTarget
    relation: str = Field(min_length=1)


class ClaimWithdraw(StrictModel):
    claim_id: UUID
    expected_version: int = Field(gt=0)
    reason: str = Field(min_length=1)
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)


class ProposalShare(StrictModel):
    proposal_id: UUID
    expected_revision: int = Field(gt=0)
    visibility: Literal["category", "audience"]
    audience_ids: list[UUID]
    deidentified_confirmed: StrictBool
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)

    @model_validator(mode="after")
    def explicit_audience(self):
        if len(self.audience_ids) != len(set(self.audience_ids)):
            raise ValueError("Audience identities must be distinct")
        if self.visibility == "category" and self.audience_ids:
            raise ValueError("Category sharing must not also specify a named audience")
        if self.visibility == "audience" and not self.audience_ids:
            raise ValueError("Named audience sharing requires audience identities")
        return self


PAYLOADS = {
    "evidence.claim.record": ClaimRecord,
    "evidence.link.create": EvidenceLinkCreate,
    "evidence.claim.withdraw": ClaimWithdraw,
    "proposal.share": ProposalShare,
}
