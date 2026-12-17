"""Immutable server bindings; model dictionaries never deserialize authority."""

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from pydantic import Field, TypeAdapter

from pdos_next.core.schema_base import StrictModel

# Selectors accepted by legacy tool schemas must match the bound scope by default.
BOUND_SCOPE_SELECTORS = frozenset({"category_id", "product_id", "proposal_id"})

Tier = Literal["READ", "T0", "T1", "T2-prepare-only"]


@dataclass(frozen=True)
class RunScope:
    tenant_id: UUID
    requester_id: UUID
    writer_id: UUID
    session_id: UUID
    run_id: UUID
    category_id: UUID | None
    product_id: UUID | None = None
    proposal_id: UUID | None = None
    cancel_epoch: int = 0
    private_context: bool = False
    data_categories: frozenset[str] = frozenset({"public"})
    customer_identities: tuple[str, ...] = field(default=(), repr=False)
    isolation: str = "main"
    artifact_ids: frozenset[UUID] = frozenset()
    citation_ids: frozenset[UUID] = field(default=frozenset(), kw_only=True)
    trigger: str = "conversation"
    project_id: UUID | None = field(default=None, kw_only=True)

    daily_reply: bool = field(default=False, kw_only=True)

    def child(self, isolation: str, *, artifact_ids=frozenset(), citation_ids=frozenset()):
        from dataclasses import replace

        return replace(
            self, isolation=isolation, artifact_ids=frozenset(artifact_ids),
            citation_ids=frozenset(citation_ids),
        )


class ToolCall(StrictModel):
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=160)
    arguments: dict


# D718: the only arguments of a business call whose JSON the provider wrote broken. The
# graph answers such a call with a validation error and runs nothing; no tool accepts it.
UNPARSED_ARGUMENTS = "__pdos_unparsed_arguments__"

# D983: where a native final report broke its parameter schema, kept next to the P122
# summary so the bounded format repair names the actual field. Field paths and rule
# names only, never the values the model wrote.
REPORT_ISSUES = "__pdos_report_issues__"


class ClarifyOption(StrictModel):
    value: str
    label: str


class ClarifyQuestion(StrictModel):
    id: str
    question: str
    why: str
    options: list[ClarifyOption] = Field(default_factory=list)
    recommended: dict | None = None
    allow_free_text: bool = True
    depends_on: list[str] = Field(default_factory=list)


class AgentOutput(StrictModel):
    status: Literal["completed", "partial", "needs_input"]
    summary: str
    result: dict = Field(default_factory=dict)
    questions: list[ClarifyQuestion] = Field(default_factory=list, max_length=3)
    unfinished: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class ModelTurn:
    text: str = ""
    calls: tuple[ToolCall, ...] = ()
    usage: object | None = None
    request_id: str | None = None
    structured: dict | None = None
    ledger_call_id: UUID | None = None  # Set only by the server gateway, never the provider.
    continuation: dict | None = field(default=None, repr=False)  # Private provider protocol only.
    # D578: the client's own clock around the provider call (milliseconds). Observation
    # only: it is not part of the reply, so two turns that differ only here are equal.
    timing: dict | None = field(default=None, repr=False, compare=False)


class WireRecommendation(StrictModel):
    value: str
    reason: str


class WireQuestion(StrictModel):
    id: str
    question: str
    why: str
    options: list[ClarifyOption]
    recommended: WireRecommendation | None
    allow_free_text: bool
    depends_on: list[str]


class WireAgentOutput(StrictModel):
    """Finite native grammar; business candidate JSON is checked by its domain schema."""

    status: Literal["completed", "partial", "needs_input"]
    summary: str
    result_json: str
    questions: list[WireQuestion] = Field(max_length=3)
    unfinished: list[str]


class NativeAnswer(StrictModel):
    status: Literal["completed", "partial"]
    summary: str
    result: dict = Field(default_factory=dict)
    unfinished: list[str] = Field(default_factory=list)


class NativeQuestion(ClarifyQuestion):
    recommended: WireRecommendation | None = None


class Clarification(StrictModel):
    summary: str = ""
    questions: list[NativeQuestion] = Field(min_length=1, max_length=3)


def reply_channels(answer_type, *, version=None):
    """One versioned schema for admission, dispatch and the request ledger."""
    from .prompts import capabilities

    caps = capabilities(version)
    if caps.text_first_reply:
        title = "PaiTextFirstReplyChannels"
    elif caps.grounded_reply:
        title = "PaiGroundedReplyChannels"
    else:
        title = "PaiReplyChannels"
    return {**TypeAdapter(answer_type | Clarification).json_schema(), "title": title}
