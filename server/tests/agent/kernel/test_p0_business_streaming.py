"""P0-2 (Decision P203): text-first native wire & safe business-path token streaming."""

import asyncio
import json
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pdos_agent_runtime.graph import registered_graph_context
from pydantic import SecretStr, TypeAdapter

from pdos_next.agent.governance import gateway as gateway_module
from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.types import Clarification, ModelTurn, NativeAnswer, RunScope
from pdos_next.agent.session import api as session_api
from pdos_next.providers.agent_client import (
    AgentProviderClient,
    AnswerTextStream,
    parse_turn,
    request_body,
)
from pdos_next.providers.agent_wire import (
    ASK_TOOL,
    FINISH_TOOL,
    cache_example,
    native_channels,
    report_tools,
)
from pdos_next.providers.types import ProviderError, ProviderRoute, ProviderUsage
from tests.agent.kernel.test_minimax_wire import minimax
from tests.agent.kernel.test_native_protocols import reply, route

PRIVATE = "SYNTHETIC_PRIVATE_REASONING_NOT_PUBLIC"
QUESTION = {
    "id": "q_scope",
    "question": "请问关注哪一个型号？",
    "why": "不同型号对应不同测试标准。",
    "options": [],
    "allow_free_text": True,
    "recommended": None,
    "depends_on": [],
}


def channel_schema(title="PaiTextFirstReplyChannels"):
    return {**TypeAdapter(NativeAnswer | Clarification).json_schema(), "title": title}


def provider_route(provider):
    if provider == "minimax":
        return minimax()
    if provider == "anthropic":
        return route("anthropic-native")
    return route("openai-compatible")


def sse_packet(data):
    payload = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return f"data: {payload}\n\n".encode()


def test_native_channels_recognizes_text_first_and_keeps_cache_example_grounded_only():
    text_first = channel_schema("PaiTextFirstReplyChannels")
    grounded = channel_schema("PaiGroundedReplyChannels")
    legacy_native = channel_schema("PaiReplyChannels")

    assert native_channels(text_first) is True
    assert native_channels(grounded) is True
    assert native_channels(legacy_native) is True
    assert native_channels({"title": "OtherSchema"}) is False
    assert native_channels(None) is False

    m3 = minimax()
    assert len(cache_example(m3, grounded)) == 2
    assert cache_example(m3, text_first) == []
    assert cache_example(m3, legacy_native) == []

    tools = report_tools(text_first)
    assert [tool["name"] for tool in tools] == [FINISH_TOOL, ASK_TOOL]


@pytest.mark.parametrize("provider", ["openai", "minimax", "anthropic"])
def test_text_first_schema_supports_plain_text_and_report_tools(provider):
    target = provider_route(provider)
    schema = channel_schema("PaiTextFirstReplyChannels")

    wire = request_body(target, "frozen", [{"role": "user", "content": "核对"}], [], schema, True)
    assert "response_format" not in wire and "output_config" not in wire
    definitions = [t.get("function", t) for t in wire["tools"]]
    assert [t["name"] for t in definitions] == [FINISH_TOOL, ASK_TOOL]

    plain_body = reply(target.protocol)
    if target.protocol == "anthropic-native":
        plain_body["content"][0]["text"] = "已完成核对，结果正常。"
    else:
        content = "<think>" + PRIVATE + "</think>已完成核对，结果正常。"
        plain_body["choices"][0]["message"]["content"] = (
            content if provider == "minimax" else "已完成核对，结果正常。"
        )
    plain_turn = parse_turn(plain_body, target, output_schema=schema)
    assert plain_turn.text == "已完成核对，结果正常。"
    assert plain_turn.structured is None and plain_turn.calls == ()
    assert PRIVATE not in plain_turn.text

    ask_body = reply(target.protocol, tools=True)
    if target.protocol == "openai-compatible":
        ask_body["choices"][0]["message"]["tool_calls"][0]["function"].update(
            name=ASK_TOOL, arguments=json.dumps({"questions": [QUESTION]}, ensure_ascii=False),
        )
    else:
        ask_body["content"][0].update(name=ASK_TOOL, input={"questions": [QUESTION]})
    ask_turn = parse_turn(ask_body, target, output_schema=schema)
    assert ask_turn.structured == {"status": "needs_input", "summary": "", "questions": [QUESTION]}
    assert ask_turn.calls == ()

    finish_args = {"status": "completed", "summary": "结构化摘要。", "result": {"ok": True}}
    finish_body = reply(target.protocol, tools=True)
    if target.protocol == "openai-compatible":
        finish_body["choices"][0]["message"]["tool_calls"][0]["function"].update(
            name=FINISH_TOOL, arguments=json.dumps(finish_args, ensure_ascii=False),
        )
    else:
        finish_body["content"][0].update(name=FINISH_TOOL, input=finish_args)
    finish_turn = parse_turn(finish_body, target, output_schema=schema)
    assert finish_turn.structured == finish_args and finish_turn.calls == ()


