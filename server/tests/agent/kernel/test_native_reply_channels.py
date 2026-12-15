"""Candidate wire protocol through both transports, model verification and human resume."""

import json

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from pdos_next.agent.domain_bindings.search_progress import source_keys
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.context_runtime import retrieval_progress
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.prompts import NATIVE_OUTPUT_VERSION, PromptCatalog
from pdos_next.agent.kernel.types import REPORT_ISSUES, ModelTurn, ToolCall
from pdos_next.agent.kernel.wire_layout import arrange
from pdos_next.errors import DomainError
from pdos_next.providers.agent_client import AgentProviderClient, parse_turn, request_body
from pdos_next.providers.agent_wire import ASK_TOOL, FINISH_TOOL
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope
from tests.agent.kernel.test_minimax_wire import assistant, minimax
from tests.agent.kernel.test_native_protocols import reply, route
from tests.agent.kernel.test_wire_layout import state

QUESTION = {"id": "use", "question": "在哪使用？", "why": "工况决定压力范围。",
            "options": [], "allow_free_text": True, "recommended": None, "depends_on": []}


def kernel(host=None):
    prompt = PromptCatalog().version(NATIVE_OUTPUT_VERSION)
    return AgentKernel(host, default_registry(), prompt=prompt)


def reporting(route, name, args):
    body = reply(route.protocol, tools=True)
    if route.protocol == "openai-compatible":
        function = body["choices"][0]["message"]["tool_calls"][0]["function"]
        function.update(name=name, arguments=json.dumps(args, ensure_ascii=False))
    else:
        body["content"][0].update(name=name, input=args)
    return body


@pytest.mark.parametrize("target", [minimax(), route("openai-compatible"),
                                    route("anthropic-native")])
def test_channels_use_objects_and_resume_with_matched_protocol_results(target):
    engine = kernel()
    schema = engine.output_schema("main")
    sent = arrange(state(skills=("first", "second")), version=NATIVE_OUTPUT_VERSION,
                   isolation="main")
    args = {"status": "completed", "summary": "见记录。", "result": {
        "context_proposals": {"constraints": [{"run_id": "00000000-0000-0000-0000-000000000001",
                                              "text": '项目 "A"'}]},
        "assistant": {"task_result": {"format": "review", "rows": []}}}}
    payloads = [reporting(target, ASK_TOOL, {"questions": [QUESTION]}),
                reporting(target, FINISH_TOOL, args)]
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=payloads.pop(0))

    client = AgentProviderClient(transport=httpx.MockTransport(respond))
    try:
        inputs = {"system": engine.system, "tools": [], "output_schema": schema}
        first = client.turn(target, messages=sent, **inputs)
        assert first.structured == {"status": "needs_input", "summary": "", "questions": [QUESTION]}
        second = client.turn(target, messages=[*sent, assistant(first),
                             {"role": "user", "content": "车载"}], **inputs)
    finally:
        client.close()
    assert second.structured == args and second.calls == ()
    wire, resumed = requests
    assert "response_format" not in wire and "output_config" not in wire
    assert "Acknowledged." not in json.dumps(wire["messages"])
    assert "cache_boundary" not in json.dumps(wire)
    definitions = [t.get("function", t) for t in wire["tools"]]
    assert [t["name"] for t in definitions] == [FINISH_TOOL, ASK_TOOL]
    params = definitions[0].get("parameters", definitions[0].get("input_schema"))
    assert params["properties"]["result"]["type"] == "object"
    assert "result_json" not in params["properties"] and "questions" not in params["properties"]
    if target.protocol == "anthropic-native":
        assert wire["system"][0]["cache_control"] == {"type": "ephemeral"}
        blocks = wire["messages"][0]["content"]
        assert [i for i, b in enumerate(blocks) if "cache_control" in b] == [1, 3]
        assert json.loads(blocks[1]["text"].splitlines()[0])["type"] == "skill_body"
        assert json.loads(blocks[3]["text"])["type"] == "run_envelope"
        assert resumed["messages"][-1]["content"][0]["tool_use_id"] == "call-1"
        private = request_body(target, "", sent, [], schema, False, prompt_cache_allowed=False)
        assert "cache_control" not in json.dumps(private)
    else:
        assert resumed["messages"][-2]["tool_call_id"] == "call-1"
        assert "cache_control" not in json.dumps(wire)


