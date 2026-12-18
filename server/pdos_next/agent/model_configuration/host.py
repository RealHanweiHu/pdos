"""Server-owned tenant routing metadata; credential material lives only in KMS."""

import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from pdos_next.agent.enterprise_search.embedding_rerank import RerankConfiguration
from pdos_next.agent.governance.pricing import RateCard
from pdos_next.agent.model_configuration.host_vault import (
    HOST_VAULT_ENDPOINT,
    HOST_VAULT_REGION,
)
from pdos_next.agent.model_configuration.kms import AliyunKms
from pdos_next.agent.model_configuration.local_kms import LOCAL_ENDPOINT, LOCAL_REGION
from pdos_next.agent.model_configuration.ports import SecretBinding, SecretMaterial
from pdos_next.agent.research.runtime import ResearchConfiguration
from pdos_next.agent.session.model_binding import (
    DEFAULT_TIER_POLICY,
    CapabilityTier,
    Isolation,
    TierPolicy,
)
from pdos_next.agent.subtasks.mcp_runtime import McpConfiguration
from pdos_next.errors import DomainError
from pdos_next.integrations.dingtalk.host import DingTalkConfiguration
from pdos_next.providers.types import ProtocolKind
from pdos_next.schemas.model_configuration import ModelMetadata
from pdos_next.schemas.model_configuration.dto import ClosedDTO


class KmsLocation(ClosedDTO):
    region: str = Field(pattern=r"^[a-z0-9-]{1,80}$")
    endpoint: str

    @model_validator(mode="after")
    def shared_gateway(self):
        # ("local", "local-keychain") selects macOS Keychain for local development;
        # ("host-vault", "host-vault") selects the P221 Linux single-host encrypted vault.
        # All other configs require an exact Aliyun KMS gateway endpoint.
        if (self.region, self.endpoint) not in {
            (LOCAL_REGION, LOCAL_ENDPOINT),
            (HOST_VAULT_REGION, HOST_VAULT_ENDPOINT),
        } and (
            self.endpoint
            not in {
                f"kms.{self.region}.aliyuncs.com",
                f"kms-vpc.{self.region}.aliyuncs.com",
            }
        ):
            raise ValueError("An exact KMS shared gateway endpoint is required")
        return self


class SecretSlot(ClosedDTO):
    tenant_id: UUID
    protocol: ProtocolKind
    reference: UUID
    secret_arn: str = Field(pattern=r"^acs:kms:[a-z0-9-]+:[0-9]+:secret/[^\s]+$")


class Pricing(ClosedDTO):
    source: str = Field(min_length=1, max_length=2000)
    verified_at: datetime
    valid_until: datetime
    input_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    output_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    cache_read_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    cache_creation_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    request_fee: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    currency: Literal["USD"]
    text_tokens_per_utf8_byte: Decimal = Field(ge=1, allow_inf_nan=False)
    text_framing_tokens: int = Field(ge=0)
    text_billing_source: str = Field(min_length=1, max_length=2000)
    output_cap_covers_all_billing: bool
    covers_all_fees: bool


class ModelHost(ClosedDTO):
    tenant_id: UUID
    protocol: ProtocolKind
    base_url: str
    model: str
    model_version: str
    provider: str = Field(min_length=1, max_length=160)
    pricing: Pricing
    max_output_tokens: int = Field(default=2048, strict=True, ge=1, le=524288)
    context_window_tokens: int | None = Field(default=None, strict=True, ge=1024, le=10_000_000)
    development_unlimited_budget: bool = Field(default=False, strict=True)
    tier: Literal["fast", "standard", "reasoning"] = "standard"

    @model_validator(mode="after")
    def valid_route(self):
        from urllib.parse import urlsplit

        from pdos_next.providers.types import output_limit_upper_bound

        ModelMetadata(
            protocol=self.protocol,
            base_url=self.base_url,
            model=self.model,
            model_version=self.model_version,
        )
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_.@/-]{0,159}", self.provider):
            raise ValueError("A registered public provider identity is required")
        if self.max_output_tokens > output_limit_upper_bound(self.base_url, self.model):
            raise ValueError("Output exceeds the registered provider boundary")
        if self.development_unlimited_budget and (
            self.provider != "minimax"
            or urlsplit(self.base_url).hostname not in {"api.minimax.cn", "api.minimax.io"}
        ):
            raise ValueError("Development budget policy is only available for MiniMax")
        return self

    def key(self):
        return (
            self.tenant_id,
            self.protocol,
            self.base_url.rstrip("/"),
            self.model,
            self.model_version,
        )


