"""P224: On-demand Qwen reranker, default enterprise query port, and Evidence Gate tests."""

from __future__ import annotations

import json
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pdos_agent_runtime.graph import registered_graph_context
from pydantic import SecretStr, ValidationError

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap, RuntimePorts
from pdos_next.agent.enterprise_search import evidence_gate
from pdos_next.agent.enterprise_search.embedding_rerank import (
    OpenAIRerankClient,
    RerankConfiguration,
    RerankService,
    configured_reranker,
)
from pdos_next.agent.model_configuration.host import HostConfiguration, TenantRuntime
from pdos_next.errors import DomainError
from pdos_next.ops.tracing import TraceRecorder, capture_traces
from tests.agent.model_configuration.test_host_runtime import document, write_config


def _rerank_config(**overrides) -> RerankConfiguration:
    base = {
        "enabled": True,
        "provider": "dashscope.aliyuncs.com",
        "base_url": "https://dashscope.aliyuncs.com/compatible-api/v1",
        "model": "qwen3.7-text-rerank",
        "secret_arn": "acs:kms:local:0:secret/pdos-dashscope-api-key",
        "top_n": 10,
        "timeout_seconds": 10.0,
        "max_doc_chars": 2000,
        "input_per_million_usd": Decimal("0.075"),
    }
    base.update(overrides)
    return RerankConfiguration.model_validate(base)


def test_rerank_config_validation_and_kms_region_match():
    cfg = _rerank_config()
    assert cfg.base_url == "https://dashscope.aliyuncs.com/compatible-api/v1"
    assert cfg.secret_arns() == ("acs:kms:local:0:secret/pdos-dashscope-api-key",)

    with pytest.raises(ValidationError):
        _rerank_config(base_url="http://dashscope.aliyuncs.com/compatible-api/v1")
    with pytest.raises(ValidationError):
        _rerank_config(base_url="https://user:pass@dashscope.aliyuncs.com/v1")

    # HostConfiguration enforces KMS region match when rerank is present and remains optional.
    base_doc = document(uuid4())
    assert HostConfiguration.model_validate_json(json.dumps(base_doc)).rerank is None
    with pytest.raises(ValidationError):
        HostConfiguration.model_validate_json(
            json.dumps(
                {
                    **base_doc,
                    "rerank": _rerank_config(
                        secret_arn="acs:kms:ap-southeast-1:0:secret/wrong-region"
                    ).model_dump(mode="json"),
                }
            )
        )


def test_rerank_client_requires_graph_and_honors_egress_proxy():
    direct, proxied = [], []

    def make_transport(sink):
        def handle(request):
            sink.append(str(request.url))
            body = json.loads(request.content)
            assert body["model"] == "qwen3.7-text-rerank"
            return httpx.Response(
                200,
                headers={"x-request-id": "req_rr_1"},
                json={
                    "results": [
                        {"index": 1, "relevance_score": 0.91},
                        {"index": 0, "relevance_score": 0.22},
                    ],
                    "usage": {"prompt_tokens": 88, "total_tokens": 88},
                },
            )

        return httpx.MockTransport(handle)

    def proxy_transport(proxy):
        sink = []
        proxied.append((proxy, sink))
        return make_transport(sink)

    cfg = _rerank_config()
    client = OpenAIRerankClient(
        transport=make_transport(direct),
        egress_for=lambda url: "http://127.0.0.1:7897" if "dashscope" in url else None,
        proxy_transport=proxy_transport,
    )
    with pytest.raises(DomainError) as exc:
        client.rerank(cfg, "含水率", ("doc a", "doc b"), "synthetic-key")
    assert exc.value.code == "FORBIDDEN_SCOPE"

    with registered_graph_context("xiaopai"):
        res = client.rerank(cfg, "含水率", ("doc a", "doc b"), "synthetic-key")
    assert res.order == ((1, 0.91), (0, 0.22))
    assert res.input_tokens == 88 and res.request_id == "req_rr_1"
    assert [p for p, _ in proxied] == ["http://127.0.0.1:7897"]
    assert direct == []
    assert client.http._trust_env is False
    client.close()
    assert client._proxied == {}


def _fake_store():
    class FakeStore:
        @contextmanager
        def transaction(self, _scope, **_kwargs):
            yield SimpleNamespace(), SimpleNamespace()

    return FakeStore()


