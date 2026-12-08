"""On-demand post-RLS reranker over authorized enterprise search candidates (P224).

Fast Path domain APIs never invoke this module. Exact identifier/code matches stay
pinned at the top; only already-RLS-authorized non-exact direct candidates are sent
to the configured reranker inside a registered agent graph after P26 egress checks.
Any provider/KMS/timeout failure degrades cleanly back to the RRF/keyword ordering.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from pdos_next.agent.governance import policy
from pdos_next.errors import DomainError
from pdos_next.ops.tracing import span as trace_span
from pdos_next.providers.client import _identifier, _integer, json_value
from pdos_next.providers.types import ProviderError
from pdos_next.schemas.model_configuration.dto import ClosedDTO

PINNED_CHANNELS = frozenset({"exact_id", "exact_code", "code_family"})
MAX_RESPONSE_BYTES = 1_048_576
MAX_DOCUMENTS = 20


class RerankConfiguration(ClosedDTO):
    """Server-owned host configuration for on-demand cross-encoder reranking (P224)."""

    enabled: bool = True
    provider: str = Field(min_length=1, max_length=160)
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9:_.@/-]{0,159}$")
    secret_arn: str = Field(pattern=r"^acs:kms:[a-z0-9-]+:[0-9]+:secret/[^\s]+$")
    top_n: int = Field(default=10, strict=True, ge=2, le=MAX_DOCUMENTS)
    timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    max_doc_chars: int = Field(default=2000, strict=True, ge=200, le=4000)
    input_per_million_usd: Decimal = Field(default=Decimal("0.075"), ge=0, allow_inf_nan=False)

    @field_validator("base_url")
    @classmethod
    def valid_endpoint(cls, value: str) -> str:
        endpoint = urlsplit(value)
        if (
            endpoint.scheme not in {"http", "https"}
            or not endpoint.hostname
            or endpoint.username
            or endpoint.password
            or endpoint.query
            or endpoint.fragment
            or (
                endpoint.scheme != "https"
                and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}
            )
        ):
            raise ValueError("An explicit HTTPS or local rerank endpoint is required")
        return value.rstrip("/")

    @field_validator("provider")
    @classmethod
    def valid_provider(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_.@/-]{0,159}", value):
            raise ValueError("A registered public provider identity is required")
        return value

    def secret_arns(self) -> tuple[str, ...]:
        return (self.secret_arn,)


@dataclass(frozen=True)
class RerankResponse:
    order: tuple[tuple[int, float], ...]
    input_tokens: int | None = None
    request_id: str | None = None


def _proxy_transport(proxy):
    from pdos_next.core.egress_address import PublicHTTPTransport

    # D884: the proxy resolves; the provider host's answer is still checked.
    return PublicHTTPTransport(retries=0, proxy=proxy, pin=False)


def _usage_tokens(body: dict) -> int | None:
    raw = body.get("usage")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("Invalid rerank usage")
    measured = raw.get("prompt_tokens", raw.get("total_tokens"))
    if measured is None:
        return None
    value = _integer(measured)
    if value > 2_147_483_647:
        raise ValueError("Rerank usage exceeds accounting bound")
    return value


def _validate_results(body: dict, *, count: int, request_id: str | None) -> RerankResponse:
    rows = body.get("results")
    if not isinstance(rows, list) or not rows or len(rows) > count:
        raise ValueError("Rerank results shape mismatch")
    seen: set[int] = set()
    ordered: list[tuple[int, float]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Rerank row must be an object")
        idx = row.get("index")
        score = row.get("relevance_score")
        if (
            type(idx) is not int
            or not 0 <= idx < count
            or idx in seen
            or type(score) not in {int, float}
            or not math.isfinite(score)
        ):
            raise ValueError("Invalid rerank index or score")
        seen.add(idx)
        ordered.append((idx, float(score)))
    ordered.sort(key=lambda pair: (-pair[1], pair[0]))
    return RerankResponse(
        order=tuple(ordered),
        input_tokens=_usage_tokens(body),
        request_id=request_id,
    )


class OpenAIRerankClient:
    """OpenAI/DashScope-compatible /reranks client with D614 host egress proxy routing."""

    def __init__(self, *, transport=None, egress_for=None, proxy_transport=_proxy_transport):
        import httpx

        from pdos_next.core.egress_address import PublicHTTPTransport

        self.http = httpx.Client(
            transport=transport or PublicHTTPTransport(retries=0),
            trust_env=False,
            follow_redirects=False,
        )
        self.egress_for, self.proxy_transport, self._proxied = egress_for, proxy_transport, {}

    def _client_for(self, target: str):
        import httpx

        proxy = self.egress_for(target) if self.egress_for is not None else None
        if proxy is None:
            return self.http
        client = self._proxied.get(proxy)
        if client is None:
            client = httpx.Client(
                transport=self.proxy_transport(proxy),
                trust_env=False,
                follow_redirects=False,
            )
            self._proxied[proxy] = client
        return client

    def close(self):
        self.http.close()
        for client in self._proxied.values():
            client.close()
        self._proxied.clear()

    def rerank(
        self,
        config: RerankConfiguration,
        query: str,
        documents: tuple[str, ...],
        api_key: str,
    ) -> RerankResponse:
        from pdos_agent_runtime.graph import in_registered_agent_graph

        from pdos_next.agent.subtasks.result_continuation import serialized

        if not in_registered_agent_graph():
            raise DomainError("FORBIDDEN_SCOPE", "Rerank 必须经已注册执行图。")
        if not query.strip() or not 2 <= len(documents) <= MAX_DOCUMENTS:
            raise DomainError("VALIDATION_FAILED", "Rerank 输入超出固定边界。")
        target = config.base_url + "/reranks"
        payload = {
            "model": config.model,
            "query": query[:2000],
            "documents": [doc[: config.max_doc_chars] for doc in documents],
            "top_n": len(documents),
        }
        client = self._client_for(target)
        request_id = None
        try:
            with client.stream(
                "POST",
                target,
                headers={
                    "Authorization": "Bearer " + api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                content=serialized(payload).encode(),
                timeout=config.timeout_seconds,
            ) as response:
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise ValueError("Rerank response exceeds byte cap")
                    chunks.append(chunk)
                request_id = _identifier(response.headers.get("x-request-id"))
                if response.status_code != 200:
                    raise ValueError("Rerank status mismatch")
                body = json_value(b"".join(chunks))
                if not isinstance(body, dict):
                    raise TypeError("Rerank response must be an object")
                return _validate_results(body, count=len(documents), request_id=request_id)
        except Exception:  # noqa: BLE001 -- provider/KMS errors must be redacted
            raise ProviderError("PROVIDER_RESPONSE_INVALID", request_id=request_id) from None


def _estimate_micro_usd(tokens: int | None, rate_per_million: Decimal) -> int | None:
    if tokens is None:
        return None
    micro = (Decimal(tokens) * rate_per_million).to_integral_value(rounding=ROUND_CEILING)
    return int(micro)


class RerankService:
    """Post-RLS, on-demand reranking coordinator for assistant.search (P224)."""

    def __init__(
        self,
        config: RerankConfiguration,
        *,
        resolve_secret,
        client: OpenAIRerankClient | None = None,
        egress_for=None,
    ):
        self.config = config
        self.resolve_secret = resolve_secret
        self.client = client or OpenAIRerankClient(egress_for=egress_for)

    def apply(self, session, store, scope, query: str, result: dict, *, source_guard) -> dict:
        if not self.config.enabled:
            return {
                **result,
                "rerank": {"status": "disabled", "applied": False, "model": self.config.model},
            }
        items = list(result.get("items") or ())
        pinned = [row for row in items if row.get("channel") in PINNED_CHANNELS]
        relations = [row for row in items if row.get("channel") == "relation"]
        direct = [
            row
            for row in items
            if row.get("channel") not in PINNED_CHANNELS and row.get("channel") != "relation"
        ]
        if len(direct) <= 1:
            return {
                **result,
                "rerank": {
                    "status": "skipped_exact_or_single",
                    "applied": False,
                    "model": self.config.model,
                    "pinned_count": len(pinned),
                    "candidate_count": len(direct),
                },
            }
        candidates = direct[: self.config.top_n]
        overflow = direct[self.config.top_n :]

        # Fetch bounded text inside the caller's already-open RLS human_snapshot session.
        from .assistant_sources import current

        provisional = {str(idx): row for idx, row in enumerate(candidates)}
        actual, _missing = current(session, provisional, with_body=True)
        limit = self.config.max_doc_chars
        readable_pairs = [
            (row, f"{actual[str(idx)]['title']}\n{actual[str(idx)]['body']}"[:limit])
            for idx, row in enumerate(candidates)
            if str(idx) in actual
        ]
        if len(readable_pairs) <= 1:
            return {
                **result,
                "rerank": {
                    "status": "skipped_exact_or_single",
                    "applied": False,
                    "model": self.config.model,
                    "pinned_count": len(pinned),
                    "candidate_count": len(readable_pairs),
                },
            }

        # P26 egress check over Run-carried + candidate categories before any outbound IO.
        categories = set(source_guard(scope)) | {"internal"}
        if any(row.get("customer_original") for row, _text in readable_pairs):
            categories.add("customer_original")
        with store.transaction(scope) as (run_session, _run):
            try:
                policy.egress(
                    run_session,
                    scope,
                    self.config.provider,
                    data_categories=frozenset(categories),
                )
            except DomainError as error:
                if error.detail.get("reason_key") == "provider_agreement_category":
                    return {
                        **result,
                        "rerank": {
                            "status": "egress_not_permitted",
                            "applied": False,
                            "model": self.config.model,
                            "provider": self.config.provider,
                        },
                    }
                raise

        documents = tuple(text for _row, text in readable_pairs)
        started = time.perf_counter()
        with trace_span(
            "enterprise_search.rerank",
            {
                "pdos.span.kind": "rerank",
                "pdos.run_id": str(scope.run_id),
                "pdos.isolation": scope.isolation,
                "pdos.model": self.config.model,
            },
        ) as otel:
            try:
                secret = self.resolve_secret(self.config.secret_arn)
                if secret is None:
                    raise DomainError("SOURCE_UNAVAILABLE", "Rerank 凭据暂不可用。")
                response = self.client.rerank(
                    self.config, query, documents, secret.get_secret_value()
                )
            except Exception:  # noqa: BLE001 -- degrade cleanly to RRF ordering
                elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
                otel.set_attribute("pdos.outcome", "unavailable")
                otel.set_attribute("pdos.provider_total_ms", elapsed_ms)
                return {
                    **result,
                    "rerank": {
                        "status": "unavailable",
                        "applied": False,
                        "model": self.config.model,
                        "provider": self.config.provider,
                        "elapsed_ms": elapsed_ms,
                    },
                }
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            otel.set_attribute("pdos.outcome", "applied")
            otel.set_attribute("pdos.provider_total_ms", elapsed_ms)
            if response.input_tokens is not None:
                otel.set_attribute("pdos.tokens.input", response.input_tokens)

        reordered: list[dict] = []
        placed: set[int] = set()
        for idx, _score in response.order:
            reordered.append(readable_pairs[idx][0])
            placed.add(idx)
        for idx, (row, _text) in enumerate(readable_pairs):
            if idx not in placed:
                reordered.append(row)

        merged = pinned + reordered + overflow + relations
        reindexed = [{**row, "rank": number} for number, row in enumerate(merged, 1)]
        trace = dict(result.get("query_trace") or {})
        trace["rerank_applied"] = True
        trace["rerank_model"] = self.config.model
        estimated = _estimate_micro_usd(response.input_tokens, self.config.input_per_million_usd)
        return {
            **result,
            "items": reindexed,
            "returned": len(reindexed),
            "ranking_version": f"{result['ranking_version']}+{self.config.model}",
            "query_trace": trace,
            "rerank": {
                "status": "applied",
                "applied": True,
                "model": self.config.model,
                "provider": self.config.provider,
                "candidate_count": len(readable_pairs),
                "pinned_count": len(pinned),
                "elapsed_ms": elapsed_ms,
                "input_tokens": response.input_tokens,
                "estimated_micro_usd": estimated,
                "request_id": response.request_id,
            },
        }


def configured_reranker(config: RerankConfiguration | None, host) -> RerankService | None:
    if config is None or not config.enabled:
        return None
    if not callable(getattr(host, "resolve_secret_arn", None)):
        return None
    return RerankService(
        config,
        resolve_secret=host.resolve_secret_arn,
        egress_for=getattr(host, "egress_for", None),
    )