class ManagedConnection(ClosedDTO):
    id: UUID
    tenant_id: UUID
    name: str = Field(min_length=1, max_length=120)
    metadata: ModelMetadata
    provider: str
    secret: SecretSlot
    pricing: Pricing | None = None
    request_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    created_by: UUID
    created_at: datetime

    @model_validator(mode="after")
    def bound_connection(self):
        if (
            self.metadata.connection_id != self.id
            or self.secret.tenant_id != self.tenant_id
            or self.secret.protocol != self.metadata.protocol
        ):
            raise ValueError("Managed connection binding mismatch")
        return self

    @property
    def development_unlimited_budget(self):
        return False


class EgressProxy(ClosedDTO):
    """Server-owned outbound path for one exact provider hostname (D614).

    Model calls never trust environment proxies (trust_env=False). A provider that
    is only reachable through a proxy or gateway is listed here by exact hostname;
    tenant settings and model output cannot choose a proxy. Credentials are not
    accepted in the URL: the file holds no secrets.
    """

    host: str = Field(min_length=1, max_length=253)
    proxy: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def exact_boundary(self):
        from urllib.parse import urlsplit

        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}\.)*[a-z0-9-]{1,63}", self.host):
            raise ValueError("Egress host must be an exact lowercase hostname")
        try:
            parsed = urlsplit(self.proxy)
            _ = parsed.port
        except ValueError:
            raise ValueError("Invalid egress proxy") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or any(ord(c) <= 32 for c in self.proxy)
        ):
            raise ValueError("Egress proxy must be a plain http(s) proxy URL without credentials")
        return self


class EvaluatedModel(ClosedDTO):
    tenant_id: UUID
    main_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    configuration_id: UUID
    candidate_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    evaluation_ref: str = Field(min_length=1, max_length=500)
    # Same-case rubric scores (baseline, candidate), supplied by the host administrator.
    scores: dict[str, tuple[float, float]] = Field(min_length=1)

    @model_validator(mode="after")
    def no_regression(self):
        if self.main_digest == self.candidate_digest or not all(
            case.strip() and 0 <= before <= after <= 1 and after > 0
            for case, (before, after) in self.scores.items()
        ):
            raise ValueError("Model configuration requires matched, non-regressing cases")
        return self


class PlatformModel(ClosedDTO):
    """P286: a tenant model configured by the platform in the host file; nobody confirms it.

    At most one per tenant is the baseline (what ``SessionConfigurationStore.current``
    returns); the others are tier/isolation candidates that ``task_models`` and
    ``subtask_models`` reference by the deterministic id and digest of ``platform_version``.
    """

    tenant_id: UUID
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,62}$")
    baseline: bool = False
    # Ops pause a platform-managed tenant with enabled=false (MODEL_DISABLED); deleting the
    # baseline instead would hand the tenant back to an old administrator-saved version.
    enabled: bool = Field(default=True, strict=True)
    metadata: ModelMetadata

    @model_validator(mode="after")
    def host_secret_only(self):
        # The platform binds models to its own whitelist and secret slots, never to the
        # administrator-managed connections that ``connection_id`` resolves against.
        if self.metadata.connection_id is not None:
            raise ValueError("Platform models use the host whitelist, not managed connections")
        return self


