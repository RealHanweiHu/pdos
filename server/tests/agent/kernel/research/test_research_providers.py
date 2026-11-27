"""Offline tests for Tavily + Firecrawl -> SearXNG fallback chain and KMS binding (D62)."""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.model_configuration.host import TenantRuntime
from pdos_next.agent.research import (
    FallbackSearchAdapter,
    FirecrawlPageReader,
    FirecrawlSearchAdapter,
    HostRateLimiter,
    HTTPResponse,
    ParsedDocument,
    ResearchError,
    ResearchService,
    SearchHit,
    TavilySearchAdapter,
)
from pdos_next.errors import DomainError
from tests.agent.model_configuration.test_host_runtime import document, write_config


def run(awaitable):
    return asyncio.run(awaitable)


def scope():
    return RunScope(*(uuid4() for _ in range(6)))


async def public_dns(_host):
    return ("8.8.8.8",)


class Egress:
    def __init__(self, *, reject_provider=None):
        self.calls, self.reject_provider = [], reject_provider

    async def __call__(self, bound, provider, categories, text):
        self.calls.append((provider, text))
        if self.reject_provider and provider == self.reject_provider:
            raise DomainError("FORBIDDEN_SCOPE", f"出站拒绝 {provider}")


class DirectTransport:
    def __init__(self, routes=None):
        self.routes, self.requests = routes or {}, []

    async def request(self, url, address, limits):
        self.requests.append((url, address))
        return self.routes.get(
            url,
            HTTPResponse(
                200,
                (("content-type", "text/html"),),
                b"<title>Direct Pump</title><p>Direct fallback body 120 psi.</p>",
            ),
        )


def test_tavily_search_uses_kms_secret_not_env_and_redacts_errors(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "env-key-must-never-be-used")
    seen_headers = []

    def handler(request: httpx.Request):
        seen_headers.append(dict(request.headers))
        body = json.loads(request.content)
        assert body["query"] == "portable tire inflator"
        assert body["include_raw_content"] is False
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://maker.example/p1",
                        "title": "Maker P1",
                        "content": "150 psi cordless pump",
                    }
                ]
            },
        )

    adapter = TavilySearchAdapter(
        lambda: SecretStr("kms-tavily-synthetic-secret"),
        transport=httpx.MockTransport(handler),
    )
    hits = run(adapter.search("portable tire inflator"))
    assert hits == (
        SearchHit("https://maker.example/p1", "Maker P1", "150 psi cordless pump", "tavily"),
    )
    assert seen_headers[0]["authorization"] == "Bearer kms-tavily-synthetic-secret"
    assert "env-key-must-never-be-used" not in seen_headers[0]["authorization"]

    # Auth failure never leaks the secret value.
    failing = TavilySearchAdapter(
        lambda: SecretStr("kms-tavily-synthetic-secret"),
        transport=httpx.MockTransport(lambda _req: httpx.Response(401, text="bad key")),
    )
    with pytest.raises(ResearchError) as exc:
        run(failing.search("portable tire inflator"))
    assert exc.value.reason == "search_auth_error"
    assert "kms-tavily-synthetic-secret" not in str(exc.value)


def test_fallback_search_moves_from_tavily_to_searxng_and_checks_egress_per_backend():
    tavily = TavilySearchAdapter(
        lambda: SecretStr("kms-key"),
        transport=httpx.MockTransport(lambda _req: httpx.Response(429, text="rate limited")),
    )

    class SearxStub:
        provider = "searxng"

        async def search(self, _query):
            return (SearchHit("https://fallback.example/spec", "Spec", "from searx", "searxng"),)

    egress = Egress()
    svc = ResearchService(
        FallbackSearchAdapter((tavily, SearxStub())),
        egress=egress,
        transport=DirectTransport(),
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
    )
    hits = run(svc.search(scope(), "brushless motor spec"))
    assert hits == (
        SearchHit("https://fallback.example/spec", "Spec", "from searx", "searxng"),
    )
    assert egress.calls == [
        ("tavily", "brushless motor spec"),
        ("searxng", "brushless motor spec"),
    ]


def test_fallback_search_never_bypasses_egress_policy_refusal():
    called_fallback = []

    class SearxStub:
        provider = "searxng"

        async def search(self, _query):
            called_fallback.append(True)
            return (SearchHit("https://fallback.example/spec", "Spec", "from searx", "searxng"),)

    tavily = TavilySearchAdapter(
        lambda: SecretStr("kms-key"),
        transport=httpx.MockTransport(lambda _req: pytest.fail("must not call HTTP on refusal")),
    )
    egress = Egress(reject_provider="tavily")
    svc = ResearchService(
        FallbackSearchAdapter((tavily, SearxStub())),
        egress=egress,
        transport=DirectTransport(),
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
    )
    with pytest.raises(DomainError) as exc:
        run(svc.search(scope(), "secret client query"))
    assert exc.value.code == "FORBIDDEN_SCOPE"
    assert egress.calls == [("tavily", "secret client query")]
    assert called_fallback == []


