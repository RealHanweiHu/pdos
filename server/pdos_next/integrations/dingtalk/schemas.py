"""Finite P31 channel input; identity, source permissions and delivery taint are server facts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr, model_validator

from pdos_next.core.schema_base import StrictModel


class AppSave(StrictModel):
    expected_revision: int = Field(ge=0, strict=True)
    corp_id: str = Field(min_length=1, max_length=160)
    client_id: str = Field(min_length=1, max_length=160)
    robot_code: str = Field(min_length=1, max_length=160)
    secret_arn: str = Field(pattern=r"^acs:kms:[a-z0-9-]+:[0-9]+:secret/[^\s]+$")
    secret_version: str = Field(min_length=1, max_length=160)
    active: bool = Field(strict=True)


class BindingBegin(StrictModel):
    application_id: UUID


class BindingFinish(StrictModel):
    application_id: UUID
    state: SecretStr
    auth_code: SecretStr


class BindingRevoke(StrictModel):
    binding_id: UUID
    expected_epoch: int = Field(ge=1, strict=True)
    reason: str = Field(min_length=1, max_length=500)
    request_key: UUID


class SharePrepare(StrictModel):
    run_id: UUID
    include_citations: bool = Field(default=False, strict=True)


class ShareConfirm(SharePrepare):
    preview_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_key: UUID


class ChannelReference(StrictModel):
    tenant_id: UUID
    message_id: UUID


class DeliveryReference(ChannelReference):
    phase: Literal["received", "answer", "group_notice", "share"]
    consent_id: UUID | None = None


class TodoQueryInput(StrictModel):
    is_done: bool | None = Field(default=None, strict=True)
    role_types: list[Literal["creator", "executor", "participant"]] | None = Field(
        default=None, max_length=3
    )
    next_token: str | None = Field(default=None, min_length=1, max_length=500)


class CalendarQueryInput(StrictModel):
    time_min: datetime | None = None
    time_max: datetime | None = None
    max_results: int = Field(default=30, ge=1, le=100, strict=True)
    next_token: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def ordered_range(self):
        if self.time_min is not None and self.time_min.tzinfo is None:
            raise ValueError("time_min must include an explicit timezone")
        if self.time_max is not None and self.time_max.tzinfo is None:
            raise ValueError("time_max must include an explicit timezone")
        if (
            self.time_min is not None
            and self.time_max is not None
            and self.time_max <= self.time_min
        ):
            raise ValueError("time_max must be after time_min")
        return self


class DirectoryQueryInput(StrictModel):
    dept_id: int = Field(default=1, ge=1, strict=True)
    cursor: int = Field(default=0, ge=0, strict=True)
    size: int = Field(default=50, ge=1, le=100, strict=True)


class TodoPreviewInput(StrictModel):
    action: Literal["create", "update"]
    task_id: str | None = Field(default=None, min_length=1, max_length=200)
    subject: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=2000)
    due_time: datetime | None = None
    priority: Literal[10, 20, 30, 40] = 20
    done: bool | None = Field(default=None, strict=True)
    detail_path: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_action(self):
        if self.due_time is not None and self.due_time.tzinfo is None:
            raise ValueError("due_time must include an explicit timezone")
        if self.detail_path is not None and (
            not self.detail_path.startswith("/")
            or self.detail_path.startswith("//")
            or any(ord(ch) <= 32 for ch in self.detail_path)
        ):
            raise ValueError("detail_path must be a relative PDOS path starting with /")
        if self.action == "create":
            if not self.subject or not self.subject.strip():
                raise ValueError("创建钉钉待办必须填写待办标题。")
            if self.task_id is not None:
                raise ValueError("创建钉钉待办不应指定已有 task_id。")
        else:
            if not self.task_id or not self.task_id.strip():
                raise ValueError("更新钉钉待办必须指定 task_id。")
            if (
                self.subject is None
                and self.description is None
                and self.due_time is None
                and self.done is None
            ):
                raise ValueError("更新钉钉待办至少需要一项变更内容。")
        return self


class TodoConfirmInput(TodoPreviewInput):
    preview_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_key: UUID
