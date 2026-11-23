"""Owner proposals and each affected assignee's independent, versioned decision."""

from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from .schemas import PAYLOADS, ConfirmedPayload, VersionRef

PROPOSE = "work.task.change.propose"
DECIDE = "work.task.change.decide"


class ProposePayload(ConfirmedPayload):
    request_key: UUID
    operation: Literal["work.task.assign", "work.task.revise"]
    change: dict

    @field_validator("change")
    @classmethod
    def fixed_change(cls, value, info):
        operation = info.data.get("operation")
        if not operation:
            return value
        parsed = PAYLOADS[operation].model_validate(value)
        if parsed.confirmation_token is not None:
            raise ValueError("提议中请使用原始变更内容")
        return parsed.model_dump(mode="json", exclude={"confirmation_token"})


class DecidePayload(ConfirmedPayload):
    request: VersionRef
    expected_change_revision: int = Field(ge=1)
    decision: Literal["accepted", "returned", "withdrawn"]
