"""Category-level development process policy configuration and its named command."""

from typing import Literal

from pydantic import Field, field_validator

from pdos_next.core.schema_base import StrictModel

Template = Literal[
    "portable_inflator",
    "regulated_safety",
    "iot_connected",
    "structural_accessory",
    "smart_appliance",
]


class Settings(StrictModel):
    risk: Literal["low", "medium", "high", "critical"]
    independent_verification: bool = Field(strict=True)
    change_quality_signature: bool = Field(strict=True)
    release_publication_required: bool = Field(strict=True)
    capa_minimum_records: int = Field(strict=True, ge=1, le=1000)


class PolicyChange(StrictModel):
    settings: Settings
    expected_revision: int = Field(strict=True, ge=0)
    reason: str = Field(min_length=1, max_length=2000)
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)

    @field_validator("reason")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请填写修改原因")
        return value.strip()


class Edit(PolicyChange):
    idempotency_key: str = Field(min_length=8, max_length=160)
