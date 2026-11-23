"""Closed declarations for independent review and owner-signed specification freeze."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from pdos_next.core.schema_base import StrictModel
from pdos_next.domain.projects.npi.rules import Key


class ReviewPayload(StrictModel):
    project_id: UUID
    definition_id: UUID
    expected_definition_revision: int = Field(ge=1, strict=True)
    expected_review_revision: int = Field(ge=0, strict=True)
    role_key: Key
    decision: Literal["accepted", "returned", "not_applicable"]
    reason: str = Field(min_length=3, max_length=2000)
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)


class PublishPayload(StrictModel):
    project_id: UUID
    definition_id: UUID
    expected_definition_revision: int = Field(ge=1, strict=True)
    expected_review_revision: int = Field(ge=0, strict=True)
    reason: str = Field(min_length=3, max_length=2000)
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)
