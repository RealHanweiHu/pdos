"""A named terminal disposition applies to one exact manufacturing or release record."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from pdos_next.domain.projects.work.schemas import DTO, Text

OPERATION = "release.lifecycle.record"


class DispositionPayload(DTO):
    project_id: UUID
    id: UUID
    revision: int = Field(ge=1, strict=True)
    kind: Literal[
        "release_package", "manufacturing_baseline", "manufacturing_publication", "release_decision"
    ]
    action: Literal["withdraw", "retire"]
    reason: Text = Field(min_length=1, pattern=r"\S")
    approval_token: str | None = Field(None, min_length=20, max_length=128)


PAYLOADS = {OPERATION: DispositionPayload}
