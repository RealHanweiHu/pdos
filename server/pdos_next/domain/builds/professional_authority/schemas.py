from datetime import UTC, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from pdos_next.core.clock import now as server_now
from pdos_next.domain.builds.configurations.schemas import (
    DefinitionReference as _DefinitionReference,
)

# D988: "no expiry" for a category grant. The column is NOT NULL, so open-ended grants
# store this fixed instant; pages show it as 长期有效.
OPEN_ENDED_UNTIL = datetime(9999, 12, 31, tzinfo=UTC)


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class DefinitionReference(_DefinitionReference):
    expected_revision: int = Field(ge=1, strict=True)
    line: int = Field(ge=1, strict=True)


class ApprovalBasis(DTO):
    system: str = Field(min_length=1, max_length=100)
    external_id: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=100)
    approved_by: str = Field(min_length=1, max_length=200)
    issued_at: AwareDatetime

    @field_validator("issued_at")
    @classmethod
    def utc(cls, value):
        return value.astimezone(UTC)


class FactInput(DTO):
    """Data only. Scope and nature come from the trusted issuer, not this DTO."""

    product_id: UUID
    project_id: UUID
    subject_id: UUID
    external_id: str = Field(min_length=1, max_length=200)
    kind: Literal["duty", "qualification"]
    role: Literal["engineering", "quality", "manufacturing", "knowledge", "regulatory", "customer"]
    operations: list[str] = Field(min_length=1)
    purposes: list[str] = Field(min_length=1)
    state: Literal["active", "withdrawn", "revoked"] = "active"
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    previous_id: UUID | None = None
    expected_previous_revision: int = Field(default=0, ge=0, strict=True)
    approval: ApprovalBasis
    sources: list[DefinitionReference] = Field(min_length=1)
    reason: str = Field(min_length=3, max_length=2000)

    @field_validator("valid_from", "valid_until")
    @classmethod
    def utc(cls, value):
        return value.astimezone(UTC)

    @field_validator("operations", "purposes")
    @classmethod
    def precise_list(cls, value):
        normalized = [item.strip() for item in value]
        if any(not item or len(item) > 2000 for item in normalized):
            raise ValueError("用途和操作须为明确的非空值")
        if len(set(normalized)) != len(normalized):
            raise ValueError("用途和操作不能重复")
        return sorted(normalized)

    @field_validator("purposes")
    @classmethod
    def explicit_purposes(cls, value):
        if "*" in value:
            raise ValueError("外部专业事实须逐项列明用途")
        return value

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.valid_until <= self.valid_from:
            raise ValueError("专业事实有效期须严格递增")
        if (self.previous_id is None) != (self.expected_previous_revision == 0):
            raise ValueError("初版前版为空且版本为0；续版须固定ID和版本")
        if (self.kind == "duty" and self.state == "revoked") or (
            self.kind == "qualification" and self.state == "withdrawn"
        ):
            raise ValueError("职责撤回与人员资格撤销须分别记录")
        if len(
            {(ref.artifact_id, ref.expected_revision, ref.line, ref.quote) for ref in self.sources}
        ) != len(self.sources):
            raise ValueError("精确来源不能重复")
        return self


class GrantCommand(DTO):
    reason: str = Field(min_length=3, max_length=2000)
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)


class RecordGrant(GrantCommand):
    """A category grant. Blank dates are resolved once, at preview (D988).

    A blank start means "from now": the preview fixes the instant and echoes it in the
    prepared command, so the named decision and the stored row carry the same time.
    A blank end means "no expiry" and is stored as ``OPEN_ENDED_UNTIL`` because the
    stored column is NOT NULL.
    """

    subject_id: UUID
    kind: Literal["duty", "qualification"]
    role: Literal["engineering", "quality", "manufacturing", "knowledge", "regulatory", "customer"]
    operations: list[str] = Field(min_length=1)
    purposes: list[str] = Field(min_length=1)
    # Never None after validation: resolve_blank_window fills both.
    valid_from: AwareDatetime | None = Field(
        default=None, description="Blank: the preview fixes the current time."
    )
    valid_until: AwareDatetime | None = Field(
        default=None, description="Blank: no expiry, stored as 9999-12-31T00:00:00Z."
    )
    evidence_ref: UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def resolve_blank_window(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if data.get("valid_from") is None:
            data["valid_from"] = server_now().replace(microsecond=0)
        if data.get("valid_until") is None:
            data["valid_until"] = OPEN_ENDED_UNTIL
        return data

    @field_validator("operations", "purposes")
    @classmethod
    def precise_list(cls, value):
        return FactInput.precise_list(value)

    @field_validator("purposes")
    @classmethod
    def wildcard_is_exclusive(cls, value):
        if "*" in value and value != ["*"]:
            raise ValueError("全部用途须单独填写 *")
        return value

    @field_validator("valid_until")
    @classmethod
    def valid_window(cls, value, info):
        # A field validator, so a 422 names valid_until instead of the whole payload.
        start = info.data.get("valid_from")
        if start is not None and value <= start:
            raise ValueError("授权截止时间须晚于生效时间")
        return value


class RevokeGrant(GrantCommand):
    grant_id: UUID
    expected_revision: int = Field(ge=1, strict=True)


class GrantView(DTO):
    id: UUID
    revision: int
    subject_id: UUID
    subject_name: str
    role: str
    kind: Literal["duty", "qualification"]
    operations: list[str]
    purposes: list[str]
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    state: Literal["active", "revoked"]
    granted_by: UUID
    self_granted: bool
    granted_by_name: str
    granted_at: AwareDatetime
    reason: str
    evidence_ref: UUID | None
    receipt_id: UUID
    revoked_by_name: str | None
    revoked_at: AwareDatetime | None
    revoked_reason: str | None


class GrantListing(DTO):
    category_revision: int
    can_manage: bool
    grants: list[GrantView]
