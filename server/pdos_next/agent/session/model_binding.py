"""Immutable model ledger facts for the registered main and isolated execution profiles."""

from typing import Literal

from pydantic import ConfigDict, Field

from pdos_next.agent.kernel.bindings import SkillBinding
from pdos_next.core.schema_base import StrictModel

Isolation = Literal["main", "research", "extract", "mcp", "assistant_extract", "assistant_compare"]


SMALL_MODEL_PROFILES = frozenset({"extract", "assistant_extract", "assistant_compare"})


def separate_model(versions, isolation):
    return versions.get("subtask_routing") == 1 and isolation in SMALL_MODEL_PROFILES


def model_facts(versions, isolation):
    if separate_model(versions, isolation):
        return versions.get("subtask_models", {}).get(isolation, {})
    return versions


class ModelBinding(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["model"] = "model"
    model_version: str = Field(min_length=1, max_length=160)
    model_route_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    tool_definitions_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    prompt_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    isolation: Isolation
    cancel_epoch: int = Field(ge=0)
    loaded_skills: tuple[SkillBinding, ...] = ()
