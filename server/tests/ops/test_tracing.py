"""P1-3a: Lightweight OpenTelemetry tracing, privacy allowlist, TTFT/cache/token summary."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pdos_agent_runtime.graph import registered_graph_context
from pydantic import SecretStr

from pdos_next.agent.governance import gateway as gateway_module
from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.types import ModelTurn
from pdos_next.errors import DomainError
from pdos_next.ops.tracing import (
    TRACE_PATH_ENV,
    ActivityTracing,
    TraceRecorder,
    capture_traces,
    sanitize_attributes,
    span,
    summarize_spans,
    timing_attributes,
    token_breakdown_attributes,
)
from pdos_next.providers.types import ProviderError, ProviderRoute, ProviderUsage
from tests.workflows import shutdown_fixture as fixture

BINARY = Path(__file__).resolve().parents[3] / ".local/tools/temporal"


def test_attribute_sanitizer_drops_secrets_and_free_text_while_keeping_telemetry():
    dirty = {
        "pdos.model": "MiniMax-M3",
        "pdos.ttft_ms": 412.56789,
        "pdos.tokens.segment.system": 1200,
        "pdos.tokens.share.system": 0.15,
        "pdos.tokens.segment.unknown_secret": 999,
        "api_key": "sk-secret-value",
        "authorization": "Bearer secret",
        "signed_url": "https://oss.example/signed?token=abc",
        "prompt": "Sensitive prompt text",
        "answer": "Private company spec 150 PSI",
        "payload": {"secret": True},
        "pdos.tokens.cache_hit_ratio": float("nan"),
    }
    clean = sanitize_attributes(dirty)
    assert clean == {
        "pdos.model": "MiniMax-M3",
        "pdos.ttft_ms": 412.5679,
        "pdos.tokens.segment.system": 1200,
        "pdos.tokens.share.system": 0.15,
    }


def test_token_breakdown_and_timing_compute_cache_hit_ratio_and_segment_shares():
    budget = {
        "estimated_total": 10000,
        "fixed_admission_tokens": 6000,
        "focus": 64000,
        "input_estimate_error_ratio": 0.05,
        "segments": {
            "system": 2000,
            "tools": 3000,
            "skills": 1000,
            "envelope": 1500,
            "history": 500,
            "loop": 2000,
        },
    }
    usage = ProviderUsage(
        input_tokens=10000,
        output_tokens=500,
        cache_read_tokens=8500,
        cache_creation_tokens=500,
    )
    attrs = token_breakdown_attributes(budget, usage)
    assert attrs["pdos.tokens.cache_hit_ratio"] == 0.85
    assert attrs["pdos.tokens.share.system"] == 0.2
    assert attrs["pdos.tokens.share.tools"] == 0.3
    assert attrs["pdos.tokens.share.loop"] == 0.2
    assert attrs["pdos.tokens.fixed_admission"] == 6000

    timing = timing_attributes({
        "streamed": True,
        "headers_ms": 180.4,
        "first_output_ms": 420.2,
        "total_ms": 1950.0,
    })
    assert timing == {
        "pdos.streamed": True,
        "pdos.headers_ms": 180.4,
        "pdos.ttft_ms": 420.2,
        "pdos.provider_total_ms": 1950.0,
    }


def test_nested_spans_export_jsonl_and_summarize_ttft_cache_and_failures(tmp_path, monkeypatch):
    jsonl = tmp_path / "traces.jsonl"
    monkeypatch.setenv(TRACE_PATH_ENV, str(jsonl))
    with capture_traces() as recorder:
        with span("pdos.temporal.activity", {
            "pdos.workflow.type": "AgentRunWorkflow",
            "pdos.activity.type": "model_turn",
        }):
            with span("pdos.gateway.turn", {
                "pdos.isolation": "main",
                "pdos.model": "MiniMax-M3",
                "pdos.replayed": False,
                "pdos.ttft_ms": 350.0,
                "pdos.tokens.input": 10000,
                "pdos.tokens.output": 400,
                "pdos.tokens.cache_read": 9000,
                "pdos.tokens.share.system": 0.2,
                "pdos.tokens.share.tools": 0.5,
            }):
                pass
            with span("pdos.gateway.turn", {
                "pdos.isolation": "main",
                "pdos.model": "MiniMax-M3",
                "pdos.replayed": False,
                "pdos.ttft_ms": 950.0,
                "pdos.tokens.input": 20000,
                "pdos.tokens.output": 600,
                "pdos.tokens.cache_read": 15000,
                "pdos.tokens.share.system": 0.1,
                "pdos.tokens.share.tools": 0.3,
            }):
                pass
            with span("pdos.gateway.turn", {"pdos.replayed": False}) as failed:
                failed.set_error(
                    "MODEL_PROVIDER_RATE_LIMITED",
                    provider_reason="PROVIDER_RATE_LIMITED",
                )
            with span(
                "pdos.tool.call",
                {"pdos.tool": "assistant.search", "pdos.replayed": False},
            ) as tool_err:
                tool_err.set_error("SOURCE_UNAVAILABLE")

    records = recorder.records()
    assert len(records) == 5
    parent = records[-1]
    assert parent.name == "pdos.temporal.activity"
    children = [r for r in records if r.name != "pdos.temporal.activity"]
    assert all(child.trace_id == parent.trace_id for child in children)
    assert all(child.parent_span_id == parent.span_id for child in children)

    lines = [json.loads(line) for line in jsonl.read_text().splitlines()]
    assert len(lines) == 5

    summary = summarize_spans(lines)
    assert summary["gateway"]["turns"] == 3
    assert summary["gateway"]["ttft_ms"]["p50"] == 350.0
    assert summary["gateway"]["ttft_ms"]["p95"] == 950.0
    assert summary["gateway"]["prompt_cache"]["hit_ratio"] == 0.8
    assert summary["gateway"]["mean_segment_shares"]["system"] == 0.15
    assert summary["gateway"]["failures_by_reason"] == {"PROVIDER_RATE_LIMITED": 1}
    assert summary["tools"]["failures_by_tool"] == {"assistant.search:SOURCE_UNAVAILABLE": 1}
    assert summary["temporal_activities"]["by_workflow"] == {"AgentRunWorkflow": 1}


class _FakeStore:
    def __init__(self):
        self.run = SimpleNamespace(versions={}, data_categories=[])
        self.saved_by_key = {}
        self.events = []

    @contextmanager
    def transaction(self, scope, lock=False):
        yield object(), self.run

    def current(self, scope):
        return self.run

    def emit(self, scope, event):
        self.events.append(event)

    def claim(self, scope, call_key, tool, request, **kwargs):
        if call_key in self.saved_by_key:
            return self.saved_by_key[call_key]
        call_id = uuid4()
        self.last_call_id = call_id
        self.last_key = call_key
        return call_id, None

    def settle(self, scope, call_id, *, result, **kwargs):
        self.saved_by_key[self.last_key] = (call_id, result)

    def release_call(self, scope, call_id, **kwargs):
        pass


class _FakeClient:
    def __init__(self, outcome):
        self.outcome = outcome

    def turn(self, route, **kwargs):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def close(self):
        pass


@dataclass(frozen=True)
class _FakeDecision:
    provider: str
    data_categories: tuple[str, ...]
    prompt_cache_allowed: bool


def _gateway_fixture(monkeypatch, client):
    from pdos_next.agent.domain_bindings import proposal_context
    from pdos_next.domain.automations import runtime as automation_runtime

    monkeypatch.setattr(automation_runtime, "guard_tool", lambda *a, **k: None)
    monkeypatch.setattr(proposal_context, "check", lambda *a, **k: None)
    monkeypatch.setattr(
        gateway_module,
        "egress",
        lambda *a, **k: _FakeDecision(
            provider="synthetic-provider",
            data_categories=("business",),
            prompt_cache_allowed=True,
        ),
    )
    route = ProviderRoute(
        protocol="openai-compatible",
        base_url="https://api.example.com/v1",
        model="synthetic-model",
        api_key=SecretStr("sk-never-logged-in-span"),
        version="synthetic-v1",
        context_window_tokens=64000,
    )
    store = _FakeStore()
    gw = AgentGateway(
        store,
        route_for=lambda scope: route,
        provider_for=lambda scope, r: "synthetic-provider",
        cost_required=False,
        client=client,
    )
    scope = SimpleNamespace(
        run_id=uuid4(),
        tenant_id=uuid4(),
        category_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        isolation="main",
        cancel_epoch=0,
        daily_reply=False,
    )
    return gw, scope


def test_gateway_turn_emits_live_replay_and_error_spans_without_leaking_secrets(monkeypatch):
    turn_result = ModelTurn(
        text="结论：已核对完成。",
        calls=(),
        usage=ProviderUsage(input_tokens=12000, output_tokens=300, cache_read_tokens=9600),
        request_id="req-1",
        timing={"streamed": True, "headers_ms": 120.0, "first_output_ms": 280.5, "total_ms": 980.0},
    )
    gw, scope = _gateway_fixture(monkeypatch, _FakeClient(turn_result))
    messages = [{"role": "user", "content": json.dumps({"goal": "查气密标准", "context": {}})}]
    with capture_traces() as recorder:
        with registered_graph_context("xiaopai"):
            gw.turn(scope, system="System prefix", messages=messages, tools=[], output_schema=None)
            gw.turn(scope, system="System prefix", messages=messages, tools=[], output_schema=None)

    spans = [r for r in recorder.records() if r.name == "pdos.gateway.turn"]
    assert len(spans) == 2
    live, replayed = spans
    assert live.status == "ok" and live.attributes["pdos.replayed"] is False
    assert live.attributes["pdos.ttft_ms"] == 280.5
    assert live.attributes["pdos.tokens.cache_hit_ratio"] == 0.8
    assert live.attributes["pdos.tokens.input"] == 12000
    assert "pdos.tokens.share.system" in live.attributes
    assert replayed.attributes["pdos.replayed"] is True
    assert "sk-never-logged-in-span" not in json.dumps([r.to_dict() for r in spans])

    gw_err, scope_err = _gateway_fixture(
        monkeypatch,
        _FakeClient(ProviderError("PROVIDER_RATE_LIMITED", cause="http_429")),
    )
    with capture_traces() as err_recorder:
        with registered_graph_context("xiaopai"):
            with pytest.raises(DomainError) as caught:
                gw_err.turn(
                    scope_err,
                    system="System prefix",
                    messages=messages,
                    tools=[],
                    output_schema=None,
                )
    assert caught.value.code == "RATE_LIMITED"
    assert caught.value.reason == "MODEL_PROVIDER_RATE_LIMITED"
    err_span = err_recorder.records()[-1]
    assert err_span.status == "error"
    assert err_span.attributes["pdos.error_code"] == "RATE_LIMITED"
    assert err_span.attributes["pdos.provider_reason"] == "PROVIDER_RATE_LIMITED"
    assert err_span.attributes["pdos.provider_cause"] == "http_429"


@pytest.mark.skipif(not BINARY.is_file(), reason="local Temporal binary missing")
def test_activity_tracing_interceptor_traces_real_temporal_activities():
    from temporalio.client import WorkflowFailureError
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker

    recorder = TraceRecorder()

    async def scenario():
        environment = await WorkflowEnvironment.start_local(dev_server_existing_path=str(BINARY))
        try:
            queue = "tracing-" + str(uuid4())
            with capture_traces(recorder):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    async with Worker(
                        environment.client,
                        task_queue=queue,
                        workflows=[fixture.RunOne],
                        activities=fixture.ACTIVITIES,
                        activity_executor=executor,
                        max_concurrent_activities=2,
                        graceful_shutdown_timeout=timedelta(seconds=5),
                        interceptors=[ActivityTracing()],
                    ):
                        for name in ("shutdown_fixture_cooperative", "shutdown_fixture_fail"):
                            try:
                                await environment.client.execute_workflow(
                                    fixture.RunOne.run,
                                    args=[name, 0.05],
                                    id=f"{name}-{uuid4()}",
                                    task_queue=queue,
                                )
                            except WorkflowFailureError:
                                pass
        finally:
            await environment.shutdown()

    asyncio.run(scenario())
    spans = [r for r in recorder.records() if r.name == "pdos.temporal.activity"]
    assert len(spans) == 2
    by_outcome = {r.attributes["pdos.outcome"]: r for r in spans}
    assert set(by_outcome) == {"completed", "failed"}
    ok_attrs = by_outcome["completed"].attributes
    assert ok_attrs["pdos.workflow.type"] == "ShutdownFixture"
    assert ok_attrs["pdos.activity.type"] == "shutdown_fixture_cooperative"
    assert by_outcome["failed"].status == "error"
    assert by_outcome["failed"].attributes["pdos.error_type"] == "ApplicationError"