def test_reduction_changes_only_dynamic_wire_suffix():
    def layout(ref, summary):
        envelope = {"goal": "核对", "context_ref": ref, "context": {
            "category": {"id": "A"}, "sources": [], "conversation": {"turns": [summary]}}}
        return arrange([{"role": "user", "content": json.dumps(envelope)}],
                       isolation="main", version=NATIVE_OUTPUT_VERSION)

    before, reduced = layout("r1", "原文"), layout("r2", "短")
    assert before[:2] == reduced[:2] and before[2] != reduced[2]
    assert json.loads(before[1]["content"])["context"] == {"category": {"id": "A"}, "sources": []}


@pytest.mark.parametrize("target", [minimax(), route("anthropic-native")])
def test_invalid_report_and_mixed_calls_cannot_become_a_plain_answer(target):
    schema = kernel().output_schema("main")
    broken = reporting(target, FINISH_TOOL, {"status": "completed", "summary": "原摘要",
                                              "result": "{}"})
    assert parse_turn(broken, target, output_schema=schema).structured == {
        "summary": "原摘要",
        REPORT_ISSUES: [{"path": "result", "type": "type", "expected": "object"}],
    }
    if target.protocol == "anthropic-native":
        broken["content"].append(reply(target.protocol, tools=True)["content"][0])
    else:
        calls = broken["choices"][0]["message"]["tool_calls"]
        calls.extend(reply(target.protocol, tools=True)["choices"][0]["message"]["tool_calls"])
    # P185: a report next to business calls is dropped and the calls are kept; it does
    # not become the answer.
    mixed = parse_turn(broken, target, output_schema=schema)
    assert mixed.calls and mixed.structured is None
    assert all(call.name != FINISH_TOOL for call in mixed.calls)


@pytest.mark.parametrize("target", [minimax(), route("openai-compatible"),
                                    route("anthropic-native")])
def test_native_question_decodes_empty_lists_and_replays_the_original(target):
    schema = kernel().output_schema("main")
    question = {**QUESTION, "options": {}, "depends_on": {}}
    turn = parse_turn(reporting(target, ASK_TOOL, {"questions": [question]}),
                      target, output_schema=schema)
    assert turn.structured["questions"] == [QUESTION]
    restored = request_body(target, "", [assistant(turn)], [], schema, False)["messages"]
    if target.protocol == "openai-compatible":
        sent = json.loads(restored[-2]["tool_calls"][0]["function"]["arguments"])
        with pytest.raises(DomainError, match="协议"):
            request_body(target, "", [assistant(turn)], [], {}, False)
    else:
        sent = restored[-2]["content"][0]["input"]
    assert sent == {"questions": [question]}

    for malformed in ({"questions": {}}, {"questions": [{**QUESTION, "options": {"bad": 1}}]}):
        invalid = parse_turn(reporting(target, ASK_TOOL, malformed), target, output_schema=schema)
        assert invalid.structured["summary"] == ""
        assert invalid.structured[REPORT_ISSUES]  # Where it broke, for the bounded repair.


@pytest.mark.parametrize("target", [minimax(), route("anthropic-native")])
def test_plain_text_finishes_on_first_verified_turn(target):
    host = Host([])
    engine = kernel(host)
    body = reply(target.protocol)
    if target.protocol == "anthropic-native":
        body["content"][0]["text"] = "你好！"
    else:
        body["choices"][0]["message"]["content"] = "<think>private</think>你好！"
    host.turns = iter([parse_turn(body, target, output_schema=engine.output_schema("main"))])
    result = pure_graph.execute(engine, scope(), goal="你好", checkpointer=InMemorySaver())
    assert result["output"]["summary"] == "你好！" and result["output"]["status"] == "completed"
    assert result["output"]["result"]["tool_count"] == 0  # Host.verify ran.
    assert len(host.prefixes) == 1


def test_search_rounds_hint_once_two_empty_batches_finish():
    class SearchHost(Host):
        def read(self, *_args):
            return {"items": []}

    def search(*ids):
        return ModelTurn(calls=tuple(ToolCall(id=i, name="evidence.search",
                                             arguments={"query": i}) for i in ids))

    host = SearchHost([search("a", "b"), search("c"), final()])
    result = pure_graph.execute(kernel(host), scope(), goal="找原件", checkpointer=InMemorySaver())
    assert result["output"]["status"] == "completed" and len(host.prefixes) == 3
    assert "retrieval_hint" not in str(host.captured_model_messages[1])
    hint = json.loads(host.captured_model_messages[2][-1]["content"])
    assert hint["turn"] == 2 and "连续 2 轮" in hint["retrieval_hint"]


