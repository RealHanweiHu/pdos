"""Native report parameters for the main graph. Domain services still verify every selector."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from pdos_next.agent.enterprise_search.assistant_schemas import TaskResultDraft
from pdos_next.agent.kernel.types import NativeAnswer
from pdos_next.core.schema_base import StrictModel


class UserQuote(StrictModel):
    run_id: UUID
    text: str


class ParaphrasedConstraint(StrictModel):
    basis_run_id: UUID
    trigger: str
    text: str


class MemoryProposal(StrictModel):
    origin: Literal["explicit", "proactive"]
    kind: Literal["convention", "background", "alias"]
    text: str = Field(max_length=200)
    scope: Literal["global", "run"]
    trigger: str | list[UserQuote]
    alias_term: str | None = None
    alias_canonical: str | None = None


class ContextProposals(StrictModel):
    constraints: list[UserQuote] = Field(default_factory=list, max_length=50)
    paraphrased_constraints: list[ParaphrasedConstraint] = Field(default_factory=list)
    memory_candidates: list[MemoryProposal] = Field(default_factory=list, max_length=3)


class AnswerSources(StrictModel):
    citation_ids: list[UUID] = Field(default_factory=list, max_length=20)
    unknowns: list[str] = Field(default_factory=list)
    task_result: TaskResultDraft | None = None


class BusinessResult(StrictModel):
    # Skills also report their own findings, groups and presentation fields.
    model_config = ConfigDict(extra="allow")
    assistant: AnswerSources | None = None
    context_proposals: ContextProposals | None = None


class BusinessAnswer(NativeAnswer):
    result: BusinessResult = Field(default_factory=BusinessResult)