def test_firecrawl_search_parses_v2_web_results():
    def handler(request: httpx.Request):
        assert request.url.path == "/v2/search"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "web": [
                        {
                            "url": "https://pump.example/datasheet",
                            "title": "Datasheet",
                            "description": "12V inflator",
                        }
                    ]
                },
            },
        )

    adapter = FirecrawlSearchAdapter(
        lambda: SecretStr("kms-fc-key"),
        transport=httpx.MockTransport(handler),
    )
    hits = run(adapter.search("12V inflator"))
    assert hits == (
        SearchHit("https://pump.example/datasheet", "Datasheet", "12V inflator", "firecrawl"),
    )


def test_firecrawl_read_succeeds_and_falls_back_to_direct_on_redirect_or_failure():
    bound = scope().child("research")
    target = "https://maker.example/specs"

    # 1) Firecrawl succeeds with matching sourceURL/url -> direct transport not touched.
    direct = DirectTransport()

    def ok_handler(request: httpx.Request):
        assert request.url.path == "/v2/scrape"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "html": "<title>FC Pump</title><p>Rendered JS spec: 150 psi.</p>",
                    "metadata": {
                        "sourceURL": target,
                        "url": target,
                        "statusCode": 200,
                    },
                },
            },
        )

    egress = Egress()
    svc = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k")),
        egress=egress,
        transport=direct,
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
        page_reader=FirecrawlPageReader(
            lambda: SecretStr("kms-fc-key"),
            transport=httpx.MockTransport(ok_handler),
        ),
    )
    svc.register_user_message(bound, target)
    page = run(svc.read(bound, target))
    assert page.snapshot.provider == "firecrawl"
    assert "150 psi" in page.markdown
    assert direct.requests == []
    assert egress.calls == [("public-web:maker.example", target), ("firecrawl", target)]

    # 2) Firecrawl reports a redirected final URL -> falls back to direct pinned GET.
    direct2 = DirectTransport()

    def redirect_handler(_request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "html": "<title>Other</title><p>Redirected</p>",
                    "metadata": {
                        "sourceURL": target,
                        "url": "https://other.example/redirected",
                        "statusCode": 200,
                    },
                },
            },
        )

    svc2 = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k")),
        egress=Egress(),
        transport=direct2,
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
        page_reader=FirecrawlPageReader(
            lambda: SecretStr("kms-fc-key"),
            transport=httpx.MockTransport(redirect_handler),
        ),
    )
    bound2 = scope().child("research")
    svc2.register_user_message(bound2, target)
    page2 = run(svc2.read(bound2, target))
    assert page2.snapshot.provider == "public-web:maker.example"
    assert "Direct fallback body 120 psi." in page2.markdown
    assert len(direct2.requests) == 1

    # 3) Firecrawl egress refusal propagates and NEVER falls back to direct GET.
    direct3 = DirectTransport()
    svc3 = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k")),
        egress=Egress(reject_provider="firecrawl"),
        transport=direct3,
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
        page_reader=FirecrawlPageReader(
            lambda: SecretStr("kms-fc-key"),
            transport=httpx.MockTransport(lambda _req: pytest.fail("must not call HTTP")),
        ),
    )
    bound3 = scope().child("research")
    svc3.register_user_message(bound3, target)
    with pytest.raises(DomainError) as exc:
        run(svc3.read(bound3, target))
    assert exc.value.code == "FORBIDDEN_SCOPE"
    assert direct3.requests == []


def test_pdf_url_bypasses_firecrawl_and_uses_isolated_pdf_parser():
    pdf_url = "https://maker.example/manual.pdf"
    direct = DirectTransport(
        {
            pdf_url: HTTPResponse(
                200,
                (("content-type", "application/pdf"),),
                b"%PDF-1.4\nfake",
            )
        }
    )
    parsed = []

    async def fake_pdf_parser(_scope, _body, url):
        parsed.append(url)
        return ParsedDocument("Manual", "Parsed PDF content", "ok")

    svc = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k")),
        egress=Egress(),
        transport=direct,
        resolver=public_dns,
        pdf_parser=fake_pdf_parser,
        rate_limiter=HostRateLimiter(interval=0),
        page_reader=FirecrawlPageReader(
            lambda: SecretStr("kms-fc-key"),
            transport=httpx.MockTransport(lambda _req: pytest.fail("PDF must bypass Firecrawl")),
        ),
    )
    bound = scope().child("research")
    svc.register_user_message(bound, pdf_url)
    page = run(svc.read(bound, pdf_url))
    assert parsed == [pdf_url]
    assert page.markdown == "Parsed PDF content"


