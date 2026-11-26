"""Immutable model ledger facts for the registered main and isolated execution profiles.

P206: each execution profile runs on a capability tier. ``standard`` is the
tenant's configured main model; ``fast`` and ``reasoning`` are routed to a model of
their own, recorded under ``subtask_models[isolation]`` exactly like the small-model
profiles before. A run freezes its tenant's tier policy into ``versions`` when it is
created, so a later change of policy never reroutes a run already under way. A run
without a frozen policy keeps the earlier fixed mapping: under ``subtask_routing`` 1
the three small profiles are ``fast`` and everything else ``standard``; without it,
every profile is ``standard``.
"""

from typing import Literal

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


class TierPolicy(StrictModel):
    """A tenant's capability tier per execution profile, frozen into each new run."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    format_version: Literal[1] = 1
    tiers: dict[Isolation, CapabilityTier] = Field(default_factory=dict)

    @model_validator(mode="after")
    def main_is_standard(self):
        # The run's root binding is the tenant's configured main model: it is the
        # standard tier by definition. A tenant chooses its main model, not a tier for it.
        if self.tiers.get("main", "standard") != "standard":
            raise ValueError("The main profile always runs on the standard tier")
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
    policy = tier_policy(versions)
    if policy is None:
        return LEGACY_TIERS.get(isolation, "standard")
    return policy.tier(isolation)


def separate_model(versions, isolation):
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