class TaskModel(EvaluatedModel):
    tier: Literal["fast", "reasoning"]


class SubtaskModel(EvaluatedModel):
    isolation: Literal["research", "extract", "assistant_extract", "assistant_compare"]
    tier: Literal["fast", "standard", "reasoning"] = "fast"
    prompt_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    tool_definitions_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    output_schema_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class FailoverRoute(ClosedDTO):
    """D784 (P219): Same-whitelist, same-tier, same-data-category failover binding."""

    tenant_id: UUID
    tier: Literal["fast", "standard", "reasoning"]
    primary_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    fallback_configuration_id: UUID
    fallback_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    allowed_data_categories: tuple[str, ...] = ()

    @model_validator(mode="after")
    def distinct_fallback(self):
        if self.primary_digest == self.fallback_digest:
            raise ValueError("Failover route must point to a distinct whitelisted configuration")
        return self


class HostConfiguration(ClosedDTO):
    format_version: Literal[1]
    kms: KmsLocation
    secrets: list[SecretSlot]
    models: list[ModelHost]
    task_models: list[TaskModel] = Field(default_factory=list)
    subtask_models: list[SubtaskModel] = Field(default_factory=list)
    platform_models: list[PlatformModel] = Field(default_factory=list)
    failover_routes: list[FailoverRoute] = Field(default_factory=list)
    tier_policy: dict[Isolation, CapabilityTier] = Field(default_factory=dict)
    connections: list[ManagedConnection] = Field(default_factory=list)
    research: ResearchConfiguration | None = None
    rerank: RerankConfiguration | None = None
    mcp: McpConfiguration | None = None
    dingtalk: DingTalkConfiguration | None = None
    egress: list[EgressProxy] = Field(default_factory=list)

    def profile_tiers(self):
        return TierPolicy(tiers=self.tier_policy) if self.tier_policy else DEFAULT_TIER_POLICY

    @model_validator(mode="after")
    def unique_bindings(self):
        if self.tier_policy.get("main", "standard") != "standard":
            raise ValueError("Main execution profile must stay on the standard tier")
        failover_keys = {
            (r.tenant_id, r.tier, r.primary_digest, r.fallback_digest)
            for r in self.failover_routes
        }
        if len(failover_keys) != len(self.failover_routes):
            raise ValueError("Duplicate failover route")
        task_keys = {(row.tenant_id, row.main_digest, row.tier) for row in self.task_models}
        if len(task_keys) != len(self.task_models):
            raise ValueError("Duplicate task model for the same capability tier")
        child_keys = {(row.tenant_id, row.main_digest, row.isolation)
                      for row in self.subtask_models}
        if len(child_keys) != len(self.subtask_models):
            raise ValueError("Duplicate subtask model")
        slots = [(slot.tenant_id, slot.protocol) for slot in self.secrets]
        models = [row.key() for row in self.models]
        connections = [(row.tenant_id, row.id) for row in self.connections]
        if len(set(connections)) != len(connections):
            raise ValueError("Managed connections must be unique")
        if len(set(slots)) != len(slots) or len(set(models)) != len(models):
            raise ValueError("Tenant runtime bindings must be unique")
        if len({row.host for row in self.egress}) != len(self.egress):
            raise ValueError("Egress hosts must be unique")
        if any(slot.secret_arn.split(":")[2] != self.kms.region for slot in self.secrets):
            raise ValueError("KMS secret and endpoint regions must match")
        if any(row.secret.secret_arn.split(":")[2] != self.kms.region for row in self.connections):
            raise ValueError("Managed secret and endpoint regions must match")
        if self.mcp and any(
            slot.secret_arn.split(":")[2] != self.kms.region for slot in self.mcp.secrets
        ):
            raise ValueError("MCP KMS secret and endpoint regions must match")
        if self.research and any(
            arn.split(":")[2] != self.kms.region for arn in self.research.secret_arns()
        ):
            raise ValueError("Research KMS secret and endpoint regions must match")
        if self.rerank and any(
            arn.split(":")[2] != self.kms.region for arn in self.rerank.secret_arns()
        ):
            raise ValueError("Rerank KMS secret and endpoint regions must match")
        self._valid_platform_models(set(models), set(slots))
        return self

    def _valid_platform_models(self, whitelist, slots):
        """P286: platform models are priced, whitelisted and keyed once per tenant."""
        keys = [(row.tenant_id, row.key) for row in self.platform_models]
        if len(set(keys)) != len(keys):
            raise ValueError("Platform model keys must be unique per tenant")
        baselines = [row.tenant_id for row in self.platform_models if row.baseline]
        if len(set(baselines)) != len(baselines):
            raise ValueError("A tenant has at most one platform baseline model")
        priced = {row.key(): row for row in self.models}
        for row in self.platform_models:
            meta = row.metadata
            route = (meta.protocol, meta.base_url.rstrip("/"), meta.model, meta.model_version)
            matched = priced.get((row.tenant_id, *route))
            if matched is None or (row.tenant_id, meta.protocol) not in slots:
                raise ValueError("Platform model must match its tenant's priced whitelist")
            # The host row bounds the call: keep the metadata identical so nothing is silently
            # raised or dropped between what the platform declared and what is called.
            if meta.context_window_tokens != matched.context_window_tokens or (
                meta.max_output_tokens != min(matched.max_output_tokens, 32768)
            ):
                raise ValueError("Platform model limits must equal its whitelist row")
        self._valid_platform_routes()

    def _valid_platform_routes(self):
        """Routes registered under a platform baseline must name current platform versions."""
        from .service import platform_version

        versions = {(row.tenant_id, platform_version(row).id): (row, platform_version(row))
                    for row in self.platform_models}
        # Routes key on the baseline as it is when enabled, so pausing a tenant with
        # enabled=false keeps its routes valid instead of rejecting the whole host file.
        baselines = {
            row.tenant_id: platform_version(row.model_copy(update={"enabled": True}))
            for row in self.platform_models if row.baseline
        }
        for route in [*self.task_models, *self.subtask_models]:
            baseline = baselines.get(route.tenant_id)
            parents = {baseline.binding_digest} if baseline is not None else set()
            if isinstance(route, SubtaskModel):
                # A subtask may hang off a routed main model (P235), not only the baseline.
                parents |= {row.candidate_digest for row in self.task_models
                            if row.tenant_id == route.tenant_id}
            if baseline is not None and route.main_digest not in parents:
                raise ValueError("Routes of a platform-managed tenant must use its baseline")
            target = versions.get((route.tenant_id, route.configuration_id))
            if target is None:
                if any(cid == route.configuration_id for _, cid in versions):
                    raise ValueError("A platform candidate belongs to another tenant")
                continue
            entry, version = target
            if entry.baseline:
                # A route back to the baseline keys on it as enabled, like the routes above;
                # pausing the tenant must not reject the host file (runtime refuses anyway).
                if route.candidate_digest != baselines[route.tenant_id].binding_digest:
                    raise ValueError("Route must name the current, enabled platform candidate")
                continue
            if not entry.enabled or route.candidate_digest != version.binding_digest:
                raise ValueError("Route must name the current, enabled platform candidate")
        platform_ids = {cid for _, cid in versions}
        if any(row.fallback_configuration_id in platform_ids for row in self.failover_routes):
            raise ValueError("Failover to platform models is not supported yet")

    def platform_versions(self, tenant_id):
        """(is_baseline, version) for this tenant's platform models, in file order."""
        from .service import platform_version

        return [(row.baseline, platform_version(row))
                for row in self.platform_models if row.tenant_id == tenant_id]


