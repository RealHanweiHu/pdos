"""Commercial research providers (Tavily + Firecrawl) and policy-safe fallback chains.

Credentials are resolved per request through the trusted KMS/Keychain seam; no API key
or proxy is ever read from process environment variables. Policy refusals (DomainError)
never fall back to another provider.
"""

import inspect
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from pdos_next.errors import DomainError

from .types import SearchHit, SearchOptions
from .web import HTTPResponse, ResearchError, ResourceLimits, canonical_url, extract_markdown

_DEFAULT_TAVILY_ENDPOINT = "https://api.tavily.com/search"
_DEFAULT_FIRECRAWL_ENDPOINT = "https://api.firecrawl.dev"
_FIRECRAWL_TBS = {"day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}


def _supports_options(fn) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return "options" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _normalized_site_key(url: str) -> tuple[str, str, str]:
    parsed = urlsplit(canonical_url(url))
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or "/"
    return host, path, parsed.query


def _compatible_firecrawl_url(requested: str, reported: str) -> bool:
    """Allow safe same-site canonical normalization (www., trailing slash, http->https)."""
    req = urlsplit(canonical_url(requested))
    rep = urlsplit(canonical_url(reported))
    if req.scheme == "https" and rep.scheme != "https":
        return False
    return _normalized_site_key(requested) == _normalized_site_key(reported)


def _validate_https_endpoint(endpoint: str, label: str) -> str:
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"{label} endpoint must be an explicit credential-free HTTPS URL")
    return endpoint


def _resolve_secret(secret_resolver: Callable[[], SecretStr | None], provider: str, reason: str):
    try:
        secret = secret_resolver()
    except Exception:
        secret = None
    if not isinstance(secret, SecretStr) or not secret.get_secret_value().strip():
        raise ResearchError(
            reason,
            f"{provider} credentials are unavailable",
            provider=provider,
        )
    return secret.get_secret_value().strip()


async def _bounded_post_json(
    url: str,
    *,
    provider: str,
    api_key: str,
    payload: dict[str, object],
    timeout: float,
    max_response_bytes: int,
    proxy: str | None = None,
    transport=None,
) -> tuple[int, bytes, dict[str, str]]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    client_kwargs = {
        "transport": transport,
        "trust_env": False,
        "follow_redirects": False,
        "timeout": timeout,
    }
    if proxy and transport is None:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            async with client.stream("POST", url, headers=headers, json=payload) as response:
                encoding = response.headers.get("Content-Encoding", "identity").lower()
                if encoding != "identity":
                    raise ResearchError(
                        "provider_encoding_unsupported",
                        f"{provider} compressed response requires bounded decoding",
                        provider=provider,
                    )
                chunks, size = [], 0

                async def raw_chunks():
                    if response.is_stream_consumed:
                        yield response.content
                    else:
                        async for chunk in response.aiter_raw():
                            yield chunk

                async for chunk in raw_chunks():
                    size += len(chunk)
                    if size > max_response_bytes:
                        raise ResearchError(
                            "provider_body_limit",
                            f"{provider} response exceeds its byte budget",
                            provider=provider,
                        )
                    chunks.append(chunk)
                return (
                    response.status_code,
                    b"".join(chunks),
                    {
                        "request_id": response.headers.get("X-Request-ID") or "",
                        "retry_after": response.headers.get("Retry-After") or "",
                    },
                )
        except ResearchError:
            raise
        except httpx.HTTPError as exc:
            # Never propagate httpx exception text verbatim in case headers are echoed.
            raise ResearchError(
                "provider_connection_failed",
                f"{provider} HTTP connection failed",
                provider=provider,
            ) from exc


def _raise_for_provider_status(status: int, *, provider: str, meta: dict[str, str], stage: str):
    if 200 <= status < 300:
        return
    if status in {401, 403}:
        reason = f"{stage}_auth_error"
        message = f"{provider} credentials were rejected (HTTP {status})"
    elif status == 402:
        reason = f"{stage}_quota_exceeded"
        message = f"{provider} quota is exhausted (HTTP 402)"
    elif status == 429:
        reason = f"{stage}_rate_limited"
        message = f"{provider} rate limited the request (HTTP 429)"
    else:
        reason = f"{stage}_http_error"
        message = f"{provider} returned HTTP {status}"
    raise ResearchError(
        reason,
        message,
        provider=provider,
        http_status=status,
        request_id=meta.get("request_id") or None,
        retry_after=meta.get("retry_after") or None,
    )


