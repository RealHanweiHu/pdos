import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from pdos_next.agent.kernel import daily_reply
from pdos_next.providers.agent_client import AgentProviderClient, PublicTextStream
from pdos_next.providers.types import ProviderRoute


@pytest.mark.parametrize(("question", "expected"), [
    ("你好", True), ("解释一下 IP67 和 IPX7 的区别", True), ("1 英寸等于多少厘米？", True),
    ("BOM 是什么意思？", True), ("12 × 8 等于多少？", True), ("BOM 是哪个项目的？", False),
    ("解释一下我们公司的标准", False), ("你好，批准这个项目", False),
    ("我们昨天讨论的是什么？", False), ("解释一下附件中的数值", False),
])
def test_standalone(question, expected):
    assert daily_reply.standalone(question) is expected


_CASES = (Path(__file__).resolve().parents[4] / "docs/reports/evidence/"
          "pdos-next-realmodel-20261120/active-vs-layout-d631/cases.json")
_PARAPHRASES = {
    "P01": ("早上好！", True),
    "P02": ("请用三句话说明 DFMEA 的含义。", True),
    "P03": ("麻烦把下面这句话译为英语：样品已经发出，周五会到。", True),
    "P04": ("请起草一则简短的会议通知，周三三点评审新样品。", True),
    "P05": ("Could you please explain what APQP stands for in one sentence?", True),
    "P06": ("请用两句话说明我们工厂的气密测试条件。", False),
    "P07": ("解释一下公司采用的跌落高度。", False),
    "P08": ("能查一下 A12 上月良率吗？", False),
    "P09": ("用一句话解释 PP-2026-031 的原因。", False),
    "P10": ("请帮我批准充气泵立项。", False),
    "P11": ("请把这段文字概括为一句话：三台已测温升，高温工况待测。", True),
    "P12": ("Could you explain when QS-AT-2026-014 took effect?", False),
    "P13": ("请把本页内容压缩成一句话。", False),
}


@pytest.mark.parametrize("probe", json.loads(_CASES.read_text())["probes"],
                         ids=lambda case: case["id"])
def test_historical_daily_routing_and_paraphrases(probe):
    from pdos_next.agent.session.api import StartInput

    alternative, expected = _PARAPHRASES[probe["id"]]
    for goal in (probe["goal"], alternative):
        request = StartInput(goal=goal, idempotency_key="routing-case")
        run = SimpleNamespace(goal=goal, trigger="conversation", read_sources=[],
                              private_context=False, customer_identities=[], product_id=None,
                              proposal_id=None, project_id=None)
        assert daily_reply.eligible(request, run) is expected, goal


@pytest.mark.parametrize("goal", [
    "请写一条会议通知：下午三点评审。写完发到群里。",
    "请把这句话翻译成英文：见附件。",
    "请把下面这段文字压缩成一句话：",
    "Could you explain our current inspection plan?",
])
def test_daily_route_rejects_delivery_missing_material_and_context(goal):
    assert not daily_reply.standalone(goal)


@pytest.mark.parametrize("goal", [
    "What does PPAP stand for?",
    "请用通俗的话讲讲 DFMEA 的作用。",
    "Could you draft a team notice: Meet at three for the sample review.",
    "Please summarize the following in one sentence: Two units passed, one is pending.",
])
def test_daily_route_accepts_standalone_variations(goal):
    assert daily_reply.standalone(goal)