def test_progress_uses_versioned_sources_and_interrupts_on_failed_or_incomplete_reads():
    call = ToolCall(id="r", name="assistant.search", arguments={"query": "词"})
    previous = {}

    def update(**value):
        nonlocal previous
        previous = retrieval_progress(previous, [call], {"r": value}, source_keys)
        return previous.get("zero_gain_rounds")

    def found(ref, revision):
        return {"items": [{"source_type": "doc", "source_id": "s", "source_revision": revision,
                           "citation_id": ref}], "coverage": {"status": "current"}}

    assert update(**found("a", 1)) == 0 and update(**found("b", 1)) == 1
    assert update(**found("c", 2)) == 0
    assert update(error={"code": "FORBIDDEN_SCOPE"}) is None
    assert update(**found("d", 2), truncated=True) is None
    assert update(items=[], coverage={"status": "partial"}) is None


def test_clarification_waits_for_human_and_reuses_answer_in_same_run():
    target = minimax()
    host = Host([])
    engine = kernel(host)
    schema = engine.output_schema("main")
    ask = reporting(target, ASK_TOOL, {"questions": [QUESTION]})
    host.turns = iter([parse_turn(ask, target, output_schema=schema),
                       ModelTurn(text="按车载工况讨论。")])
    bound, saver = scope(), InMemorySaver()
    paused = pure_graph.execute(engine, bound, goal="核对工况", checkpointer=saver)
    assert paused["__interrupt__"] and paused["output"]["status"] == "needs_input"
    resumed = pure_graph.execute(engine, bound, answer={"use": "车载"}, checkpointer=saver)
    assert resumed["output"]["summary"] == "按车载工况讨论。"
    human = json.loads(host.captured_model_messages[-1][-1]["content"])
    assert human["type"] == "human_answers" and human["answers"] == {"use": "车载"}


def test_plain_answer_cannot_bypass_grounding_or_be_used_after_a_business_read():
    from pdos_next.agent.kernel.graph import Budget
    from pdos_next.errors import DomainError

    class RevokedHost(Host):
        def verify(self, *_):
            raise DomainError("FORBIDDEN_SCOPE", "原引用已撤回。")

    host = RevokedHost([ModelTurn(text="不可展示")])
    engine = AgentKernel(host, default_registry(), budget=Budget(model_turns=1),
                         prompt=PromptCatalog().version(NATIVE_OUTPUT_VERSION))
    result = pure_graph.execute(engine, scope(), goal="继续")
    assert result["output"]["status"] == "partial" and "不可展示" not in result["output"]["summary"]
    read = ModelTurn(calls=(ToolCall(id="r", name="category.read", arguments={}),))
    host = Host([read, ModelTurn(text="待核验的事实"), final()])
    result = pure_graph.execute(kernel(host), scope(), goal="查阅品类资料")
    assert len(host.prefixes) == 3 and result["output"]["summary"] == "Synthetic verified"


def test_grounded_candidate_keeps_direct_and_history_text_on_verified_path():
    from pdos_next.agent.kernel.prompts import GROUNDED_REPLY_VERSION

    prompt = PromptCatalog().version(GROUNDED_REPLY_VERSION)
    read = ModelTurn(calls=(ToolCall(id="history", name="conversation.history", arguments={}),))
    class HistoryHost(Host):
        def read(self, *args):
            return {"turns": [{"goal": "客户指定北仑三号仓。"}]}

    for turns in ([ModelTurn(text="你好")], [read, ModelTurn(text="客户指定北仑三号仓。")]):
        host = HistoryHost(turns)
        engine = AgentKernel(host, default_registry(), prompt=prompt)
        result = pure_graph.execute(engine, scope(), goal="回忆对话")
        assert result["output"]["status"] == "completed"
        assert result["output"]["summary"] == turns[-1].text
        assert result["output"]["result"]["tool_count"] == len(turns) - 1
        assert len(host.prefixes) == len(turns)

    class FailedHistoryHost(Host):
        def read(self, *args):
            raise DomainError("SOURCE_UNAVAILABLE", "未能读取历史。")

    host = FailedHistoryHost([read, ModelTurn(text="未经核对"), final()])
    result = pure_graph.execute(AgentKernel(host, default_registry(), prompt=prompt),
                                scope(), goal="回忆对话")
    assert result["output"]["summary"] == "Synthetic verified" and len(host.prefixes) == 3


