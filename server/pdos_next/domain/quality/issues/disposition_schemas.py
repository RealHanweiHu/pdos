"""Named maintenance of an issue and its pending CAPA actions."""

from uuid import UUID

from pydantic import Field

from pdos_next.domain.projects.work.schemas import DTO
from pdos_next.schemas.verification.contracts import Text

REASSIGN = "quality.capa.action.reassign"
CLOSE = "quality.issue.close_no_action"


class IssueDisposition(DTO):
    issue_id: UUID
    expected_issue_revision: int = Field(ge=1, strict=True)
    reason: Text = Field(min_length=1, pattern=r"\S")


class CloseNoAction(IssueDisposition):
    approval_token: str | None = Field(None, min_length=20, max_length=128)


class Reassign(IssueDisposition):
    confirmation_token: str | None = Field(None, min_length=20, max_length=128)
    action_id: UUID
    executor_id: UUID


PAYLOADS = {REASSIGN: Reassign, CLOSE: CloseNoAction}