def test_daily_selection_requires_an_independent_goal_and_empty_business_context():
    from uuid import uuid4

    from pdos_next.agent.session.api import StartInput

    request = StartInput(goal="你好", idempotency_key="daily-case")
    run = SimpleNamespace(goal=request.goal, trigger="conversation", read_sources=[],
                          private_context=False, customer_identities=[], product_id=None,
                          proposal_id=None, project_id=None)
    assert daily_reply.eligible(request, run)
    for field, value in (("private_context", True), ("read_sources", ["source"]),
                         ("project_id", uuid4()), ("trigger", "event")):
        bound = SimpleNamespace(**{**vars(run), field: value})
        assert not daily_reply.eligible(request, bound)
    continued = request.model_copy(update={"continue_from_run_id": uuid4()})
    assert not daily_reply.eligible(continued, run)
    parent = SimpleNamespace(state="completed", versions={"reply_profile": daily_reply.PROFILE})
    assert daily_reply.eligible(continued, run, parent=parent)
    for goal in (
        "用一句话解释它的意思。", "解释一下为什么要留两台。", "Explain the second sentence.",
    ):
        followup = SimpleNamespace(**{**vars(run), "goal": goal})
        assert not daily_reply.eligible(
            continued.model_copy(update={"goal": goal}), followup, parent=parent,
        )
    for goal in ("BOM 是什么意思？", "12 × 8 等于多少？"):
        independent = SimpleNamespace(**{**vars(run), "goal": goal})
        assert daily_reply.eligible(
            continued.model_copy(update={"goal": goal}), independent, parent=parent,
        )
    assert not daily_reply.eligible(continued.model_copy(update={"context_revision": 1}),
                                    run, parent=parent)


def test_public_filter_handles_all_tag_boundaries():
    raw = "<think>私人思考</think>一<think>私密</think>二"
    for split in range(len(raw) + 1):
        result = []
        stream = PublicTextStream(lambda event, target=result: target.append(event["text"]))
        for part in (raw[:split], raw[split:]):
            stream.feed({"text": part})
        stream.finish()
        assert "".join(result) == "一二"


@pytest.mark.parametrize("provider", ["openai", "minimax", "anthropic"])
def test_delta_arrives_before_next_provider_frame(provider):
    events = []
    native = provider == "anthropic"
    url = {"openai": "https://api.openai.com/v1", "minimax": "https://api.minimax.cn/v1",
           "anthropic": "https://api.anthropic.com"}[provider]
    route = ProviderRoute("anthropic-native" if native else "openai-compatible", url,
                          "MiniMax-M3" if provider == "minimax" else "test-model",
                          SecretStr("synthetic"), "test-v1", openai_response_mode="tools"
                          if provider == "minimax" else "auto")

    def packet(data):
        return ("data: " + (data if isinstance(data, str) else json.dumps(data)) + "\n\n").encode()

    class Frames(httpx.SyncByteStream):
        def __iter__(self):
            if native:
                yield packet({"type": "message_start", "message": {"id": "msg-test", "usage": {
                    "input_tokens": 10, "output_tokens": 0}}})
                yield packet({"type": "content_block_start", "index": 0,
                              "content_block": {"type": "text", "text": ""}})
                for i, part in enumerate(("一", "二")):
                    if i:
                        assert events == [{"type": "daily_text_delta", "text": "一"}]
                    yield packet({"type": "content_block_delta", "index": 0,
                                  "delta": {"type": "text_delta", "text": part}})
                yield packet({"type": "content_block_stop", "index": 0})
                yield packet({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                              "usage": {"output_tokens": 2}})
                yield packet({"type": "message_stop"})
                return
            for part in ("<thi", "nk>私密</thi", "nk>一", "二"):
                if part == "二":
                    assert events == [{"type": "daily_text_delta", "text": "一"}]
                yield packet({"id": "chat-test", "choices": [{"delta": {"content": part}}]})
            yield packet({"id": "chat-test", "choices": [{"delta": {}, "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 10, "completion_tokens": 2}})
            yield packet("[DONE]")

    def handle(request):
        body = json.loads(request.content)
        assert not {"tools", "output_config", "response_format"} & body.keys()
        assert body["stream"]
        return httpx.Response(200, stream=Frames())

    client = AgentProviderClient(httpx.MockTransport(handle))
    try:
        turn = client.turn(route, system=daily_reply.SYSTEM,
                           messages=[{"role": "user", "content": "你好"}],
                           tools=[], output_schema=daily_reply.SCHEMA, emit=events.append)
    finally:
        client.close()
    assert turn.text == "".join(item["text"] for item in events) == "一二"
    assert turn.structured is None and not turn.calls
