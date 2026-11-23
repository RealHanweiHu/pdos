"""Server-created execution facts. These objects never enter provider tool payloads."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict
from uuid import UUID

from pydantic import ConfigDict, Field

from pdos_next.core.schema_base import StrictModel

from .types import ClarifyQuestion, RunScope, ToolCall

Hash = str


class SkillBinding(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str = Field(min_length=1, max_length=160)
    version: str = Field(min_length=1, max_length=160)
    digest: Hash = Field(pattern=r"^[a-f0-9]{64}$")
    load_event_id: UUID
    # Empty groups keep the original serialized shape for ledgers and replay.
    tool_groups: tuple[str, ...] = Field(default=(), exclude_if=lambda groups: not groups)


class ReadSource(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    model_call_id: UUID
    response_index: int = Field(strict=True, ge=0)


class WriteSource(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    skill: SkillBinding
    model_call_id: UUID
    response_index: int = Field(ge=0)


class DomainBinding(WriteSource):
    kind: Literal["domain_t0"] = "domain_t0"
    operation: str = Field(min_length=1, max_length=160)
    model_version: str = Field(min_length=1, max_length=160)
    model_route_digest: Hash = Field(pattern=r"^[a-f0-9]{64}$")
    tool_definitions_digest: Hash = Field(pattern=r"^[a-f0-9]{64}$")
    cancel_epoch: int = Field(ge=0)
    command_digest: Hash = Field(pattern=r"^[a-f0-9]{64}$")


def execution_key(run_id, model_call_id, response_index):
    """Native model call IDs are protocol labels, never authority or idempotency keys."""
    return f"agent:{run_id}:model:{model_call_id}:{response_index}"


class SkillRuntimeHook(Protocol):
    def on_prepare_messages(self, scope: RunScope, goal: str) -> Sequence[str]: ...
    def intercept_tool_calls(
        self,
        scope: RunScope,
        goal: str,
        calls: Sequence[ToolCall],
        state: Mapping,
    ) -> ClarifyQuestion | None: ...


class PendingResolution(TypedDict):
    kind: str
    tool: str
    reference: dict


@dataclass(frozen=True)
class VerifiedResolution:
    """An Activity-local witness issued after verifying the committed receipt."""

    kind: str
    input_ref: str
    receipt_envelope: dict

    def envelope(self):
        return {"input_ref": self.input_ref, self.kind: self.receipt_envelope}


class ResolutionVerifier(Protocol):
    result_state: str

    def pending(self, scope: RunScope, value: dict) -> dict: ...
    def key(self, reference: dict) -> str: ...
    def matches(self, scope: RunScope, pending: dict, witness: VerifiedResolution) -> bool: ...
    def verify(
        self, session, ctx, scope: RunScope, run, entry, *, lock_scope: bool
    ) -> VerifiedResolution: ...


@dataclass(frozen=True)
class DeferredRead:
    descriptor: dict
