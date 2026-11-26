"""P122 (D477): the main graph's last turn is for answering, and a result that only failed
the structure check keeps the model's own summary. Scripted host; no provider, no database.
"""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import (
    FINAL_TURN,
    TOOLS_SPENT,
    UNVERIFIED,
    AgentKernel,
    Budget,
)
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.errors import DomainError
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope

WITHHELD = "结果未通过完整核对。"


def read(identity="r"):
    return ModelTurn(calls=(ToolCall(id=identity, name="category.read", arguments={}),))


def asking(depends_on, *, summary="需要先确认范围。"):
    return ModelTurn(structured={
        "status": "needs_input", "summary": summary, "result": {}, "unfinished": ["核对范围"],
        "questions": [{"id": "q", "question": "哪个品类？", "why": "范围越具体越好找",
                       "options": [], "depends_on": depends_on}],
    })


def run(host, budget, *, prompt=None, **kwargs):
    # The node bodies under test are the ones the plugin path runs; only the wiring differs.
    return pure_graph.execute(
        AgentKernel(host, default_registry(), budget=budget, prompt=prompt),
        scope(**kwargs), goal="Synthetic question", checkpointer=InMemorySaver(),
        execution_key="final-turn")


def final_note():
    from pdos_next.agent.kernel.prompts import PromptCatalog
    from pdos_next.agent.kernel.wire_layout import typed

    return typed(PromptCatalog().active_version, "main", "server_instruction", "runtime_state",
                 {"instruction": FINAL_TURN}, legacy=FINAL_TURN)


def notes(host):
    return [[FINAL_TURN for message in messages if message == final_note()]
            for messages in host.captured_model_messages]


def test_only_the_last_turn_is_told_to_answer_and_the_prefix_does_not_change():
    host = Host([read(), final()])
    result = run(host, Budget(model_turns=2))
    assert result["output"]["status"] == "completed"
    assert notes(host) == [[], [FINAL_TURN]]
    assert host.captured_model_messages[1][-1] == final_note()
    assert host.prefixes[0] == host.prefixes[1]  # Same system prompt and tool definitions.


def test_a_tool_called_on_the_last_turn_is_not_run():
    host = Host([read(), read("ignored")])
    result = run(host, Budget(model_turns=2))
    assert result["output"]["status"] == "partial"
    assert result["output"]["summary"].startswith("运行预算已用完")
    # The first call ran; the one made on the last turn, against the note, did not.
    assert len(result["output"]["result"]["actions"]) == 1 and len(host.prefixes) == 2
    alone = Host([read()])
    result = run(alone, Budget(model_turns=1))
    assert result["output"]["result"]["actions"] == [] and len(alone.prefixes) == 1


def test_spent_tool_allowance_now_gets_one_turn_to_answer():
    host = Host([read(), final()])
    result = run(host, Budget(model_turns=5, tool_calls=1))
    assert result["output"]["status"] == "completed"
    assert result["output"]["summary"] == "Synthetic verified"
    assert notes(host) == [[], [FINAL_TURN]]


def test_calls_after_the_tool_allowance_is_spent_are_not_run():
    host = Host([read("first"), read("second")])
    result = run(host, Budget(model_turns=5, tool_calls=1))
    assert result["output"]["status"] == "partial"
    assert result["output"]["summary"].startswith("运行预算已用完")
    actions = result["output"]["result"]["actions"]
    assert len(actions) == 1 and len(host.prefixes) == 2  # The second call never ran.


def test_a_batch_over_the_tool_allowance_tells_the_model_each_call_did_not_run():
    # D597: the whole batch is refused, and every call in it still gets a result.
    both = ModelTurn(calls=tuple(
        ToolCall(id=identity, name="category.read", arguments={}) for identity in ("a", "b")))
    host = Host([both, final()])
    result = run(host, Budget(model_turns=5, tool_calls=1))
    assert result["output"]["status"] == "completed"
    assert result["output"]["result"]["tool_count"] == 0  # Neither call ran.
    sent = host.captured_model_messages[1]
    asked = [call["id"] for message in sent for call in message.get("tool_calls", [])]
    answers = {message["tool_call_id"]: json.loads(message["content"])
               for message in sent if message["role"] == "tool"}
    assert asked == ["a", "b"] and list(answers) == asked
    for value in answers.values():
        error = value["error"]
        assert error["code"] == "RATE_LIMITED" and error["message"] == TOOLS_SPENT
        assert error["detail"] == {"reason_key": "tool_allowance_spent",
                                   "reason": "MODEL_BUDGET_EXCEEDED"}
        assert error["next_step"]["action"] == "deliver_partial"
    assert sent[-1] == final_note()


def test_a_question_on_the_last_turn_becomes_an_unfinished_item_not_a_wait():
    host = Host([asking([])])
    result = run(host, Budget(model_turns=1))
    assert "__interrupt__" not in result
    output = result["output"]
    assert output["status"] == "partial" and output["questions"] == []
    assert output["summary"] == "需要先确认范围。"
    assert output["unfinished"] == ["核对范围", "待你确认：哪个品类？"]
    assert not any(event["type"] == "needs_input" for event in host.events)


