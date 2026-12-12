from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from pdos_next.domain.projects.work.schemas import DTO, SourceRef, Text, VersionRef

OPEN = "project.sustaining.open"
TRANSFER = "project.owner.transfer"
CLOSE = "project.close"
COMPLAINT = "quality.issue.from_feedback"


class OpenHome(DTO):
    reason: Text
    confirmation_token: str | None = None


class ProjectAction(DTO):
    project_id: UUID
    expected_project_revision: int = Field(ge=1)
    reason: Text
    approval_token: str | None = None


class Transfer(ProjectAction):
    new_owner_id: UUID


class Disposition(VersionRef):
    kind: Literal["task", "issue", "quality_issue", "capa", "ecn", "wait"]
    action: Literal["sustaining", "cancel", "follow_up"]
    reason: Text | None = None
    follow_up_owner_id: UUID | None = None

    @model_validator(mode="after")
    def valid_disposition(self):
        if self.action == "cancel" and not (self.reason or "").strip():
            raise ValueError("取消须填写理由")
        if (self.action == "follow_up") != (self.follow_up_owner_id is not None):
            raise ValueError("具名跟进须指定接手人")
        return self


class Close(ProjectAction):
    dispositions: tuple[Disposition, ...]
    lessons: tuple[Text, ...] = ()
    lesson_sources: tuple[SourceRef, ...] = ()


class Complaint(DTO):
    feedback: VersionRef
    reason: Text
    confirmation_token: str | None = None


PAYLOADS = {OPEN: OpenHome, CLOSE: Close, TRANSFER: Transfer, COMPLAINT: Complaint}