class TavilySearchAdapter:
    """Fixed-endpoint Tavily search adapter using KMS/Keychain secret resolution."""

    def __init__(
        self,
        secret_resolver: Callable[[], SecretStr | None],
        *,
        endpoint: str = _DEFAULT_TAVILY_ENDPOINT,
        provider: str = "tavily",
        max_results: int = 10,
        proxy_for: Callable[[str], str | None] | None = None,
        transport=None,
        timeout: float = 20.0,
        max_response_bytes: int = 2 * 1024 * 1024,
    ):
        _validate_https_endpoint(endpoint, "Tavily")
        if not provider or timeout <= 0 or max_response_bytes <= 0 or not 1 <= max_results <= 20:
            raise ValueError("Tavily provider, result limit and resource budgets are required")
        self.endpoint, self.provider = endpoint, provider
        self._secret_resolver = secret_resolver
        self.max_results = max_results
        self._proxy_for = proxy_for
        self._transport = transport
        self.timeout, self.max_response_bytes = timeout, max_response_bytes

    async def search(
        self, query: str, *, options: SearchOptions | None = None
    ) -> tuple[SearchHit, ...]:
        api_key = _resolve_secret(
            self._secret_resolver, self.provider, "search_credentials_unavailable"
        )
        proxy = self._proxy_for(self.endpoint) if self._proxy_for else None
        limit = (
            min(max(options.max_results, 1), 20)
            if options and options.max_results is not None
            else self.max_results
        )
        payload: dict[str, object] = {
            "query": query,
            "max_results": limit,
            "search_depth": options.search_depth if options else "basic",
            "include_answer": False,
            "include_raw_content": False,
        }
        if options is not None:
            if options.time_range:
                payload["time_range"] = options.time_range
            if options.include_domains:
                payload["include_domains"] = list(options.include_domains)
            if options.exclude_domains:
                payload["exclude_domains"] = list(options.exclude_domains)
        status, content, meta = await _bounded_post_json(
            self.endpoint,
            provider=self.provider,
            api_key=api_key,
            payload=payload,
            timeout=self.timeout,
            max_response_bytes=self.max_response_bytes,
            proxy=proxy,
            transport=self._transport,
        )
        _raise_for_provider_status(status, provider=self.provider, meta=meta, stage="search")
        try:
            decoded = json.loads(content)
            results = decoded["results"] if isinstance(decoded, dict) else None
            if not isinstance(results, list):
                raise ValueError("results")
            hits = []
            for item in results[:40]:
                if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                    continue
                title = item.get("title")
                summary = item.get("content")
                hits.append(
                    SearchHit(
                        item["url"],
                        title if isinstance(title, str) else "",
                        summary if isinstance(summary, str) else "",
                        self.provider,
                    )
                )
            return tuple(hits)
        except (ValueError, TypeError, KeyError) as exc:
            raise ResearchError(
                "invalid_search_result",
                "Tavily search returned invalid JSON metadata",
                provider=self.provider,
            ) from exc


