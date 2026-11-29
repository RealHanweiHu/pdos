"""D784 (P219): Reasoning tier mapping, same-tier failover at call boundaries, and policy guards."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pdos_agent_runtime.graph import registered_graph_context
from pydantic import SecretStr, ValidationError

from pdos_next.agent.governance import gateway as gateway_mod
from pdos_next.agent.governance.gateway import AgentGateway, FailoverCandidate
from pdos_next.agent.kernel.types import ModelTurn, RunScope
from pdos_next.agent.model_configuration.host import (
    FailoverRoute,
    HostConfiguration,
    KmsLocation,
    ModelHost,
    Pricing,
    SecretSlot,
)
from pdos_next.agent.session.model_binding import (
    TIER_POLICY_KEY,
    TierPolicy,
    capability_tier,
)
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderError, ProviderRoute, ProviderUsage


def _route(version="primary@1", model="primary-model"):
    return ProviderRoute(
        "openai-compatible",
        "https://synthetic-provider.test/v1",
        model,
        SecretStr("synthetic-not-a-real-secret"),
        version,
        context_window_tokens=128_000,
    )


class _FakeStore:
    def __init__(self, scope, *, versions=None, data_categories=("internal",)):
        self.scope = scope
        self.run = SimpleNamespace(
            id=scope.run_id,
            tenant_id=scope.tenant_id,
            versions=dict(versions or {}),
            data_categories=tuple(data_categories),
            proposal_id=None,
            cancel_epoch=0,
            goal="test failover",
            reverted_at=None,
        )
        self.events = []
        self.calls = {}

    def current(self, scope):
        return None

    @contextmanager
    def transaction(self, scope, *, lock=False):
        yield SimpleNamespace(), self.run

    def emit(self, scope, event):
        self.events.append(event)
        return uuid4()

    def claim(self, scope, call_key, tool, request, **kwargs):
        for cid, row in self.calls.items():
            if row["call_key"] == call_key and row["state"] == "completed":
                return cid, row["result"]
        cid = uuid4()
        self.calls[cid] = {
            "call_key": call_key,
            "tool": tool,
            "request": request,
            "state": "started",
            "result": None,
            "error": None,
        }
        return cid, None

    def release_call(self, scope, call_id, *, error=None, unknown=False, **kwargs):
        self.calls[call_id]["state"] = "unknown" if unknown else "failed"
        self.calls[call_id]["error"] = error

    def settle(self, scope, call_id, *, result, **kwargs):
        self.calls[call_id]["state"] = "completed"
        self.calls[call_id]["result"] = result


@dataclass(frozen=True)
class _FakeDecision:
    provider: str
    data_categories: tuple[str, ...]
    prompt_cache_allowed: bool = False


def _patch_gateway_guards(monkeypatch, *, allowed_providers=("provider-a", "provider-b")):
    from pdos_next.agent.domain_bindings import proposal_context
    from pdos_next.domain.automations import runtime as auto_runtime

    monkeypatch.setattr(auto_runtime, "guard_tool", lambda *a, **kw: None)
    monkeypatch.setattr(proposal_context, "check", lambda *a, **kw: None)

    def fake_egress(session, scope, provider_key, *, data_categories=None):
        if provider_key not in allowed_providers:
            raise DomainError("FORBIDDEN_SCOPE", f"{provider_key} blocked by egress policy")
        return _FakeDecision(
            provider=provider_key,
            data_categories=tuple(sorted(data_categories or ("internal",))),
            prompt_cache_allowed=False,
        )

    monkeypatch.setattr(gateway_mod, "egress", fake_egress)


def test_reasoning_tier_mapping_and_host_configuration_validation():
    policy = TierPolicy(tiers={"extract": "fast", "assistant_compare": "reasoning"})
    versions = {"subtask_routing": 1, TIER_POLICY_KEY: policy.snapshot()}
    assert capability_tier(versions, "main") == "standard"
    assert capability_tier(versions, "extract") == "fast"
    assert capability_tier(versions, "assistant_compare") == "reasoning"

    tenant = uuid4()
    pricing = Pricing(
        source="synthetic",
        verified_at=datetime(2026, 1, 1, tzinfo=UTC),
        valid_until=datetime(2027, 1, 1, tzinfo=UTC),
        input_per_million=Decimal("1"),
        output_per_million=Decimal("2"),
        cache_read_per_million=Decimal("0.5"),
        cache_creation_per_million=Decimal("1.2"),
        currency="USD",
        text_tokens_per_utf8_byte=Decimal("1"),
        text_framing_tokens=0,
        text_billing_source="synthetic",
        output_cap_covers_all_billing=True,
        covers_all_fees=True,
    )
    cfg = HostConfiguration(
        format_version=1,
        kms=KmsLocation(region="local", endpoint="local-keychain"),
        secrets=[
            SecretSlot(
                tenant_id=tenant,
                protocol="openai-compatible",
                reference=uuid4(),
                secret_arn="acs:kms:local:0:secret/test-key",
            )
        ],
        models=[
            ModelHost(
                tenant_id=tenant,
                protocol="openai-compatible",
                base_url="https://api.example.com/v1",
                model="m-reason",
                model_version="m-reason@1",
                provider="prov-a",
                pricing=pricing,
                tier="reasoning",
            )
        ],
        failover_routes=[
            FailoverRoute(
                tenant_id=tenant,
                tier="reasoning",
                primary_digest="a" * 64,
                fallback_configuration_id=uuid4(),
                fallback_digest="b" * 64,
                allowed_data_categories=("internal",),
            )
        ],
        tier_policy={"assistant_compare": "reasoning", "extract": "fast"},
    )
    assert cfg.models[0].tier == "reasoning"
    assert cfg.failover_routes[0].tier == "reasoning"

    with pytest.raises(ValidationError):
        HostConfiguration(
            format_version=1,
            kms=KmsLocation(region="local", endpoint="local-keychain"),
            secrets=[],
            models=[],
            tier_policy={"main": "reasoning"},
        )


def test_rate_limit_triggers_same_tier_whitelisted_failover_and_records_receipt(monkeypatch):
    _patch_gateway_guards(monkeypatch, allowed_providers=("provider-a", "provider-b"))
    scope = RunScope(
        tenant_id=uuid4(), requester_id=uuid4(), writer_id=uuid4(),
        run_id=uuid4(), session_id=uuid4(), category_id=None, trigger="conversation",
    )
    primary = _route("primary@1", "model-a")
    fallback = _route("fallback@1", "model-b")
    store = _FakeStore(scope)
    dispatched = []

    class RateLimitedClient:
        def turn(self, route, **kwargs):
            dispatched.append(route.version)
            if route.version == "primary@1":
                raise ProviderError("PROVIDER_RATE_LIMITED", unknown=False)
            return ModelTurn("recovered", usage=ProviderUsage(50, 10), structured={"ok": True})

        def close(self):
            pass

    gateway = AgentGateway(
        store,
        cost_required=False,
        route_for=lambda _s: primary,
        provider_for=lambda _s, r: "provider-a" if r.version == "primary@1" else "provider-b",
        client=RateLimitedClient(),
        failover_for=lambda _s, _r, *, tier, data_categories: (
            FailoverCandidate(
                route=fallback,
                provider_key="provider-b",
                tier=tier,
                whitelisted=True,
                allowed_data_categories=("internal", "customer"),
            ),
        ),
    )

    with registered_graph_context("xiaopai"):
        result = gateway.turn(
            scope,
            system="frozen",
            messages=[{"role": "user", "content": "check"}],
            tools=[],
            output_schema={"type": "object"},
        )

    assert dispatched == ["primary@1", "fallback@1"]
    assert result.structured == {"ok": True}
    failover_events = [e for e in store.events if e.get("type") == "model_failover"]
    assert len(failover_events) == 1
    assert failover_events[0]["from_provider"] == "provider-a"
    assert failover_events[0]["to_provider"] == "provider-b"
    assert failover_events[0]["tier"] == "standard"
    assert failover_events[0]["reason"] == "PROVIDER_RATE_LIMITED"
    settled = store.calls[result.ledger_call_id]["result"]
    assert settled["failover"]["to_model_version"] == "fallback@1"
    assert len(store.run.versions["failover_history"]) == 1


@pytest.mark.parametrize(
    "bad_candidate",
    [
        # Wrong tier (fast instead of standard)
        FailoverCandidate(_route("fb@1", "m-fb"), "provider-b", tier="fast", whitelisted=True),
        # Not whitelisted
        FailoverCandidate(
            _route("fb@1", "m-fb"), "provider-b", tier="standard", whitelisted=False
        ),
        # Data-category policy mismatch (customer missing)
        FailoverCandidate(
            _route("fb@1", "m-fb"), "provider-b", tier="standard", whitelisted=True,
            allowed_data_categories=("internal",),
        ),
        # Blocked by P26 egress policy
        FailoverCandidate(
            _route("fb@1", "m-fb"), "provider-blocked", tier="standard", whitelisted=True,
            allowed_data_categories=("internal", "customer"),
        ),
    ],
)
def test_failover_refuses_cross_tier_unwhitelisted_or_policy_mismatched_candidates(
    monkeypatch, bad_candidate
):
    _patch_gateway_guards(monkeypatch, allowed_providers=("provider-a", "provider-b"))
    scope = RunScope(
        tenant_id=uuid4(), requester_id=uuid4(), writer_id=uuid4(),
        run_id=uuid4(), session_id=uuid4(), category_id=None, trigger="conversation",
    )
    primary = _route("primary@1", "model-a")
    store = _FakeStore(scope, data_categories=("customer",))

    class AlwaysLimited:
        def turn(self, route, **kwargs):
            raise ProviderError("PROVIDER_RATE_LIMITED", unknown=False)

        def close(self):
            pass

    gateway = AgentGateway(
        store,
        cost_required=False,
        route_for=lambda _s: primary,
        provider_for=lambda _s, _r: "provider-a",
        client=AlwaysLimited(),
        failover_for=lambda _s, _r, *, tier, data_categories: (
            replace(bad_candidate, route=_route("fb@1", "m-fb")),
        ),
    )

    with registered_graph_context("xiaopai"), pytest.raises(DomainError) as exc:
        gateway.turn(
            scope,
            system="frozen",
            messages=[{"role": "user", "content": "check"}],
            tools=[],
            output_schema={"type": "object"},
        )
    assert exc.value.code == "RATE_LIMITED"
    assert not [e for e in store.events if e.get("type") == "model_failover"]
