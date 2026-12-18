"""P292: payloads of ``work.issue.record`` / ``work.issue.withdraw`` (no domain imports).

Kept apart from ``issue_commands`` so the command registry (``core.contracts``) can import
them without importing the command transaction.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from pdos_next.core.schema_base import StrictModel

RECORD = "work.issue.record"
WITHDRAW = "work.issue.withdraw"

Severity = Literal["high", "medium", "low"]
DueDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]

# Must contain something other than whitespace (the database checks the trimmed reason too).
Text = Annotated[str, Field(min_length=1, max_length=2000, pattern=r"\S")]
Token = Annotated[str, Field(min_length=20, max_length=128)]
Source = Literal["review", "tool_trial", "test", "customer", "supplier", "incoming", "other"]


class IssueRecordPayload(StrictModel):
    project_id: UUID
    type: Literal["issue", "risk"] = "issue"
    source: Source
    description: Text
    severity: Severity | None = None
    assignee_id: UUID | None = None
    due_date: DueDate | None = None
    related_object: str | None = Field(default=None, max_length=200)
    confirmation_token: Token | None = None


class IssueRef(StrictModel):
    id: UUID
    revision: int = Field(ge=1)


class IssueWithdrawPayload(StrictModel):
    project_id: UUID
    issue: IssueRef
    reason: Text
    confirmation_token: Token | None = None


PAYLOADS = {RECORD: IssueRecordPayload, WITHDRAW: IssueWithdrawPayload}