def _base_search_result(items):
    return {
        "items": items,
        "returned": len(items),
        "ranking_version": "enterprise-rrf/v1;k=60;exact-id-code-family-first",
        "query_trace": {"terms": ["料太湿"]},
        "coverage": {"status": "current"},
    }


def test_rerank_service_pins_exact_reorders_direct_and_records_otel(monkeypatch):
    cfg = _rerank_config()
    calls = []

    class FakeClient:
        def rerank(self, config, query, documents, api_key):
            calls.append((query, documents, api_key))
            from pdos_next.agent.enterprise_search.embedding_rerank import RerankResponse

            return RerankResponse(
                order=((1, 0.95), (0, 0.31)), input_tokens=120, request_id="rr_ok"
            )

    monkeypatch.setattr(
        "pdos_next.agent.enterprise_search.assistant_sources.current",
        lambda _session, prov, with_body=False: (
            {
                key: {"title": f"Title {row['source_id']}", "body": f"Body {row['source_id']}"}
                for key, row in prov.items()
            },
            {},
        ),
    )
    monkeypatch.setattr(
        "pdos_next.agent.enterprise_search.embedding_rerank.policy.egress",
        lambda *_args, **_kwargs: {"permitted": True},
    )

    items = [
        {"source_type": "artifact", "source_id": "exact-1", "channel": "exact_code", "rank": 1},
        {"source_type": "artifact", "source_id": "doc-a", "channel": "keyword", "rank": 2},
        {"source_type": "artifact", "source_id": "doc-b", "channel": "semantic", "rank": 3},
        {"source_type": "issue", "source_id": "rel-1", "channel": "relation", "rank": 4},
    ]
    service = RerankService(
        cfg,
        resolve_secret=lambda _arn: SecretStr("synthetic-rerank-key"),
        client=FakeClient(),
    )
    scope = SimpleNamespace(run_id=uuid4(), isolation="main")
    recorder = TraceRecorder()
    with capture_traces(recorder):
        out = service.apply(
            SimpleNamespace(),
            _fake_store(),
            scope,
            "料太湿",
            _base_search_result(items),
            source_guard=lambda _s: frozenset({"internal"}),
        )

    assert [r["source_id"] for r in out["items"]] == ["exact-1", "doc-b", "doc-a", "rel-1"]
    assert [r["rank"] for r in out["items"]] == [1, 2, 3, 4]
    assert out["rerank"]["status"] == "applied" and out["rerank"]["applied"] is True
    assert out["rerank"]["pinned_count"] == 1 and out["rerank"]["candidate_count"] == 2
    assert out["rerank"]["input_tokens"] == 120 and out["rerank"]["estimated_micro_usd"] == 9
    assert out["query_trace"]["rerank_applied"] is True
    assert out["ranking_version"].endswith("+qwen3.7-text-rerank")
    assert len(calls) == 1
    records = recorder.records()
    assert len(records) == 1
    assert records[0].attributes["pdos.span.kind"] == "rerank"
    assert records[0].attributes["pdos.outcome"] == "applied"


