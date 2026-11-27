"""Default server research ports; authority remains in the current Run and domain policy."""

import re
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, model_validator

from pdos_next.schemas.model_configuration.dto import ClosedDTO

_PROVIDER_PATTERN = r"[A-Za-z0-9][A-Za-z0-9:_.@/-]{0,159}"
_SECRET_ARN_PATTERN = r"^acs:kms:[a-z0-9-]+:[0-9]+:secret/[^\s]+$"


def _valid_endpoint(value: str, *, schemes: set[str]) -> bool:
    endpoint = urlsplit(value)
    return (
        endpoint.scheme in schemes
        and bool(endpoint.hostname)
        and endpoint.username is None
        and endpoint.password is None
        and not endpoint.query
        and not endpoint.fragment
    )


class TavilyResearchConfiguration(ClosedDTO):
    provider: str = Field(default="tavily", min_length=1, max_length=160)
    secret_arn: str = Field(pattern=_SECRET_ARN_PATTERN)
    endpoint: str = "https://api.tavily.com/search"
    max_results: int = Field(default=10, strict=True, ge=1, le=20)
    enabled: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def valid_tavily(self):
        if not re.fullmatch(_PROVIDER_PATTERN, self.provider) or not _valid_endpoint(
            self.endpoint, schemes={"https"}
        ):
            raise ValueError("Tavily requires a named provider and credential-free HTTPS endpoint")
        return self


class FirecrawlResearchConfiguration(ClosedDTO):
    provider: str = Field(default="firecrawl", min_length=1, max_length=160)
    secret_arn: str = Field(pattern=_SECRET_ARN_PATTERN)
    endpoint: str = "https://api.firecrawl.dev"
    use_for_search: bool = Field(default=False, strict=True)
    use_for_read: bool = Field(default=True, strict=True)
    max_results: int = Field(default=10, strict=True, ge=1, le=20)
    enabled: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def valid_firecrawl(self):
        if not re.fullmatch(_PROVIDER_PATTERN, self.provider) or not _valid_endpoint(
            self.endpoint, schemes={"https"}
        ):
            raise ValueError(
                "Firecrawl requires a named provider and credential-free HTTPS endpoint"
            )
        return self


class ResearchConfiguration(ClosedDTO):
    artifact_root: str
    search_endpoint: str | None = None
    search_provider: str | None = Field(default=None, min_length=1, max_length=160)
    tavily: TavilyResearchConfiguration | None = None
    firecrawl: FirecrawlResearchConfiguration | None = None

    @model_validator(mode="after")
    def server_locations(self):
        if not Path(self.artifact_root).is_absolute():
            raise ValueError("An absolute private research artifact root is required")
        if self.search_endpoint is not None:
            if (
                not _valid_endpoint(self.search_endpoint, schemes={"http", "https"})
                or not self.search_provider
                or not re.fullmatch(_PROVIDER_PATTERN, self.search_provider)
            ):
                raise ValueError(
                    "Trusted credential-free search endpoint and named search provider required"
                )
        elif self.search_provider is not None:
            raise ValueError("search_provider requires search_endpoint")
        firecrawl_search = (
            self.firecrawl is not None
            and self.firecrawl.enabled
            and self.firecrawl.use_for_search
        )
        has_search = (
            self.search_endpoint is not None
            or (self.tavily is not None and self.tavily.enabled)
            or firecrawl_search
        )
        if not has_search:
            raise ValueError("At least one enabled research search backend is required")
        return self

    def secret_arns(self) -> tuple[str, ...]:
        arns = []
        if self.tavily is not None:
            arns.append(self.tavily.secret_arn)
        if self.firecrawl is not None:
            arns.append(self.firecrawl.secret_arn)
        return tuple(arns)


def configured_ports(engine, config, host=None):
    from pdos_next.agent.domain_bindings.proposal_context import check
    from pdos_next.agent.session.run_store import KernelStore
    from pdos_next.agent.subtasks.research_adapter import ResearchArtifacts

    from .egress import decide
    from .providers import (
        FallbackSearchAdapter,
        FirecrawlPageReader,
        FirecrawlSearchAdapter,
        TavilySearchAdapter,
    )
    from .search import SearxSearchAdapter
    from .service import ResearchService

    store = KernelStore(engine)
    artifacts = ResearchArtifacts(config.artifact_root, current=store.current)

    def egress(scope, provider, _categories, text):
        # The service's arguments cannot replace current persisted authority or categories.
        check(store, scope)
        with store.transaction(scope) as (session, run):
            decision = decide(session, scope, run, provider, text)
        store.emit(
            scope,
            {
                "type": "egress_checked",
                "channel": "research",
                **{
                    key: value.isoformat() if hasattr(value, "isoformat") else value
                    for key, value in asdict(decision).items()
                },
            },
        )
        return decision

    proxy_for = host.egress_for if host is not None else None

    def secret_for(arn: str):
        return (lambda: host.resolve_secret_arn(arn)) if host is not None else (lambda: None)

    search_adapters = []
    if config.tavily is not None and config.tavily.enabled:
        search_adapters.append(
            TavilySearchAdapter(
                secret_for(config.tavily.secret_arn),
                endpoint=config.tavily.endpoint,
                provider=config.tavily.provider,
                max_results=config.tavily.max_results,
                proxy_for=proxy_for,
            )
        )
    if (
        config.firecrawl is not None
        and config.firecrawl.enabled
        and config.firecrawl.use_for_search
    ):
        search_adapters.append(
            FirecrawlSearchAdapter(
                secret_for(config.firecrawl.secret_arn),
                endpoint=config.firecrawl.endpoint,
                provider=config.firecrawl.provider,
                max_results=config.firecrawl.max_results,
                proxy_for=proxy_for,
            )
        )
    if config.search_endpoint is not None and config.search_provider is not None:
        search_adapters.append(
            SearxSearchAdapter(config.search_endpoint, provider=config.search_provider)
        )

    search_adapter = (
        search_adapters[0]
        if len(search_adapters) == 1
        else FallbackSearchAdapter(search_adapters)
    )
    page_reader = None
    if config.firecrawl is not None and config.firecrawl.enabled and config.firecrawl.use_for_read:
        page_reader = FirecrawlPageReader(
            secret_for(config.firecrawl.secret_arn),
            endpoint=config.firecrawl.endpoint,
            provider=config.firecrawl.provider,
            proxy_for=proxy_for,
        )

    service = ResearchService(
        search_adapter,
        egress=egress,
        snapshot_sink=artifacts.save_snapshot,
        page_reader=page_reader,
    )
    return {
        "research_service": service,
        "research_artifacts": artifacts,
    }
