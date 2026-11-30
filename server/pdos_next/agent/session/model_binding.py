"""Immutable model ledger facts for the registered main and isolated execution profiles.

P206 stores the isolation policy. P235 also freezes the chosen main tier and
the registrations of independently evaluated children. An inheriting child uses
the actual root model and its ledger. Older runs retain their previous mapping.
"""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, ValidationError, model_validator

from pdos_next.agent.kernel.bindings import SkillBinding
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

Isolation = Literal["main", "research", "extract", "mcp", "assistant_extract", "assistant_compare"]
CapabilityTier = Literal["fast", "standard", "reasoning"]

SMALL_MODEL_PROFILES = frozenset({"extract", "assistant_extract", "assistant_compare"})
# The fixed mapping of subtask_routing 1, before tenants could choose tiers.
LEGACY_TIERS: dict[str, CapabilityTier] = dict.fromkeys(SMALL_MODEL_PROFILES, "fast")
# Where a run keeps its frozen tenant tier policy.
TIER_POLICY_KEY = "capability_tiers"
TASK_ROUTING_KEY = "task_routing"
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class FrozenTaskRouting(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    format_version: Literal[1] = 1
    requested: CapabilityTier
    tier: CapabilityTier
    reason: str = Field(min_length=1)
    baseline_digest: Digest | None
    registrations: dict[Isolation, Digest]

    @model_validator(mode="after")
    def bound_tier(self):
        if (("main" in self.registrations) != (self.tier != "standard")
                or self.tier != "standard" and self.tier != self.requested
                or self.registrations and self.baseline_digest is None):
            raise ValueError("Invalid frozen model registration")
        return self


def task_routing(versions):
    if TASK_ROUTING_KEY not in versions:
        return None
    try:
        return FrozenTaskRouting.model_validate(versions[TASK_ROUTING_KEY])
    except ValidationError:
        raise DomainError("VERSION_CONFLICT", "运行登记的自动模型路由无法核对。") from None


class TierPolicy(StrictModel):
    """A tenant's capability tier per execution profile, frozen into each new run."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    format_version: Literal[1] = 1
    tiers: dict[Isolation, CapabilityTier] = Field(default_factory=dict)

    @model_validator(mode="after")
    def main_is_standard(self):
        # This map controls child overrides. The task decision selects the root.
        if self.tiers.get("main", "standard") != "standard":
            raise ValueError("A static profile policy cannot override the task-selected main tier")
        return self

    def tier(self, isolation) -> CapabilityTier:
        return self.tiers.get(isolation, "standard")

    def snapshot(self):
        """What run creation stores under versions[TIER_POLICY_KEY]."""
        return self.model_dump(mode="json")


# The policy a tenant has unless it chose otherwise: the subtask_routing 1 mapping.
DEFAULT_TIER_POLICY = TierPolicy(tiers=LEGACY_TIERS)


def tier_policy(versions) -> TierPolicy | None:
    """The run's frozen policy, None for runs created before tiers existed."""
    raw = versions.get(TIER_POLICY_KEY)
    if raw is None:
        return None
    try:
        return TierPolicy.model_validate(raw)
    except ValidationError:
        raise DomainError("VERSION_CONFLICT", "运行登记的模型能力档位无法核对。") from None


def capability_tier(versions, isolation) -> CapabilityTier:
    if versions.get("subtask_routing") != 1:
        return "standard"
    decision = task_routing(versions)
    if decision and (isolation == "main" or isolation not in decision.registrations):
        return decision.tier
    policy = tier_policy(versions)
    if policy is None:
        return LEGACY_TIERS.get(isolation, "standard")
    return policy.tier(isolation)


def separate_model(versions, isolation):
    decision = task_routing(versions)
    if decision:
        return isolation != "main" and isolation in decision.registrations
    return capability_tier(versions, isolation) != "standard"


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