class FirecrawlSearchAdapter:
    """Optional Firecrawl /v2/search adapter using KMS/Keychain secret resolution."""

    def __init__(
        self,
        secret_resolver: Callable[[], SecretStr | None],
        *,
        endpoint: str = _DEFAULT_FIRECRAWL_ENDPOINT,
        provider: str = "firecrawl",
        max_results: int = 10,
        proxy_for: Callable[[str], str | None] | None = None,
        transport=None,
        timeout: float = 20.0,
        max_response_bytes: int = 2 * 1024 * 1024,
    ):
        _validate_https_endpoint(endpoint, "Firecrawl")
        if not provider or timeout <= 0 or max_response_bytes <= 0 or not 1 <= max_results <= 20:
            raise ValueError("Firecrawl provider, result limit and resource budgets are required")
        self.endpoint = endpoint.rstrip("/") + "/v2/search"
        self.provider = provider
        self._secret_resolver = secret_resolver
        self.max_results = max_results
        self._proxy_for = proxy_for
        self._transport = transport
        self.timeout, self.max_response_bytes = timeout, max_response_bytes

    async def search(
        self, query: str, *, options: SearchOptions | None = None
    ) -> tuple[SearchHit, ...]:
        api_key = _resolve_secret(
            self._secret_resolver, self.provider, "search_credentials_unavailable"
        )
        proxy = self._proxy_for(self.endpoint) if self._proxy_for else None
        limit = (
            min(max(options.max_results, 1), 20)
            if options and options.max_results is not None
            else self.max_results
        )
        payload: dict[str, object] = {
            "query": query,
            "limit": limit,
            "sources": ["web"],
            "timeout": int(min(self.timeout, 15.0) * 1000),
        }
        if options is not None and options.time_range:
            payload["tbs"] = _FIRECRAWL_TBS[options.time_range]
        status, content, meta = await _bounded_post_json(
            self.endpoint,
            provider=self.provider,
            api_key=api_key,
            payload=payload,
            timeout=self.timeout,
            max_response_bytes=self.max_response_bytes,
            proxy=proxy,
            transport=self._transport,
        )
        _raise_for_provider_status(status, provider=self.provider, meta=meta, stage="search")
        try:
            decoded = json.loads(content)
            if not isinstance(decoded, dict) or decoded.get("success") is not True:
                raise ValueError("success")
            data = decoded.get("data")
            results = data.get("web") if isinstance(data, dict) else None
            if not isinstance(results, list):
                raise ValueError("web")
            hits = []
            for item in results[:40]:
                if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                    continue
                title = item.get("title")
                summary = item.get("description")
                hits.append(
                    SearchHit(
                        item["url"],
                        title if isinstance(title, str) else "",
                        summary if isinstance(summary, str) else "",
                        self.provider,
                    )
                )
            return tuple(hits)
        except (ValueError, TypeError, KeyError) as exc:
            raise ResearchError(
                "invalid_search_result",
                "Firecrawl search returned invalid JSON metadata",
                provider=self.provider,
            ) from exc


class FirecrawlPageReader:
    """Firecrawl /v2/scrape reader; unverified redirects or failures fall back to pinned GET."""

    def __init__(
        self,
        secret_resolver: Callable[[], SecretStr | None],
        *,
        endpoint: str = _DEFAULT_FIRECRAWL_ENDPOINT,
        provider: str = "firecrawl",
        proxy_for: Callable[[str], str | None] | None = None,
        transport=None,
        timeout: float = 20.0,
        max_response_bytes: int = 4 * 1024 * 1024,
    ):
        _validate_https_endpoint(endpoint, "Firecrawl")
        if not provider or timeout <= 0 or max_response_bytes <= 0:
            raise ValueError("Firecrawl provider and resource budgets are required")
        self.endpoint = endpoint.rstrip("/") + "/v2/scrape"
        self.provider = provider
        self._secret_resolver = secret_resolver
        self._proxy_for = proxy_for
        self._transport = transport
        self.timeout, self.max_response_bytes = timeout, max_response_bytes

    async def read(self, url: str, limits: ResourceLimits) -> tuple[str, str, str]:
        target = canonical_url(url)
        api_key = _resolve_secret(
            self._secret_resolver, self.provider, "reader_credentials_unavailable"
        )
        proxy = self._proxy_for(self.endpoint) if self._proxy_for else None
        status, content, meta = await _bounded_post_json(
            self.endpoint,
            provider=self.provider,
            api_key=api_key,
            payload={
                "url": target,
                "formats": ["markdown"],
                "onlyMainContent": True,
                "skipTlsVerification": False,
                "timeout": int(min(limits.timeout_seconds, 15.0) * 1000),
                "maxAge": 0,
                "parsers": [],
            },
            timeout=min(self.timeout, limits.timeout_seconds),
            max_response_bytes=max(self.max_response_bytes, limits.max_body_bytes),
            proxy=proxy,
            transport=self._transport,
        )
        _raise_for_provider_status(status, provider=self.provider, meta=meta, stage="read")
        try:
            decoded = json.loads(content)
        except (ValueError, TypeError) as exc:
            raise ResearchError(
                "invalid_read_result",
                "Firecrawl scrape returned invalid JSON",
                provider=self.provider,
            ) from exc
        if not isinstance(decoded, dict) or decoded.get("success") is not True:
            raise ResearchError(
                "read_failed",
                "Firecrawl scrape did not complete",
                provider=self.provider,
            )
        data = decoded.get("data")
        metadata = data.get("metadata") if isinstance(data, dict) else None
        if not isinstance(metadata, dict):
            raise ResearchError(
                "invalid_read_result",
                "Firecrawl scrape response missing metadata",
                provider=self.provider,
            )
        source_url = metadata.get("sourceURL")
        final_url = metadata.get("url")
        if not isinstance(source_url, str) or not isinstance(final_url, str):
            raise ResearchError(
                "invalid_read_result",
                "Firecrawl scrape missing sourceURL or final URL",
                provider=self.provider,
            )
        # Allow safe same-site canonical normalization; reject cross-host or path-changing
        # redirects so caller falls back to per-hop verified pinned GET.
        if not _compatible_firecrawl_url(target, source_url) or not _compatible_firecrawl_url(
            target, final_url
        ):
            raise ResearchError(
                "reader_redirect_unverified",
                "Firecrawl reported a redirected URL; falling back to per-hop read",
                provider=self.provider,
            )
        resolved_final = canonical_url(final_url)
        page_status = metadata.get("statusCode")
        if not isinstance(page_status, int) or not 200 <= page_status < 300:
            raise ResearchError(
                "read_http_error",
                f"Firecrawl target page returned HTTP {page_status}",
                provider=self.provider,
                http_status=page_status if isinstance(page_status, int) else None,
            )
        raw_md = data.get("markdown")
        if isinstance(raw_md, str) and raw_md.strip():
            encoded_md = raw_md.encode("utf-8")
            if len(encoded_md) > limits.max_body_bytes:
                raise ResearchError(
                    "body_limit",
                    "Firecrawl markdown exceeds the byte budget",
                    provider=self.provider,
                )
            markdown = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", raw_md).strip()
            if len(markdown) > limits.max_markdown_chars:
                raise ResearchError(
                    "markdown_limit",
                    "Firecrawl markdown exceeds the character budget",
                    provider=self.provider,
                )
            title = (
                " ".join(metadata["title"].split())[:240]
                if isinstance(metadata.get("title"), str) and metadata["title"].strip()
                else next(
                    (
                        line.lstrip("# ").strip()[:240]
                        for line in markdown.splitlines()
                        if line.strip()
                    ),
                    "",
                )
            )
            return title, markdown, resolved_final
        html = data.get("html")
        if not isinstance(html, str) or not html.strip():
            raise ResearchError(
                "empty_read_result",
                "Firecrawl returned no readable content",
                provider=self.provider,
            )
        encoded = html.encode("utf-8")
        if len(encoded) > limits.max_body_bytes:
            raise ResearchError(
                "body_limit",
                "Firecrawl HTML exceeds the byte budget",
                provider=self.provider,
            )
        title, markdown = extract_markdown(
            HTTPResponse(200, (("content-type", "text/html; charset=utf-8"),), encoded),
            limits,
        )
        if not title and isinstance(metadata.get("title"), str):
            title = " ".join(metadata["title"].split())[:240]
        return title, markdown, resolved_final