def test_structure_failure_after_the_repairs_keeps_the_summary_marked_unverified():
    host = Host([asking(""), asking("")])
    result = run(host, Budget(validation_retries=1))
    output = result["output"]
    assert output["status"] == "partial" and len(host.prefixes) == 2
    assert output["summary"] == "需要先确认范围。" + UNVERIFIED
    assert "未经系统核对" in output["summary"]
    assert output["questions"] == [] and output["result"] == {"actions": []}
    assert output["unfinished"] == ["最终结构或引用尚未核对"]
    assert not any(event["type"] == "needs_input" for event in host.events)


def test_structure_failure_on_the_last_turn_keeps_the_summary_without_another_call():
    broken = ModelTurn(structured={"status": "completed", "summary": "查到两条记录。",
                                   "result": None, "questions": [], "unfinished": []})
    host = Host([broken])
    result = run(host, Budget(model_turns=1))
    assert len(host.prefixes) == 1
    assert result["output"]["summary"] == "查到两条记录。" + UNVERIFIED
    assert result["output"]["status"] == "partial"


@pytest.mark.parametrize("output", [{}, {"summary": "  "}, {"summary": ["不是文字"]}])
def test_without_a_usable_summary_the_result_is_withheld_as_before(output):
    host = Host([ModelTurn(structured={"status": "completed", "result": None, **output})])
    result = run(host, Budget(validation_retries=0))
    assert result["output"]["summary"] == WITHHELD


def test_a_result_rejected_by_reference_verification_is_still_withheld():
    class Rejecting(Host):
        def verify(self, _, result, tool_results):
            raise DomainError("MISSING_REQUIRED_EVIDENCE", "引用不在已核对台账里。")

    host = Rejecting([final()])
    result = run(host, Budget(validation_retries=0))
    assert result["output"]["summary"] == WITHHELD
    assert "Synthetic verified" not in result["output"]["summary"]


def test_isolated_children_keep_the_old_behaviour():
    told = Host([read(), final()])
    run(told, Budget(model_turns=2), isolation="research")
    assert notes(told) == [[], []]
    spent = Host([read(), final()])
    result = run(spent, Budget(model_turns=5, tool_calls=1), isolation="research")
    assert result["output"]["summary"].startswith("运行预算已用完") and len(spent.prefixes) == 1
    broken = Host([asking(""), asking("")])
    result = run(broken, Budget(validation_retries=1), isolation="research")
    assert result["output"]["summary"] == WITHHELD


ANSWER = "核对结论：没有查到 A12 项目的试产不良率数据。已检索当前品类的试产与测试记录，返回 0 条。"


def test_an_answer_written_as_plain_text_on_the_last_turn_is_kept_marked_unverified():
    # D617 (legacy 1.5.1, text_first_reply=False): no final-answer call, the answer is the
    # reply's text, and no turn is left to ask for the registered form.
    from pdos_next.agent.kernel.prompts import GROUNDED_REPLY_VERSION, PromptCatalog

    legacy = PromptCatalog().version(GROUNDED_REPLY_VERSION)
    host = Host([read(), ModelTurn(text=ANSWER)])
    result = run(host, Budget(model_turns=2), prompt=legacy)
    output = result["output"]
    assert len(host.prefixes) == 2  # No further model call.
    assert output["status"] == "partial"
    assert output["summary"] == ANSWER + UNVERIFIED
    assert output["questions"] == [] and len(output["result"]["actions"]) == 1
    assert output["unfinished"] == ["最终结构或引用尚未核对"]


def test_plain_text_beside_a_call_on_the_last_turn_is_not_taken_as_the_answer():
    # Text sent with a tool call introduces the call; the call is not run and the text
    # answers nothing.
    aside = ModelTurn(text="我再查一下制造文档。", calls=read("ignored").calls)
    result = run(Host([aside]), Budget(model_turns=1))
    assert result["output"]["summary"].startswith("运行预算已用完")


def test_plain_text_before_the_last_turn_still_gets_another_turn():
    # Under legacy 1.5.1 (text_first_reply=False), plain text after a business tool call
    # before the last turn still gets another turn to emit pdos_agent_output.
    from pdos_next.agent.kernel.prompts import GROUNDED_REPLY_VERSION, PromptCatalog

    legacy = PromptCatalog().version(GROUNDED_REPLY_VERSION)
    host = Host([read(), ModelTurn(text="我先整理一下查到的结果。"), final()])
    result = run(host, Budget(model_turns=4), prompt=legacy)
    assert result["output"]["status"] == "completed" and len(host.prefixes) == 3
    assert UNVERIFIED not in result["output"]["summary"]


def test_active_text_first_prompt_completes_plain_text_directly_after_read():
    # P203 / 2.0.1-p0-draft (text_first_reply=True): plain text after a read tool
    # completes directly without spending an extra turn on pdos_agent_output.
    host = Host([read(), ModelTurn(text=ANSWER)])
    result = run(host, Budget(model_turns=4))
    assert result["output"]["status"] == "completed" and len(host.prefixes) == 2
    assert result["output"]["summary"] == ANSWER
    assert UNVERIFIED not in result["output"]["summary"]


def test_an_empty_reply_on_the_last_turn_keeps_the_budget_message():
    result = run(Host([ModelTurn(text="  \n")]), Budget(model_turns=1))
    assert result["output"]["summary"].startswith("运行预算已用完")


def test_a_child_task_does_not_keep_plain_text_as_its_result():
    # Isolated subgraphs return data to the main graph, not an answer to a person.
    result = run(Host([ModelTurn(text=ANSWER)]), Budget(model_turns=1), isolation="research")
    assert UNVERIFIED not in result["output"]["summary"]