class TenantRuntime:
    def __init__(self, path, *, kms_factory=AliyunKms):
        self.path, self.kms_factory = Path(path), kms_factory
        self._kms_instance = None
        self._config_cache = None

    def kms(self, config):
        key = config.kms.region, config.kms.endpoint
        current = self._kms_instance
        if current is None or current[0] != key:
            current = key, self.kms_factory(*key)
            self._kms_instance = current
        return current[1]

    def configuration(self):
        try:
            if not self.path.is_absolute():
                raise ValueError("API and Worker require the same absolute metadata path")
            st = self.path.stat()
            if st.st_size > 2_097_152:
                raise ValueError("Runtime metadata exceeds its transport bound")
            stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
            cached = self._config_cache
            if cached is not None and cached[0] == stamp:
                return cached[1]
            parsed = HostConfiguration.model_validate_json(self.path.read_bytes())
            self._config_cache = (stamp, parsed)
            return parsed
        except Exception:
            raise DomainError("SOURCE_UNAVAILABLE", "租户模型宿主配置暂不可用。") from None

    @staticmethod
    def slot(config, tenant, protocol):
        return next(
            (row for row in config.secrets if row.tenant_id == tenant and row.protocol == protocol),
            None,
        )

    @staticmethod
    def binding(config, slot, version):
        value = (
            f"{slot.tenant_id}:{slot.protocol}:{config.kms.endpoint}:{slot.secret_arn}:{version}"
        )
        return SecretBinding(
            slot.tenant_id, slot.reference, uuid5(slot.reference, value), slot.protocol, True
        )

    def current(self, tenant, protocol):
        config = self.configuration()
        slot = self.slot(config, tenant, protocol)
        if slot is None:
            return None
        kms = self.kms(config)
        version = kms.current_version(slot.secret_arn)
        return self.binding(config, slot, version) if version else None

    def resolve(self, binding):
        config = self.configuration()
        slot = next((row for row in [*config.secrets, *(c.secret for c in config.connections)]
            if (row.tenant_id, row.protocol, row.reference) == (
                binding.tenant_id, binding.protocol, binding.reference)), None)
        if slot is None:
            return None
        kms = self.kms(config)
        version = kms.current_version(slot.secret_arn)
        if not version or self.binding(config, slot, version) != binding:
            return None
        return SecretMaterial(binding, kms.value(slot.secret_arn, version))

    def model(self, scope, route):
        if getattr(route, "connection_id", None) is not None:
            return self.connection(scope.tenant_id, route)
        key = (
            scope.tenant_id,
            route.protocol,
            route.base_url.rstrip("/"),
            route.model,
            route.version,
        )
        selected = next((row for row in self.configuration().models if row.key() == key), None)
        if selected is None:
            raise DomainError("SOURCE_UNAVAILABLE", "当前模型未绑定租户服务商与价格卡。")
        return selected

    def connection(self, tenant_id, route, *, config=None):
        config = config or self.configuration()
        selected = next((row for row in config.connections
            if row.tenant_id == tenant_id and row.id == route.connection_id), None)
        version = getattr(route, "model_version", None) or route.version
        if selected is None or (
            selected.metadata.protocol, selected.metadata.base_url.rstrip("/"),
            selected.metadata.model, selected.metadata.model_version
        ) != (route.protocol, route.base_url.rstrip("/"), route.model, version):
            raise DomainError("SOURCE_UNAVAILABLE", "当前模型连接不属于本租户或配置已变化。")
        return selected

    def current_for(self, tenant_id, metadata):
        config = self.configuration()
        selected = self.connection(tenant_id, metadata, config=config)
        version = self.kms(config).current_version(selected.secret.secret_arn)
        return self.binding(config, selected.secret, version) if version else None

    def mcp_secret(self, tenant_id, reference):
        config = self.configuration()
        slot = next((
            item for item in config.mcp.secrets
            if item.tenant_id == tenant_id and item.reference == reference
        ), None) if config.mcp else None
        if slot is None:
            return None
        kms = self.kms(config)
        version = kms.current_version(slot.secret_arn)
        return kms.value(slot.secret_arn, version) if version else None

    def resolve_secret_arn(self, secret_arn: str):
        config = self.configuration()
        parts = secret_arn.split(":")
        if len(parts) < 5 or parts[2] != config.kms.region:
            return None
        kms = self.kms(config)
        version = kms.current_version(secret_arn)
        return kms.value(secret_arn, version) if version else None

    def subtask_model_for(self, scope, main_digest):
        return next((row for row in self.configuration().subtask_models
                     if (row.tenant_id, row.isolation, row.main_digest)
                     == (scope.tenant_id, scope.isolation, main_digest)), None)

    def tier_policy_for(self):
        return self.configuration().profile_tiers()

    def failover_routes_for(self, scope, primary_digest: str, tier: str):
        return tuple(
            row
            for row in self.configuration().failover_routes
            if (row.tenant_id, row.primary_digest, row.tier)
            == (scope.tenant_id, primary_digest, tier)
        )

    def provider_for(self, scope, route):
        return self.model(scope, route).provider

    def egress_for(self, target_url):
        """Proxy for this exact provider host, read per call like routes and prices."""
        from urllib.parse import urlsplit

        host = urlsplit(target_url).hostname
        return next((row.proxy for row in self.configuration().egress if row.host == host), None)

    def output_limit_for(self, scope, route):
        if getattr(route, "connection_id", None) is not None:
            self.connection(scope.tenant_id, route)
            return route.max_output_tokens
        return self.model(scope, route).max_output_tokens

    def development_budget_for(self, scope, route):
        return self.model(scope, route).development_unlimited_budget

    def rate_card_for(self, scope, route):
        model = self.model(scope, route)
        if model.pricing is None:
            raise DomainError("SOURCE_UNAVAILABLE", "此服务商尚未填写已核对的价格与计费资料。")
        card = RateCard(
            provider=model.provider,
            model=route.model,
            configuration_version=route.version,
            **model.pricing.model_dump(),
        )
        card.validate(model.provider, route)
        return card