def test_rerank_service_skips_single_candidate_and_degrades_on_p26_or_error(monkeypatch):
    cfg = _rerank_config()
    invoked = []

    class FailingClient:
        def rerank(self, *_args):
            invoked.append(True)
            raise RuntimeError("boom")

    service = RerankService(
        cfg,
        resolve_secret=lambda _arn: SecretStr("synthetic-rerank-key"),
        client=FailingClient(),
    )
    scope = SimpleNamespace(run_id=uuid4(), isolation="main")

    # 1. Only exact match + 1 direct hit -> skip without any outbound IO.
    single = _base_search_result(
        [
            {"source_type": "artifact", "source_id": "exact-1", "channel": "exact_id", "rank": 1},
            {"source_type": "artifact", "source_id": "doc-a", "channel": "keyword", "rank": 2},
        ]
    )
    out = service.apply(
        SimpleNamespace(), _fake_store(), scope, "code", single, source_guard=lambda _s: frozenset()
    )
    assert out["rerank"]["status"] == "skipped_exact_or_single" and not invoked

    # 2. P26 denies category -> graceful degrade, zero outbound IO.
    monkeypatch.setattr(
        "pdos_next.agent.enterprise_search.assistant_sources.current",
        lambda _session, prov, with_body=False: (
            {key: {"title": "T", "body": "B"} for key in prov},
            {},
        ),
    )

    def deny_p26(*_args, **_kwargs):
        raise DomainError(
            "FORBIDDEN_SCOPE", "denied", detail={"reason_key": "provider_agreement_category"}
        )

    monkeypatch.setattr(
        "pdos_next.agent.enterprise_search.embedding_rerank.policy.egress", deny_p26
    )
    two = _base_search_result(
        [
            {"source_type": "artifact", "source_id": "doc-a", "channel": "keyword", "rank": 1},
            {"source_type": "artifact", "source_id": "doc-b", "channel": "keyword", "rank": 2},
        ]
    )
    denied = service.apply(
        SimpleNamespace(), _fake_store(), scope, "q", two, source_guard=lambda _s: frozenset()
    )
    assert denied["rerank"]["status"] == "egress_not_permitted" and not invoked
    assert [r["source_id"] for r in denied["items"]] == ["doc-a", "doc-b"]

    # 3. Provider error -> degrades cleanly back to original RRF ordering.
    monkeypatch.setattr(
        "pdos_next.agent.enterprise_search.embedding_rerank.policy.egress",
        lambda *_args, **_kwargs: {"permitted": True},
    )
    failed = service.apply(
        SimpleNamespace(), _fake_store(), scope, "q", two, source_guard=lambda _s: frozenset()
    )
    assert failed["rerank"]["status"] == "unavailable" and failed["rerank"]["applied"] is False
    assert [r["source_id"] for r in failed["items"]] == ["doc-a", "doc-b"]


def test_evidence_gate_bounds_followup_rounds_to_two():
    empty = {"items": [], "coverage": {"status": "current"}}
    r1 = evidence_gate.evaluate(empty, search_round=1)
    assert r1["sufficiency"] == "insufficient_retry_allowed"
    assert r1["remaining_additional_rounds"] == 2 and r1["max_additional_rounds"] == 2

    r2 = evidence_gate.evaluate(empty, search_round=2)
    assert r2["sufficiency"] == "insufficient_retry_allowed"
    assert r2["remaining_additional_rounds"] == 1

    r3 = evidence_gate.evaluate(empty, search_round=3)
    assert r3["sufficiency"] == "exhausted" and r3["remaining_additional_rounds"] == 0
    assert "未查到" in r3["guidance"]

    good = {
        "items": [
            {
                "source_type": "artifact",
                "source_id": "a",
                "channel": "semantic",
                "is_current": True,
                "read_basis_status": "current",
            },
            {
                "source_type": "artifact",
                "source_id": "b",
                "channel": "keyword",
                "is_current": False,
                "read_basis_status": "stale",
            },
        ],
        "coverage": {"status": "current"},
    }
    ok = evidence_gate.evaluate(good, search_round=1)
    assert ok["sufficiency"] == "sufficient"
    assert ok["current_hit_count"] == 1 and ok["stale_count"] == 1
    assert "时效边界" in ok["guidance"]


def test_bootstrap_wires_default_enterprise_query_embedding_and_reranker(tmp_path, monkeypatch):
    # Without secrets host, enterprise_query_embedding stays None.
    no_host = Bootstrap(SimpleNamespace(), ports=RuntimePorts())
    no_host.adapters()
    assert no_host._assistant_adapter.query_embedding is None
    assert no_host._assistant_adapter.reranker is None

    # With TenantRuntime host + rerank config, both query_embedding and reranker wire up.
    base = document(uuid4())
    region = base["kms"]["region"]
    path = write_config(
        tmp_path / "runtime.json",
        {
            **base,
            "rerank": _rerank_config(
                secret_arn=f"acs:kms:{region}:123:secret/pdos-dashscope-api-key"
            ).model_dump(mode="json"),
        },
    )
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    host = TenantRuntime(path)
    reranker = configured_reranker(host.configuration().rerank, host)
    assert reranker is not None and reranker.config.model == "qwen3.7-text-rerank"
    owner = Bootstrap(SimpleNamespace())
    owner.adapters()
    assert owner._assistant_adapter.query_embedding is not None
    assert owner._assistant_adapter.reranker is not None
    owner._assistant_adapter.reranker.client.close()
    owner._assistant_adapter.query_embedding.ports.backend.client.close()
