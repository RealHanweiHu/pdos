"""P206: tenant capability tiers on the model binding, backward compatible. No database."""

import pytest
from pydantic import ValidationError

from pdos_next.agent.session.model_binding import (
    DEFAULT_TIER_POLICY,
    SMALL_MODEL_PROFILES,
    TIER_POLICY_KEY,
    TierPolicy,
    capability_tier,
    model_facts,
    separate_model,
)
from pdos_next.errors import DomainError

PROFILES = ("main", "research", "extract", "mcp", "assistant_extract", "assistant_compare")


def test_runs_without_a_frozen_policy_resolve_exactly_as_before():
    for versions in ({}, {"subtask_routing": 1}):
        for isolation in PROFILES:
            legacy = versions.get("subtask_routing") == 1 and isolation in SMALL_MODEL_PROFILES
            assert separate_model(versions, isolation) is legacy
            assert capability_tier(versions, isolation) == ("fast" if legacy else "standard")
    facts = {"subtask_routing": 1, "model_version": "main",
             "subtask_models": {"extract": {"model_version": "small"}}}
    assert model_facts(facts, "extract") == {"model_version": "small"}
    assert model_facts(facts, "main") is facts


def test_the_default_policy_is_the_earlier_mapping():
    versions = {"subtask_routing": 1, TIER_POLICY_KEY: DEFAULT_TIER_POLICY.snapshot()}
    assert [separate_model(versions, isolation) for isolation in PROFILES] == [
        separate_model({"subtask_routing": 1}, isolation) for isolation in PROFILES]


def test_a_frozen_tenant_policy_routes_profiles_by_tier():
    policy = TierPolicy(tiers={"research": "reasoning", "extract": "standard",
                               "assistant_compare": "fast"})
    versions = {"subtask_routing": 1, TIER_POLICY_KEY: policy.snapshot(),
                "subtask_models": {"research": {"model_version": "deep"}}}
    assert capability_tier(versions, "research") == "reasoning"
    assert separate_model(versions, "research") and not separate_model(versions, "extract")
    assert capability_tier(versions, "mcp") == "standard"
    assert model_facts(versions, "research") == {"model_version": "deep"}
    assert model_facts(versions, "extract") is versions
    # Without subtask routing nothing is separate, whatever the snapshot says.
    assert not separate_model({TIER_POLICY_KEY: policy.snapshot()}, "research")


def test_main_stays_standard_and_a_malformed_snapshot_is_a_version_conflict():
    with pytest.raises(ValidationError):
        TierPolicy(tiers={"main": "reasoning"})
    with pytest.raises(ValidationError):
        TierPolicy(tiers={"extract": "turbo"})
    with pytest.raises(DomainError) as error:
        capability_tier({"subtask_routing": 1, TIER_POLICY_KEY: {"tiers": {"x": "fast"}}},
                        "extract")
    assert error.value.code == "VERSION_CONFLICT"