def runtime_ports(engine=None):
    from pdos_next.agent.domain_bindings.bootstrap import RuntimePorts

    path = os.environ.get("PDOS_TENANT_RUNTIME_CONFIG")
    if not path:
        return RuntimePorts()
    from pdos_next.agent.model_configuration.local_kms import factory_for

    host = TenantRuntime(path, kms_factory=factory_for)
    research = {}
    mcp = {}
    reranker = None
    try:
        rerank_config = host.configuration().rerank
    except DomainError:
        rerank_config = None
    if rerank_config is not None:
        from pdos_next.agent.enterprise_search.embedding_rerank import configured_reranker

        reranker = configured_reranker(rerank_config, host)
    if engine is not None:
        try:
            config = host.configuration().research
        except DomainError:
            config = None  # Other business features stay available; model status reports the error.
        if config is not None:
            from pdos_next.agent.research.runtime import configured_ports

            try:
                research = configured_ports(engine, config, host)
            except OSError:
                research = {}  # A missing research volume must not disable ordinary business APIs.
        try:
            config = host.configuration().mcp
        except DomainError:
            config = None
        if config is not None:
            from pdos_next.agent.subtasks.mcp_runtime import configured_ports as mcp_ports
            try:
                mcp = mcp_ports(engine, config, host)
            except OSError:
                mcp = {}  # Missing MCP storage only disables the corresponding read path.
    from pdos_next.providers.agent_client import AgentProviderClient

    return RuntimePorts(
        secrets=host,
        subtask_model_for=host.subtask_model_for,
        routing_configuration=host.configuration,
        provider_client=AgentProviderClient(egress_for=host.egress_for),
        provider_for=host.provider_for,
        rate_card_for=host.rate_card_for,
        output_limit_for=host.output_limit_for,
        development_budget_for=host.development_budget_for,
        egress_for=host.egress_for,
        reranker=reranker,
        **research,
        **mcp,
    )