def test_answer_text_stream_strips_thinking_across_all_splits():
    raw = f"<think>{PRIVATE}</think>已完成第一项核对。<think>更多私密思考</think>全部指标正常。"
    expected = "已完成第一项核对。全部指标正常。"

    for split in range(len(raw) + 1):
        events = []
        stream = AnswerTextStream(events.append)
        for part in (raw[:split], raw[split:]):
            stream.feed({"text": part})
        stream.finish()
        assert all(event["type"] == "answer_text_delta" for event in events)
        assert "".join(event["text"] for event in events) == expected
        assert PRIVATE not in str(events)

    char_events = []
    stream = AnswerTextStream(char_events.append)
    for ch in raw:
        stream.feed({"text": ch})
    stream.finish()
    assert "".join(event["text"] for event in char_events) == expected
    assert len(char_events) == 2
    assert PRIVATE not in str(char_events)


def test_answer_text_stream_coalesces_by_length_and_sentence_boundaries():
    events = []
    stream = AnswerTextStream(events.append, min_chunk_chars=24)
    # 10 chars with no boundary stays buffered.
    for ch in "十个字符不含标点符号":
        stream.feed({"text": ch})
    assert events == []

    # Reaching 24 chars triggers a single coalesced flush.
    for ch in "继续补充到二十四个字符长度刚好":
        stream.feed({"text": ch})
    assert len(events) == 1
    assert events[0] == {
        "type": "answer_text_delta",
        "text": "十个字符不含标点符号继续补充到二十四个字符长度刚",
    }

    # English sentence boundary split across chunks ('.' then ' ').
    stream.feed({"text": "Done."})
    assert len(events) == 1
    stream.feed({"text": " Next"})
    assert len(events) == 2
    assert events[1]["text"] == "好Done. Next"

    # Explicit boundaries: newline, Chinese punctuation, English exclamation/question.
    for boundary_chunk in ("第一行\n", "第二句！", "第三问？", "Fourth! ", "Fifth? "):
        before = len(events)
        stream.feed({"text": boundary_chunk})
        assert len(events) == before + 1
        assert events[-1]["text"] == boundary_chunk

    # Remainder flushes on finish().
    stream.feed({"text": "收尾"})
    assert events[-1]["text"] == "Fifth? "
    stream.finish()
    assert events[-1] == {"type": "answer_text_delta", "text": "收尾"}


@pytest.mark.parametrize("raw", [
    '{"status":"completed","summary":"hello"}',
    '   \n\t  {"ok": true, "items": [1, 2, 3]}',
    f'<think>{PRIVATE}</think>\n   {{"status": "completed"}}',
    '[{"id": 1}, {"id": 2}]',
    '  \n  [1, 2, 3]',
    f"<think>{PRIVATE}</think>",
    "   \n\t  ",
])
def test_answer_text_stream_suppresses_raw_json_and_whitespace_only(raw):
    for mode in ("whole", "char"):
        events = []
        stream = AnswerTextStream(events.append)
        if mode == "whole":
            stream.feed({"text": raw})
        else:
            for ch in raw:
                stream.feed({"text": ch})
        stream.finish()
        assert events == [], (mode, raw, events)


def test_answer_text_stream_rejects_incomplete_thinking_without_emitting():
    for raw in (f"<think>{PRIVATE}", f"短前文<think>{PRIVATE}"):
        events = []
        stream = AnswerTextStream(events.append)
        stream.feed({"text": raw})
        with pytest.raises(ValueError, match="Incomplete private text block"):
            stream.finish()
        assert events == []


