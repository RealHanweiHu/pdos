"""Lightweight OpenTelemetry tracing and structured span export for 小Pai (P1-3a).

Uses the standard ``opentelemetry.trace`` API so any configured OTel SDK / OTLP
exporter receives parent-child spans automatically, while also supporting a zero-dep
in-process recorder and opt-in JSONL sink (``PDOS_OTEL_TRACE_PATH``) for local
diagnostics and evaluation harnesses.

Privacy & safety invariants (AGENTS.md P100, D213, D349):
- Strict attribute allowlist: secrets, credentials, bearer tokens, signed URLs, raw
  prompts, messages, answers, and tool payloads are dropped even if passed by a caller.
- Temporal tracing intercepts Activities only (never inside deterministic workflow
  replay) and records ``workflow_type`` / ``activity_type`` metadata from
  ``temporalio.activity.info()``.
- Prometheus ``/ops/metrics`` labels remain untouched (low-cardinality D213/D349).
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import math
import os
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from temporalio import activity as temporal_activity
from temporalio.exceptions import CancelledError
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor

TRACER_NAME = "pdos_next.agent"
TRACE_PATH_ENV = "PDOS_OTEL_TRACE_PATH"
MAX_STRING_LEN = 128

SEGMENT_KEYS = frozenset({"system", "tools", "skills", "envelope", "history", "loop"})

ALLOWED_ATTRIBUTES = frozenset({
    "pdos.span.kind",
    "pdos.run_id",
    "pdos.call_id",
    "pdos.isolation",
    "pdos.model",
    "pdos.model_version",
    "pdos.protocol",
    "pdos.prompt_version",
    "pdos.tool",
    "pdos.outcome",
    "pdos.replayed",
    "pdos.resend_attempt",
    "pdos.error_code",
    "pdos.error_type",
    "pdos.provider_reason",
    "pdos.provider_cause",
    "pdos.unknown_outcome",
    "pdos.streamed",
    "pdos.headers_ms",
    "pdos.ttft_ms",
    "pdos.provider_total_ms",
    "pdos.tokens.input",
    "pdos.tokens.output",
    "pdos.tokens.cache_read",
    "pdos.tokens.cache_creation",
    "pdos.tokens.cache_hit_ratio",
    "pdos.tokens.charged",
    "pdos.tokens.estimated_total",
    "pdos.tokens.fixed_admission",
    "pdos.tokens.focus",
    "pdos.tokens.estimate_error_ratio",
    "pdos.skills.count",
    "pdos.tools.disclosed_count",
    "pdos.activity.type",
    "pdos.workflow.type",
    "pdos.attempt",
})

ALLOWED_SEGMENT_PREFIXES = ("pdos.tokens.segment.", "pdos.tokens.share.")

_ACTIVE_RECORDER: contextvars.ContextVar[TraceRecorder | None] = contextvars.ContextVar(
    "pdos_trace_recorder", default=None,
)
_CURRENT_SPAN_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pdos_current_span_id", default=None,
)
_CURRENT_TRACE_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pdos_current_trace_id", default=None,
)
_FILE_LOCK = threading.Lock()


def _is_allowed_key(key: str) -> bool:
    if key in ALLOWED_ATTRIBUTES:
        return True
    for prefix in ALLOWED_SEGMENT_PREFIXES:
        if key.startswith(prefix) and key[len(prefix):] in SEGMENT_KEYS:
            return True
    return False


def _sanitize_value(value: Any) -> bool | int | float | str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 4)
    text = str(value).strip()
    if not text:
        return None
    if len(text) > MAX_STRING_LEN:
        return text[:MAX_STRING_LEN]
    return text


def sanitize_attributes(attributes: dict[str, Any] | None) -> dict[str, bool | int | float | str]:
    """Keep only allowlisted, bounded scalar telemetry attributes."""
    if not attributes:
        return {}
    clean: dict[str, bool | int | float | str] = {}
    for key, raw in attributes.items():
        if not isinstance(key, str) or not _is_allowed_key(key):
            continue
        value = _sanitize_value(raw)
        if value is not None:
            clean[key] = value
    return clean


@dataclass(frozen=True)
class TraceRecord:
    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    started_at: str
    duration_ms: float
    status: str
    attributes: dict[str, bool | int | float | str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "attributes": dict(self.attributes),
        }


class TraceRecorder:
    """Thread-safe in-memory span collector for tests, evals and local inspection."""

    def __init__(self, *, max_records: int = 10_000):
        self._lock = threading.Lock()
        self._records: list[TraceRecord] = []
        self._max_records = max_records

    def record(self, item: TraceRecord) -> None:
        with self._lock:
            if len(self._records) >= self._max_records:
                self._records.pop(0)
            self._records.append(item)

    def records(self) -> list[TraceRecord]:
        with self._lock:
            return list(self._records)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    def summarize(self) -> dict[str, Any]:
        return summarize_spans(self.records())


@contextmanager
def capture_traces(recorder: TraceRecorder | None = None):
    """Capture spans emitted in this execution context into ``recorder``."""
    target = recorder if recorder is not None else TraceRecorder()
    token = _ACTIVE_RECORDER.set(target)
    try:
        yield target
    finally:
        _ACTIVE_RECORDER.reset(token)


class SpanHandle:
    """Mutable handle exposed inside ``with span(...):`` blocks."""

    def __init__(self, otel_span: Any, attributes: dict[str, bool | int | float | str]):
        self._otel_span = otel_span
        self.attributes = dict(attributes)
        self.status = "ok"

    def set_attribute(self, key: str, value: Any) -> None:
        clean = sanitize_attributes({key: value})
        for name, val in clean.items():
            self.attributes[name] = val
            self._otel_span.set_attribute(name, val)

    def set_attributes(self, mapping: dict[str, Any] | None) -> None:
        clean = sanitize_attributes(mapping)
        for name, val in clean.items():
            self.attributes[name] = val
            self._otel_span.set_attribute(name, val)

    def set_error(
        self,
        error_code: str | None = None,
        *,
        error_type: str | None = None,
        provider_reason: str | None = None,
        provider_cause: str | None = None,
        unknown_outcome: bool | None = None,
    ) -> None:
        self.status = "error"
        self.set_attributes({
            "pdos.outcome": "failed",
            "pdos.error_code": error_code,
            "pdos.error_type": error_type,
            "pdos.provider_reason": provider_reason,
            "pdos.provider_cause": provider_cause,
            "pdos.unknown_outcome": unknown_outcome,
        })


def _write_jsonl(item: TraceRecord, path_value: str) -> None:
    path = Path(path_value)
    line = json.dumps(item.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"
    with _FILE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(line)


def _otel_ids(otel_span: Any, inherited_trace_id: str | None) -> tuple[str, str]:
    ctx = otel_span.get_span_context() if hasattr(otel_span, "get_span_context") else None
    trace_id = (
        f"{ctx.trace_id:032x}"
        if ctx is not None and getattr(ctx, "trace_id", 0)
        else (inherited_trace_id or uuid4().hex)
    )
    span_id = (
        f"{ctx.span_id:016x}"
        if ctx is not None and getattr(ctx, "span_id", 0)
        else uuid4().hex[:16]
    )
    return trace_id, span_id


@contextmanager
def span(name: str, attributes: dict[str, Any] | None = None):
    """Open an OTel span and mirror sanitized telemetry to active recorder / JSONL sink."""
    tracer = trace.get_tracer(TRACER_NAME)
    clean_initial = sanitize_attributes(attributes)
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    parent_span_id = _CURRENT_SPAN_ID.get()
    inherited_trace_id = _CURRENT_TRACE_ID.get()
    with tracer.start_as_current_span(name) as otel_span:
        for key, value in clean_initial.items():
            otel_span.set_attribute(key, value)
        trace_id, span_id = _otel_ids(otel_span, inherited_trace_id)
        trace_token = _CURRENT_TRACE_ID.set(trace_id)
        span_token = _CURRENT_SPAN_ID.set(span_id)
        handle = SpanHandle(otel_span, clean_initial)
        try:
            yield handle
        except BaseException as exc:
            handle.status = "error"
            if "pdos.error_type" not in handle.attributes:
                handle.set_attribute("pdos.error_type", type(exc).__name__)
            if "pdos.outcome" not in handle.attributes:
                is_cancelled = isinstance(exc, (CancelledError, asyncio.CancelledError))
                handle.set_attribute("pdos.outcome", "cancelled" if is_cancelled else "failed")
            otel_span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
        else:
            if handle.status == "error":
                code = str(handle.attributes.get("pdos.error_code") or "error")
                otel_span.set_status(Status(StatusCode.ERROR, code))
            else:
                if "pdos.outcome" not in handle.attributes:
                    handle.set_attribute("pdos.outcome", "completed")
                otel_span.set_status(Status(StatusCode.OK))
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _CURRENT_SPAN_ID.reset(span_token)
            _CURRENT_TRACE_ID.reset(trace_token)
            record = TraceRecord(
                name=name,
                trace_id=trace_id,
                span_id=span_id,
                parent_span_id=parent_span_id,
                started_at=started_at,
                duration_ms=duration_ms,
                status=handle.status,
                attributes=dict(handle.attributes),
            )
            recorder = _ACTIVE_RECORDER.get()
            if recorder is not None:
                recorder.record(record)
            trace_path = os.environ.get(TRACE_PATH_ENV, "").strip()
            if trace_path:
                try:
                    _write_jsonl(record, trace_path)
                except OSError:
                    pass


def token_breakdown_attributes(
    context_budget: dict[str, Any] | None,
    usage: Any | None = None,
) -> dict[str, Any]:
    """Extract Prompt Cache hit ratio and per-segment token shares for a gateway turn."""
    attrs: dict[str, Any] = {}
    if usage is not None:
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        cache_read = int(getattr(usage, "cache_read_tokens", 0) or 0)
        cache_creation = int(getattr(usage, "cache_creation_tokens", 0) or 0)
        attrs["pdos.tokens.input"] = input_tokens
        attrs["pdos.tokens.output"] = output_tokens
        attrs["pdos.tokens.cache_read"] = cache_read
        attrs["pdos.tokens.cache_creation"] = cache_creation
        if input_tokens > 0:
            attrs["pdos.tokens.cache_hit_ratio"] = round(cache_read / input_tokens, 4)
    if isinstance(context_budget, dict):
        estimated_total = context_budget.get("estimated_total")
        if isinstance(estimated_total, int) and estimated_total >= 0:
            attrs["pdos.tokens.estimated_total"] = estimated_total
        for src, dst in (
            ("fixed_admission_tokens", "pdos.tokens.fixed_admission"),
            ("focus", "pdos.tokens.focus"),
            ("input_estimate_error_ratio", "pdos.tokens.estimate_error_ratio"),
        ):
            if context_budget.get(src) is not None:
                attrs[dst] = context_budget[src]
        segments = context_budget.get("segments")
        if isinstance(segments, dict):
            total = sum(
                v for k, v in segments.items()
                if k in SEGMENT_KEYS and isinstance(v, int) and v >= 0
            )
            for key, amount in segments.items():
                if key in SEGMENT_KEYS and isinstance(amount, int) and amount >= 0:
                    attrs[f"pdos.tokens.segment.{key}"] = amount
                    if total > 0:
                        attrs[f"pdos.tokens.share.{key}"] = round(amount / total, 4)
    return attrs


def timing_attributes(timing: dict[str, Any] | None) -> dict[str, Any]:
    """Extract TTFT and transport latency breakdown from provider turn timing."""
    if not isinstance(timing, dict):
        return {}
    attrs: dict[str, Any] = {}
    if isinstance(timing.get("streamed"), bool):
        attrs["pdos.streamed"] = timing["streamed"]
    if timing.get("headers_ms") is not None:
        attrs["pdos.headers_ms"] = timing["headers_ms"]
    if timing.get("first_output_ms") is not None:
        attrs["pdos.ttft_ms"] = timing["first_output_ms"]
    if timing.get("total_ms") is not None:
        attrs["pdos.provider_total_ms"] = timing["total_ms"]
    return attrs


class ActivityTracing(Interceptor):
    """Temporal Activity interceptor emitting OTel spans without entering workflow replay."""

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _TracingActivityInbound(next)


class _TracingActivityInbound(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput):
        attrs: dict[str, Any] = {"pdos.span.kind": "temporal_activity"}
        try:
            info = temporal_activity.info()
            attrs["pdos.activity.type"] = info.activity_type
            attrs["pdos.workflow.type"] = info.workflow_type
            attrs["pdos.attempt"] = info.attempt
        except RuntimeError:
            attrs["pdos.activity.type"] = getattr(input.fn, "__name__", "unknown")
        with span("pdos.temporal.activity", attrs) as active:
            try:
                result = await self.next.execute_activity(input)
                active.set_attribute("pdos.outcome", "completed")
                return result
            except (CancelledError, asyncio.CancelledError):
                active.set_attribute("pdos.outcome", "cancelled")
                raise
            except Exception as error:
                active.set_error(
                    getattr(error, "code", None),
                    error_type=type(error).__name__,
                )
                raise


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * pct) - 1))
    return round(ordered[index], 2)


def _as_dict(item: TraceRecord | dict[str, Any]) -> dict[str, Any]:
    return item.to_dict() if isinstance(item, TraceRecord) else item


def summarize_spans(records: list[TraceRecord | dict[str, Any]]) -> dict[str, Any]:
    """Aggregate OTel trace records into TTFT, cache hit ratio, token shares and failures."""
    items = [_as_dict(item) for item in records]
    span_counts = Counter(item.get("name", "unknown") for item in items)

    gateway = [item for item in items if item.get("name") == "pdos.gateway.turn"]
    ttfts: list[float] = []
    durations: list[float] = []
    total_input = 0
    total_output = 0
    total_cache_read = 0
    total_cache_creation = 0
    replayed_gateway = 0
    segment_shares: dict[str, list[float]] = {key: [] for key in sorted(SEGMENT_KEYS)}
    gateway_failures: Counter[str] = Counter()

    for item in gateway:
        attrs = item.get("attributes") or {}
        if attrs.get("pdos.replayed") is True:
            replayed_gateway += 1
            continue
        if isinstance(item.get("duration_ms"), (int, float)):
            durations.append(float(item["duration_ms"]))
        if isinstance(attrs.get("pdos.ttft_ms"), (int, float)):
            ttfts.append(float(attrs["pdos.ttft_ms"]))
        total_input += int(attrs.get("pdos.tokens.input") or 0)
        total_output += int(attrs.get("pdos.tokens.output") or 0)
        total_cache_read += int(attrs.get("pdos.tokens.cache_read") or 0)
        total_cache_creation += int(attrs.get("pdos.tokens.cache_creation") or 0)
        for key in SEGMENT_KEYS:
            share = attrs.get(f"pdos.tokens.share.{key}")
            if isinstance(share, (int, float)):
                segment_shares[key].append(float(share))
        if item.get("status") == "error" or attrs.get("pdos.outcome") == "failed":
            reason = (
                attrs.get("pdos.provider_reason")
                or attrs.get("pdos.error_code")
                or attrs.get("pdos.error_type")
                or "unknown"
            )
            gateway_failures[str(reason)] += 1

    tools = [item for item in items if item.get("name") == "pdos.tool.call"]
    tool_replayed = 0
    tool_failures: Counter[str] = Counter()
    for item in tools:
        attrs = item.get("attributes") or {}
        if attrs.get("pdos.replayed") is True:
            tool_replayed += 1
        if item.get("status") == "error" or attrs.get("pdos.outcome") in {"failed", "unknown"}:
            tool_name = str(attrs.get("pdos.tool") or "unknown")
            code = str(attrs.get("pdos.error_code") or attrs.get("pdos.outcome") or "failed")
            tool_failures[f"{tool_name}:{code}"] += 1

    activities = [item for item in items if item.get("name") == "pdos.temporal.activity"]
    activity_outcomes = Counter(
        str((item.get("attributes") or {}).get("pdos.outcome") or item.get("status") or "unknown")
        for item in activities
    )
    activity_workflows = Counter(
        str((item.get("attributes") or {}).get("pdos.workflow.type") or "unknown")
        for item in activities
    )

    return {
        "total_spans": len(items),
        "span_counts": dict(sorted(span_counts.items())),
        "gateway": {
            "turns": len(gateway),
            "replayed": replayed_gateway,
            "ttft_ms": {
                "samples": len(ttfts),
                "p50": _percentile(ttfts, 0.50),
                "p95": _percentile(ttfts, 0.95),
                "max": round(max(ttfts), 2) if ttfts else None,
            },
            "duration_ms": {
                "p50": _percentile(durations, 0.50),
                "p95": _percentile(durations, 0.95),
            },
            "prompt_cache": {
                "input_tokens": total_input,
                "output_tokens": total_output,
                "cache_read_tokens": total_cache_read,
                "cache_creation_tokens": total_cache_creation,
                "hit_ratio": round(total_cache_read / total_input, 4) if total_input > 0 else None,
            },
            "mean_segment_shares": {
                key: round(sum(values) / len(values), 4)
                for key, values in sorted(segment_shares.items())
                if values
            },
            "failures_by_reason": dict(sorted(gateway_failures.items())),
        },
        "tools": {
            "calls": len(tools),
            "replayed": tool_replayed,
            "failures_by_tool": dict(sorted(tool_failures.items())),
        },
        "temporal_activities": {
            "count": len(activities),
            "outcomes": dict(sorted(activity_outcomes.items())),
            "by_workflow": dict(sorted(activity_workflows.items())),
        },
    }