def test_host_configuration_composes_tavily_firecrawl_searxng_and_checks_kms_region(
    tmp_path, monkeypatch
):
    value = document(uuid4())
    value["research"] = {
        "artifact_root": str(tmp_path / "research"),
        "search_endpoint": "http://127.0.0.1:8888/search",
        "search_provider": "searxng",
        "tavily": {
            "provider": "tavily",
            "secret_arn": "acs:kms:cn-hangzhou:123456:secret/tavily-key",
        },
        "firecrawl": {
            "provider": "firecrawl",
            "secret_arn": "acs:kms:cn-hangzhou:123456:secret/firecrawl-key",
            "use_for_search": True,
            "use_for_read": True,
        },
    }
    path = write_config(tmp_path / "host.json", value)
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    owner = Bootstrap(SimpleNamespace())
    svc = owner.ports.research_service
    assert isinstance(svc.search_adapter, FallbackSearchAdapter)
    assert svc.search_adapter.providers == ("tavily", "firecrawl", "searxng")
    assert isinstance(svc.page_reader, FirecrawlPageReader)

    # KMS region mismatch must be rejected.
    bad = json.loads(json.dumps(value))
    bad["research"]["tavily"]["secret_arn"] = "acs:kms:cn-shanghai:123456:secret/tavily-key"
    bad_host = TenantRuntime(write_config(tmp_path / "bad.json", bad))
    with pytest.raises(DomainError) as exc:
        bad_host.configuration()
    assert exc.value.code == "SOURCE_UNAVAILABLE"

    # Non-HTTPS endpoint must be rejected.
    bad_url = json.loads(json.dumps(value))
    bad_url["research"]["tavily"]["endpoint"] = "http://api.tavily.com/search"
    with pytest.raises(DomainError):
        TenantRuntime(write_config(tmp_path / "bad-url.json", bad_url)).configuration()


def test_fallback_search_receipt_provider_matches_hits_and_restores_cleanly(tmp_path):
    from pdos_next.agent.research.tools import ResearchToolHost
    from pdos_next.agent.subtasks.research_adapter import ResearchArtifacts, ResearchReadAdapter

    tavily = TavilySearchAdapter(
        lambda: SecretStr("kms-key"),
        transport=httpx.MockTransport(lambda _req: httpx.Response(429, text="rate limited")),
    )

    class SearxStub:
        provider = "searxng-local"

        async def search(self, _query):
            return (
                SearchHit(
                    "https://fallback.example/spec",
                    "Spec",
                    "from searx",
                    "searxng-local",
                ),
            )

    svc = ResearchService(
        FallbackSearchAdapter((tavily, SearxStub())),
        egress=Egress(),
        transport=DirectTransport(),
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
    )
    artifacts = ResearchArtifacts(tmp_path / "artifacts", current=lambda _scope: None)
    adapter = ResearchReadAdapter(
        ResearchToolHost(svc, researcher=lambda *_: (), parameter_versions=lambda *_: ()),
        artifacts,
        user_messages=lambda _scope: (),
    )
    bound = scope()
    receipt = adapter(bound, {"query": "air pump spec"}, name="research.search")
    assert receipt["provider"] == "searxng-local"
    assert receipt["hits"][0]["provider"] == "searxng-local"
    restored = adapter.restore_search(bound, {"query": "air pump spec"}, receipt)
    assert restored == receipt


def test_firecrawl_native_markdown_and_same_site_normalization_succeed():
    bound = scope().child("research")
    target = "https://maker.example/specs"
    direct = DirectTransport()
    seen_payloads = []

    def handler(request: httpx.Request):
        seen_payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": "| Spec | Value |\n| --- | --- |\n| Max Pressure | 150 PSI |",
                    "metadata": {
                        "title": "Maker Specs",
                        "sourceURL": target,
                        "url": "https://www.maker.example/specs/",
                        "statusCode": 200,
                    },
                },
            },
        )

    svc = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k")),
        egress=Egress(),
        transport=direct,
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
        page_reader=FirecrawlPageReader(
            lambda: SecretStr("kms-fc-key"),
            transport=httpx.MockTransport(handler),
        ),
    )
    svc.register_user_message(bound, target)
    page = run(svc.read(bound, target))
    assert seen_payloads[0]["formats"] == ["markdown"]
    assert page.snapshot.provider == "firecrawl"
    assert page.snapshot.final_url == "https://www.maker.example/specs/"
    assert "| Max Pressure | 150 PSI |" in page.markdown
    assert direct.requests == []