@pytest.mark.parametrize("provider", ["openai", "minimax", "anthropic"])
@pytest.mark.parametrize("title", ["PaiTextFirstReplyChannels", "PaiGroundedReplyChannels"])
def test_provider_client_streams_answer_text_delta_live_for_native_channels(provider, title):
    events = []
    target = provider_route(provider)
    schema = channel_schema(title)
    native_anthropic = provider == "anthropic"

    class Frames(httpx.SyncByteStream):
        def __iter__(self):
            if native_anthropic:
                yield sse_packet({
                    "type": "message_start",
                    "message": {
                        "id": "msg-live",
                        "usage": {"input_tokens": 12, "output_tokens": 0},
                    },
                })
                yield sse_packet({
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                })
                for idx, part in enumerate(("已完成第一项核对。", "全部数据正常")):
                    if idx == 1:
                        # First sentence flushed live before second frame arrived.
                        assert events == [
                            {"type": "answer_text_delta", "text": "已完成第一项核对。"}
                        ]
                    yield sse_packet({
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": part},
                    })
                yield sse_packet({"type": "content_block_stop", "index": 0})
                yield sse_packet({
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 10},
                })
                yield sse_packet({"type": "message_stop"})
                return
            parts = (
                ("<thi", f"nk>{PRIVATE}</thi", "nk>已完成第一项核对。", "全部数据正常")
                if provider == "minimax"
                else ("已完成第一项核对。", "全部数据正常")
            )
            for part in parts:
                if part == "全部数据正常":
                    assert events == [{"type": "answer_text_delta", "text": "已完成第一项核对。"}]
                yield sse_packet({"id": "chat-live", "choices": [{"delta": {"content": part}}]})
            yield sse_packet({
                "id": "chat-live",
                "choices": [{"delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 10},
            })
            yield sse_packet("[DONE]")

    client = AgentProviderClient(
        httpx.MockTransport(lambda _: httpx.Response(200, stream=Frames()))
    )
    try:
        turn = client.turn(
            target,
            system="frozen",
            messages=[{"role": "user", "content": "核对情况"}],
            tools=[],
            output_schema=schema,
            emit=events.append,
        )
    finally:
        client.close()

    assert all(e["type"] == "answer_text_delta" for e in events)
    assert "".join(e["text"] for e in events) == "已完成第一项核对。全部数据正常"
    assert turn.text == "已完成第一项核对。全部数据正常"
    assert turn.structured is None
    assert PRIVATE not in str(events)


@pytest.mark.parametrize("provider", ["openai", "minimax", "anthropic"])
def test_provider_client_suppresses_json_and_does_not_flush_aborted_or_truncated_streams(provider):
    target = provider_route(provider)
    schema = channel_schema("PaiTextFirstReplyChannels")
    native_anthropic = provider == "anthropic"

    def make_wire(text, *, finish=True, truncated=False):
        if native_anthropic:
            packets = [
                {"type": "message_start", "message": {
                    "id": "msg-1", "usage": {"input_tokens": 10, "output_tokens": 0},
                }},
                {"type": "content_block_start", "index": 0,
                 "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0,
                 "delta": {"type": "text_delta", "text": text}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta",
                 "delta": {"stop_reason": "max_tokens" if truncated else "end_turn"},
                 "usage": {"output_tokens": 8}},
            ]
            if finish:
                packets.append({"type": "message_stop"})
            return b"".join(sse_packet(p) for p in packets)
        packets = [
            {"id": "chat-1", "choices": [{"delta": {"content": text}}]},
            {"id": "chat-1", "choices": [
                {"delta": {}, "finish_reason": "length" if truncated else "stop"}
            ], "usage": {"prompt_tokens": 10, "completion_tokens": 8}},
        ]
        if finish:
            packets.append("[DONE]")
        return b"".join(sse_packet(p) for p in packets)

    # 1. Raw JSON prose is completely suppressed from answer_text_delta.
    json_events = []
    client = AgentProviderClient(httpx.MockTransport(
        lambda _: httpx.Response(200, content=make_wire('{"status":"completed","summary":"x"}'))
    ))
    try:
        client.turn(target, system="frozen", messages=[], tools=[], output_schema=schema,
                    emit=json_events.append)
    finally:
        client.close()
    assert json_events == []

    # 2. Aborted stream (no terminal frame) never calls finish() on buffered text.
    aborted_events = []
    client = AgentProviderClient(httpx.MockTransport(
        lambda _: httpx.Response(200, content=make_wire("未完成的短草稿", finish=False))
    ))
    try:
        with pytest.raises(ProviderError) as error:
            client.turn(target, system="frozen", messages=[], tools=[], output_schema=schema,
                        emit=aborted_events.append)
        assert error.value.code == "PROVIDER_RESULT_UNKNOWN"
    finally:
        client.close()
    assert aborted_events == []

    # 3. Truncated stream never calls finish() on buffered text.
    truncated_events = []
    client = AgentProviderClient(httpx.MockTransport(
        lambda _: httpx.Response(200, content=make_wire("被截断的短草稿", truncated=True))
    ))
    try:
        with pytest.raises(ProviderError) as error:
            client.turn(target, system="frozen", messages=[], tools=[], output_schema=schema,
                        emit=truncated_events.append)
        assert error.value.code == "PROVIDER_OUTPUT_TRUNCATED"
    finally:
        client.close()
    assert truncated_events == []


class _MemoryStore:
    """Minimal in-memory store for pure-unit AgentGateway filter tests (no DB required)."""

    def __init__(self, *, daily_reply=False, goal="核对资料"):
        self.run = SimpleNamespace(
            versions={"reply_profile": "daily-text/v1"} if daily_reply else {},
            goal=goal,
            state="running",
            cancel_epoch=0,
            data_categories=("public",),
        )
        self.emitted = []
        self.settled = []

    @contextmanager
    def transaction(self, _scope, lock=False):
        yield SimpleNamespace(), self.run

    def current(self, _scope):
        return self.run

    def claim(self, _scope, _call_key, _tool, _request, **_kwargs):
        return uuid4(), None

    def emit(self, _scope, event):
        self.emitted.append(event)

    def settle(self, _scope, call_id, **kwargs):
        self.settled.append((call_id, kwargs))

    def release_call(self, _scope, _call_id, **_kwargs):
        return True


@dataclass(frozen=True)
class _Decision:
    provider: str = "synthetic@1"
    data_categories: tuple[str, ...] = ("public",)
    prompt_cache_allowed: bool = False


def _scope(*, isolation="main", daily_reply=False):
    return RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=uuid4(),
        isolation=isolation,
        daily_reply=daily_reply,
    )


def _route():
    return ProviderRoute(
        "openai-compatible",
        "https://synthetic-provider.test/v1",
        "synthetic-model",
        SecretStr("synthetic-fixture"),
        "synthetic@1",
        context_window_tokens=200_000,
    )


@pytest.mark.parametrize("isolation", ["main", "research", "extract", "assistant_extract"])
def test_gateway_forwards_answer_text_delta_only_for_main_and_drops_raw_text_delta(
    monkeypatch, isolation,
):
    from pdos_next.agent.domain_bindings import proposal_context
    from pdos_next.domain.automations import runtime as automations_runtime

    monkeypatch.setattr(automations_runtime, "guard_tool", lambda *_: None)
    monkeypatch.setattr(proposal_context, "check", lambda *_: None)
    monkeypatch.setattr(gateway_module, "egress", lambda *_, **__: _Decision())

    forwarded = []

    class EmittingClient:
        def turn(self, *_args, **kwargs):
            cb = kwargs["emit"]
            assert cb is not None
            cb({"type": "text_delta", "text": "raw private delta"})
            cb({"type": "answer_text_delta", "text": "已核对正文。"})
            cb({"type": "custom_progress", "step": 1})
            return ModelTurn("已核对正文。", usage=ProviderUsage(10, 5), structured=None)

    store = _MemoryStore()
    gw = AgentGateway(
        store,
        cost_required=False,
        route_for=lambda _: _route(),
        client=EmittingClient(),
    )
    scope = _scope(isolation=isolation)
    with registered_graph_context("xiaopai"):
        gw.turn(
            scope,
            system="frozen",
            messages=[{"role": "user", "content": json.dumps({"goal": "核对", "context": {}})}],
            tools=[],
            output_schema=channel_schema("PaiTextFirstReplyChannels"),
            emit=forwarded.append,
        )

    assert all(event["type"] != "text_delta" for event in forwarded)
    if isolation == "main":
        assert forwarded == [
            {"type": "answer_text_delta", "text": "已核对正文。"},
            {"type": "custom_progress", "step": 1},
        ]
    else:
        assert forwarded == [{"type": "custom_progress", "step": 1}]


@pytest.mark.parametrize(("state", "reverted", "allow_answer_delta"), [
    ("queued", False, True),
    ("running", False, True),
    ("completed", False, True),
    ("partial", False, True),
    ("waiting_input", False, False),
    ("cancelled", False, False),
    ("failed", False, False),
    ("completed", True, False),
    ("running", True, False),
])
def test_events_api_acl_filters_answer_text_delta_by_run_state_and_revert(
    monkeypatch, state, reverted, allow_answer_delta,
):
    from pdos_next.agent.domain_bindings import category_candidate
    from pdos_next.agent.enterprise_search import assistant_answer

    captured_sql = []
    run_id = uuid4()
    row = SimpleNamespace(
        id=run_id,
        state=state,
        reverted_at="2026-11-25T00:00:00Z" if reverted else None,
        versions={},
    )

    class FakeSession:
        def get(self, _model, _id):
            return row

        def scalars(self, stmt):
            captured_sql.append(str(stmt.compile(compile_kwargs={"literal_binds": True})))
            return SimpleNamespace(all=lambda: [])

    @contextmanager
    def fake_tenant_session(*_args, **_kwargs):
        yield FakeSession()

    monkeypatch.setattr(session_api, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(session_api, "pending_question", lambda *_: None)
    monkeypatch.setattr(assistant_answer, "checked_sources", lambda *_: None)
    monkeypatch.setattr(category_candidate, "event_views", lambda _s, _r, rows: rows)

    # Also stub visible_run inside api module if defined on module or closure.
    api_router = session_api.router(
        engine=SimpleNamespace(),
        context_dependency=lambda: None,
        ports=session_api.ApiPorts(None, None, None, None, None),
    )
    events_route = next(
        r.endpoint
        for r in api_router.routes
        if getattr(r, "path", "").endswith("/agent-runs/{run_id}/events")
    )
    # Bypass visible_run lookup by ensuring row matches ctx.
    ctx = SimpleNamespace(
        tenant_id=uuid4(),
        actor_id=uuid4(),
        requester_id=uuid4(),
        category_id=None,
    )
    row.tenant_id = ctx.tenant_id
    row.requester_id = ctx.requester_id
    row.category_id = None
    row.product_id = None
    row.proposal_id = None
    row.project_id = None
    row.read_sources = []
    row.session_id = uuid4()

    # Patch visible_run via closure freevars if present, else monkeypatch session_views/api.
    freevars = dict(zip(
        events_route.__code__.co_freevars,
        (cell.cell_contents for cell in events_route.__closure__ or ()),
        strict=True,
    ))
    if "visible_run" in freevars:
        for cell, name in zip(
            events_route.__closure__, events_route.__code__.co_freevars, strict=True
        ):
            if name == "visible_run":
                monkeypatch.setattr(cell, "cell_contents", lambda _s, _c, r: r)

    payload = events_route(run_id, after=0, page_size=50, ctx=ctx)
    assert payload["status"] == state and payload["reverted"] is reverted
    sql = captured_sql[0]
    assert "daily_text_delta" in sql
    if allow_answer_delta:
        assert "answer_text_delta" not in sql
    else:
        assert "answer_text_delta" in sql


def test_stream_api_uses_two_second_fallback_for_non_daily_and_honors_last_event_id(monkeypatch):
    waits = []
    seen_after = []

    async def fake_wait(changed, timeout):
        waits.append(timeout)
        changed.set()

    monkeypatch.setattr(session_api, "wait_for_change", fake_wait)

    class FakeNotifications:
        def __init__(self, _engine):
            pass

        @contextmanager
        def subscribe(self, _run_id):
            yield asyncio.Event()

    monkeypatch.setattr(session_api, "RunNotifications", FakeNotifications)
    api_router = session_api.router(
        engine=SimpleNamespace(),
        context_dependency=lambda: None,
        ports=session_api.ApiPorts(None, None, None, None, None),
    )
    stream_route = next(
        r.endpoint
        for r in api_router.routes
        if getattr(r, "path", "").endswith("/agent-runs/{run_id}/stream")
    )

    pages = iter([
        {"items": [], "daily_reply": False, "status": "running", "reverted": False},
        {"items": [{"sequence": 6, "event": {"type": "answer_text_delta", "text": "续传内容。"}}],
         "daily_reply": False, "status": "running", "reverted": False},
        {"items": [], "daily_reply": False, "status": "completed", "reverted": False},
    ])

    def fake_events(_run_id, after, _page_size, _ctx):
        seen_after.append(after)
        return next(pages)

    for cell, name in zip(stream_route.__closure__, stream_route.__code__.co_freevars, strict=True):
        if name == "events":
            monkeypatch.setattr(cell, "cell_contents", fake_events)

    class FakeRequest:
        headers = {"last-event-id": "5"}

        async def is_disconnected(self):
            return False

    async def collect():
        response = await stream_route(uuid4(), FakeRequest(), after=0, ctx=SimpleNamespace())
        chunks = []
        async for part in response.body_iterator:
            chunks.append(part.decode() if isinstance(part, bytes) else part)
        return chunks

    frames = asyncio.run(collect())
    assert seen_after == [5, 5, 6]
    assert waits == [2]
    assert any('"type": "answer_text_delta"' in frame and "id: 6" in frame for frame in frames)
    assert any("event: end" in frame and '"status": "completed"' in frame for frame in frames)