class FallbackSearchAdapter:
    """Ordered search fallback; egress policy refusals and cancellations never fall back."""

    def __init__(self, adapters: Sequence[object]):
        ordered = tuple(adapters)
        if not ordered:
            raise ValueError("At least one search adapter is required")
        self.adapters = ordered

    @property
    def provider(self) -> str:
        return self.adapters[0].provider

    @property
    def providers(self) -> tuple[str, ...]:
        return tuple(adapter.provider for adapter in self.adapters)

    async def search(
        self, query: str, *, options: SearchOptions | None = None
    ) -> tuple[SearchHit, ...]:
        async def noop(_provider: str):
            return None

        _, hits = await self.search_with_egress(query, noop, options=options)
        return hits

    async def search_with_egress(
        self,
        query: str,
        check_egress: Callable[[str], Awaitable[None]],
        *,
        options: SearchOptions | None = None,
    ) -> tuple[str, tuple[SearchHit, ...]]:
        last_error: ResearchError | None = None
        empty_provider: str | None = None
        for adapter in self.adapters:
            # Always run server egress check for this exact provider before any network call.
            # DomainError (FORBIDDEN_SCOPE / CANCELLED_RUN) propagates immediately.
            await check_egress(adapter.provider)
            try:
                hits = (
                    await adapter.search(query, options=options)
                    if options is not None and _supports_options(adapter.search)
                    else await adapter.search(query)
                )
            except DomainError:
                raise
            except ResearchError as exc:
                last_error = exc
                continue
            if hits:
                return adapter.provider, hits
            if empty_provider is None:
                empty_provider = adapter.provider
        if empty_provider is not None:
            return empty_provider, ()
        assert last_error is not None
        raise last_error