def test_search_options_forward_to_tavily_and_check_egress_for_include_domains():
    from pdos_next.agent.research.tools import SearchInput

    seen = []

    def handler(request: httpx.Request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://rtings.com/pump",
                        "title": "RTINGS",
                        "content": "Measured 145 PSI",
                    }
                ]
            },
        )

    parsed = SearchInput(
        query="portable tire inflator review",
        time_range="year",
        include_domains=["RTINGS.com"],
        exclude_domains=["spam.example"],
        search_depth="advanced",
        max_results=5,
    )
    egress = Egress()
    svc = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k"), transport=httpx.MockTransport(handler)),
        egress=egress,
        transport=DirectTransport(),
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
    )
    hits = run(svc.search(scope(), parsed.query, options=parsed.options()))
    assert len(hits) == 1
    assert seen[0]["time_range"] == "year"
    assert seen[0]["include_domains"] == ["rtings.com"]
    assert seen[0]["exclude_domains"] == ["spam.example"]
    assert seen[0]["search_depth"] == "advanced"
    assert seen[0]["max_results"] == 5
    assert "rtings.com" in egress.calls[0][1]

    with pytest.raises(ValueError):
        SearchInput(query="test", include_domains=["127.0.0.1"])
    with pytest.raises(ValueError):
        SearchInput(query="test", include_domains=["https://rtings.com/path"])


def test_fanout_admits_only_observed_seed_urls_and_supports_non_spec_task_kinds():
    from pdos_next.agent.research.types import ResearchTask

    observed_url = "https://eur-lex.example/red-2014-53"
    fabricated_url = "https://unobserved.example/secret"
    direct = DirectTransport(
        {
            observed_url: HTTPResponse(
                200,
                (("content-type", "text/html"),),
                b"<title>EU RED</title><p>Radio Equipment Directive 2014/53/EU applies to BLE.</p>",
            )
        }
    )
    svc = ResearchService(
        TavilySearchAdapter(lambda: SecretStr("k")),
        egress=Egress(),
        transport=direct,
        resolver=public_dns,
        rate_limiter=HostRateLimiter(interval=0),
    )
    bound = scope()
    svc.register_observed_urls(bound, [observed_url])

    seen_seeds = []
    unobserved_rejected = []

    async def researcher(task, child):
        seen_seeds.append(task.seed_urls)
        # Verify the unobserved URL was NOT admitted into child's allowlist.
        try:
            await svc.read(child._scope, fabricated_url)
        except DomainError as exc:
            unobserved_rejected.append(exc.code)
        page = await child.read(task.seed_urls[0])
        return [
            {
                "free_key": "eu_red_directive",
                "value": "RED 2014/53/EU applies to BLE",
                "quote": "Radio Equipment Directive 2014/53/EU applies to BLE.",
                "snapshot_id": page.snapshot.id,
                "locator": page.locator,
            }
        ]

    result = run(
        svc.fanout(
            bound,
            [
                ResearchTask(
                    "eu_reg",
                    "Check EU BLE regulation",
                    task_kind="regulation",
                    seed_urls=(observed_url, fabricated_url),
                )
            ],
            researcher,
        )
    )
    assert seen_seeds == [(observed_url,)]
    assert unobserved_rejected == ["FORBIDDEN_SCOPE"]
    assert result.status == "completed"
    assert result.ledger[0].status == "ok"
    assert result.ledger[0].brand is None and result.ledger[0].model is None


def test_host_configuration_accepts_research_isolation_in_subtask_models(tmp_path):
    tenant = uuid4()
    doc = document(tenant)
    doc["subtask_models"] = [
        {
            "tenant_id": str(tenant),
            "isolation": "research",
            "main_digest": "a" * 64,
            "configuration_id": str(uuid4()),
            "candidate_digest": "b" * 64,
            "prompt_digest": "c" * 64,
            "tool_definitions_digest": "d" * 64,
            "output_schema_digest": "e" * 64,
            "evaluation_ref": "docs/evaluations/synthetic-research-fast",
            "scores": {"case-1": [0.8, 0.9]},
        }
    ]
    cfg = TenantRuntime(write_config(tmp_path / "host-research-tier.json", doc)).configuration()
    assert cfg.subtask_models[0].isolation == "research"