def test_grounded_candidate_anchor_is_an_m3_only_paired_wire_example():
    from pdos_next.agent.kernel.prompts import GROUNDED_REPLY_VERSION

    prompt = PromptCatalog().version(GROUNDED_REPLY_VERSION)
    engine = AgentKernel(Host([]), default_registry(), prompt=prompt)
    sent = arrange(state(), version=prompt.version, isolation="main")
    target, schema = minimax(), engine.output_schema("main")
    def send(target, allowed):
        return request_body(target, engine.system, sent, [], schema, False,
                            prompt_cache_allowed=allowed)
    wire = send(target, True)["messages"]
    index = next(i for i, msg in enumerate(wire) if msg["role"] == "assistant")
    call = wire[index]["tool_calls"][0]
    assert call["function"]["name"] == FINISH_TOOL and not wire[index]["content"]
    assert wire[index + 1]["tool_call_id"] == call["id"]
    assert json.loads(wire[index + 2]["content"])["type"] == "run_context"
    assert not any(msg["role"] == "assistant" for msg in sent)
    for body in (send(target, False), send(route("anthropic-native"), True),
                 send(route("openai-compatible"), True)):
        assert call["id"] not in json.dumps(body)


# D983: the cell shapes MiniMax-M3 wrote in the 2026-12-06 business simulation (runs
# 4e4b18bc, a5dc9ffc). Each run spent its three repairs on "status missing" and ended
# partial with the answer marked unverified.
DOLLAR_TEXT_CELLS = {"format": "cases", "rows": [{"cells": {
    "text": {"$text": "包装结构图：进行中"}, "status": {"$text": "recorded"}}}]}
FIELDS_AS_COLUMNS = {"format": "review", "rows": [{"cells": {
    "text": "底座图纸修改已开工。", "status": "recorded"}}]}


@pytest.mark.parametrize("target", [minimax(), route("anthropic-native")])
@pytest.mark.parametrize(("task_result", "issue"), [
    (DOLLAR_TEXT_CELLS, {"path": "result.assistant.task_result.rows.0.cells.status",
                         "type": "additionalProperties", "unexpected": ["$text"]}),
    (FIELDS_AS_COLUMNS, {"path": "result.assistant.task_result.rows.0.cells.status",
                         "type": "type", "expected": "object"}),
])
def test_invalid_report_names_the_field_it_broke_without_values(target, task_result, issue):
    schema = kernel().output_schema("main")
    args = {"status": "completed", "summary": "已生成任务候选。",
            "result": {"assistant": {"citation_ids": [], "task_result": task_result}}}
    turn = parse_turn(reporting(target, FINISH_TOOL, args), target, output_schema=schema)
    assert turn.structured["summary"] == "已生成任务候选。"
    issues = turn.structured[REPORT_ISSUES]
    assert any(issue.items() <= found.items() for found in issues), issues
    assert "包装结构图" not in json.dumps(issues, ensure_ascii=False)
    assert "底座图纸" not in json.dumps(issues, ensure_ascii=False)


def test_repair_message_names_the_broken_field_not_the_dropped_status():
    target = minimax()
    host = Host([])
    engine = kernel(host)
    args = {"status": "completed", "summary": "已生成任务候选。",
            "result": {"assistant": {"citation_ids": [], "task_result": DOLLAR_TEXT_CELLS}}}
    broken = parse_turn(reporting(target, FINISH_TOOL, args), target,
                        output_schema=engine.output_schema("main"))
    host.turns = iter([broken, final()])
    result = pure_graph.execute(engine, scope(), goal="生成任务候选", checkpointer=InMemorySaver())
    assert result["output"]["status"] == "completed"
    repair = host.captured_model_messages[1][-1]["content"]
    assert "字段核对错误" in repair
    assert "result.assistant.task_result.rows.0.cells.status" in repair
    assert "$text" in repair and '"path": "status"' not in repair
