"""Capability limits found early, and failures that say why (11-16, 11-19, 11-20)."""

import json
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from temporalio.exceptions import ActivityError, ApplicationError, RetryState

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import (
    FINAL_TURN_STALLED,
    STALLED_STOP,
    AgentKernel,
)
from pdos_next.agent.kernel.skills import SkillCatalog
from pdos_next.agent.kernel.tool_failures import classify
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.session.run_failure import describe
from pdos_next.errors import DomainError
from pdos_next.workflows.graph_nodes import failure_detail
from pdos_next.workflows.graph_runtime import stop_failure
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope


class SearchHost(Host):
    """Every search is complete and current, and finds nothing."""

    def read(self, *_args):
        return {"items": []}

    def model(self, scope_, **kwargs):
        turn = super().model(scope_, **kwargs)
        if isinstance(turn, Exception):
            raise turn
        return turn


def search(identity):
    return ModelTurn(
        calls=(ToolCall(id=identity, name="evidence.search", arguments={"query": identity}),)
    )


def execute(host, budget=None):
    return pure_graph.execute(
        AgentKernel(host, default_registry(), budget=budget),
        scope(),
        goal="找 A12 的试产不良率",
        checkpointer=InMemorySaver(),
    )


def told(messages, text):
    return any(text in str(message.get("content")) for message in messages)


def test_three_rounds_without_a_new_source_make_the_next_turn_the_last():
    # 11-20: 4 of 26 no-result questions searched until the 12-turn budget ran out.
    host = SearchHost([search("a"), search("b"), search("c"), final()])
    result = execute(host)
    assert result["output"]["status"] == "completed" and len(host.prefixes) == 4
    assert not any(told(sent, "连续几轮查找") for sent in host.captured_model_messages[:3])
    assert told(host.captured_model_messages[3], FINAL_TURN_STALLED[:20])


def test_a_search_on_the_stalled_last_turn_is_not_run_and_says_why():
    host = SearchHost([search("a"), search("b"), search("c"), search("d")])
    result = execute(host)
    assert len(host.prefixes) == 4 and result["output"]["status"] == "partial"
    assert result["output"]["summary"] == STALLED_STOP


def test_a_new_source_resets_the_count():
    class Finding(SearchHost):
        def read(self, _scope, _spec, arguments, _intent):
            if arguments["query"] == "b":
                return {
                    "items": [
                        {
                            "source_type": "doc",
                            "source_id": "s",
                            "source_revision": 1,
                            "citation_id": "c1",
                        }
                    ],
                    "coverage": {"status": "current"},
                }
            return {"items": []}

    host = Finding([search("a"), search("b"), search("c"), search("d"), final()])
    result = execute(host)
    assert result["output"]["status"] == "completed" and len(host.prefixes) == 5


def test_rounds_mixing_empty_failed_and_repeated_reads_still_count_as_learning_nothing():
    # 11-22 real runs: an empty search next to a failed one or a read reset the count,
    # so a no-result question still used 9-11 model calls.
    class Mixed(SearchHost):
        def read(self, _scope, spec, arguments, _intent):
            if spec.name == "evidence.search" and arguments["query"] == "b":
                return {"error": {"code": "SOURCE_UNAVAILABLE", "message": "synthetic"}}
            if spec.name == "category.read":
                return {"category": {"name": "合成品类"}}
            return {"items": []}

    def mixed(identity):
        return ModelTurn(calls=(
            ToolCall(id=identity, name="evidence.search", arguments={"query": identity}),
            ToolCall(id=identity + "-read", name="category.read", arguments={}),
        ))

    # Round 1 learns the category (new); rounds 2-4 learn nothing; turn 5 is the last.
    host = Mixed([mixed("a"), mixed("b"), mixed("c"), mixed("d"), final()])
    result = execute(host)
    assert result["output"]["status"] == "completed" and len(host.prefixes) == 5
    assert told(host.captured_model_messages[4], FINAL_TURN_STALLED[:20])
    assert not any(told(sent, "连续几轮查找") for sent in host.captured_model_messages[:4])


@pytest.mark.parametrize(
    "reason, text",
    [
        ("PERSONAL_BUDGET_EXHAUSTED", "个人模型预算"),
        ("RUN_BUDGET_EXHAUSTED", "本次运行的 token 额度已用完"),
        ("MODEL_PROVIDER_RATE_LIMITED", "模型服务暂时限流"),
        # P185: the gateway asked again and still had no usable reply. The run keeps
        # what it did instead of waiting on a reconciliation that learns nothing.
        ("MODEL_REPLY_UNAVAILABLE", "模型服务连续几次中断"),
    ],
)
def test_each_budget_stop_says_what_ran_out(reason, text):
    # 11-16: a spent personal budget read "服务限流或运行预算不足".
    host = SearchHost([DomainError(reason, "synthetic")])
    output = execute(host)["output"]
    assert output["status"] == "partial" and text in output["summary"]
    assert "服务限流或运行预算不足" not in output["summary"]
    assert output["result"]["stopped_by"] == reason


def test_a_skill_the_tenant_has_not_enabled_is_named_and_stops_the_model():
    catalog = SkillCatalog()
    key = catalog.index[0]["key"]
    with pytest.raises(DomainError) as refused:
        catalog.load(key, None, lambda *_: False)
    error = refused.value
    assert error.code == "FORBIDDEN_SCOPE" and error.reason == "SKILL_NOT_ENABLED"
    assert key in error.message
    action, hint = classify(error.payload())
    assert action == "stop" and "技能与资格" in hint
    with pytest.raises(DomainError) as unknown:
        catalog.load("no_such_skill", None, lambda *_: True)
    assert classify(unknown.value.payload())[0] == "change_approach"


@pytest.mark.parametrize(
    "reason, action",
    [
        ("PERSONAL_BUDGET_EXHAUSTED", "deliver_partial"),
        ("RUN_BUDGET_EXHAUSTED", "deliver_partial"),
        ("PERSONAL_BUDGET_MISSING", "needs_person"),
        ("MODEL_PROVIDER_RATE_LIMITED", "retry_once"),
    ],
)
def test_spent_budgets_are_not_retried(reason, action):
    assert classify(DomainError(reason, "synthetic").payload())[0] == action


def node_error(error, activity_type="xiaopai-main.model"):
    cause = ApplicationError(
        "执行节点未通过服务器核对。", failure_detail(error), type=error.code, non_retryable=True
    )
    stopped = ActivityError(
        "activity failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="test",
        activity_type=activity_type,
        activity_id="1",
        retry_state=RetryState.NON_RETRYABLE_FAILURE,
    )
    stopped.__cause__ = cause
    return stopped


def test_the_failed_node_reason_stage_and_message_reach_the_close_reference():
    # 11-19: the node wrapper replaced every reason with one generic sentence.
    error = DomainError("PERSONAL_BUDGET_MISSING", "你还没有可用的个人模型预算。")
    assert stop_failure(node_error(error)) == {
        "failure_reason": "PERSONAL_BUDGET_MISSING",
        "failure_message": "你还没有可用的个人模型预算。",
        "failure_stage": "model",
    }
    odd = node_error(DomainError("VALIDATION_FAILED", "x"), activity_type="Not A Node")
    assert "failure_stage" not in stop_failure(odd)


def run_row(state="failed", error_code="SOURCE_UNAVAILABLE", failure=None):
    return SimpleNamespace(
        state=state, error_code=error_code, result={"failure": failure} if failure else None
    )


def test_a_failed_run_says_why_where_and_what_to_do():
    view = describe(
        run_row(
            failure={
                "reason": "PERSONAL_BUDGET_MISSING",
                "stage": "model",
                "message": "你还没有可用的个人模型预算。",
            }
        )
    )
    assert view["cause"] == "你还没有可用的个人模型预算。" and view["stage_label"] == "调用模型"
    assert "租户管理员" in view["next_step"] and view["retry"] is False
    skill = describe(
        run_row(
            error_code="FORBIDDEN_SCOPE",
            failure={
                "reason": "SKILL_NOT_ENABLED",
                "message": "技能「category_framing」（澄清）未在当前租户与范围启用。",
            },
        )
    )
    assert "category_framing" in skill["cause"] and "技能与资格" in skill["next_step"]
    # Older runs carry the category alone, and a server message beats the category text.
    assert describe(run_row(error_code="RATE_LIMITED"))["retry"] is True
    assert (
        describe(run_row(failure={"message": "原件扫描尚未完成。"}))["cause"]
        == "原件扫描尚未完成。"
    )
    assert describe(run_row(failure={"stage": "../etc"}))["stage"] is None
    assert describe(run_row(state="partial")) is None
    json.dumps(describe(run_row()), ensure_ascii=False)


def test_empty_listings_of_any_shape_teach_nothing_and_a_repeated_read_is_not_new():
    # 11-22 batch 2: {"tools": []} or {"turns": []} counted as new and reset the count.
    from pdos_next.agent.kernel.context_runtime import idle_progress

    def round_(progress, *values):
        calls = [ToolCall(id=str(i), name="x.read", arguments={}) for i in range(len(values))]
        return idle_progress(progress, calls, {str(i): v for i, v in enumerate(values)}, None)

    progress = round_({}, {"tools": [], "next_cursor": None}, {"error": {"code": "X"}})
    progress = round_(progress, {"turns": [], "root_goal": "目标"})
    assert progress["idle_rounds"] == 2
    progress = round_(progress, {"category": {"name": "A"}})
    assert progress["idle_rounds"] == 0
    progress = round_(progress, {"category": {"name": "A"}})
    assert progress["idle_rounds"] == 1


def opening(monkeypatch, refusal, *, owned=True, close=None):
    """open() over a stub _open that refuses after (or before) the envelope matched."""
    from pdos_next.agent.session.graph_activities import KEYS, GraphRunActivities

    runs = GraphRunActivities(SimpleNamespace())
    closed = []

    def refuse(reference, found):
        if owned:
            found.append(True)
        raise refusal

    def record(reference):
        closed.append(reference)
        if close is not None:
            raise close
        return {"run_id": reference["subject_id"], "status": "failed",
                "error_code": reference["error_code"]}

    monkeypatch.setattr(runs, "_open", refuse)
    monkeypatch.setattr(runs, "close", record)
    reference = {key: "00000000-0000-0000-0000-000000000001" for key in KEYS}
    return runs, {**reference, "kind": "any"}, closed


def test_a_refusal_at_open_closes_the_run_with_its_reason_at_stage_open(monkeypatch):
    # Before: open's refusal failed the workflow and left the run queued, with no reason.
    refusal = DomainError("FORBIDDEN_SCOPE", "运行与已确认规则不一致。")
    runs, reference, closed = opening(monkeypatch, refusal)
    assert runs.open(reference) == {
        "run_id": reference["subject_id"], "status": "failed", "error_code": "FORBIDDEN_SCOPE",
    }
    sent, = closed
    assert "kind" not in sent and sent["error_code"] == "FORBIDDEN_SCOPE"
    assert (sent["failure_reason"], sent["failure_stage"], sent["failure_message"]) == (
        "FORBIDDEN_SCOPE", "open", "运行与已确认规则不一致。",
    )
    view = describe(run_row(error_code="FORBIDDEN_SCOPE", failure={
        "reason": sent["failure_reason"], "stage": sent["failure_stage"],
        "message": sent["failure_message"],
    }))
    assert view["stage_label"] == "启动运行" and view["cause"] == "运行与已确认规则不一致。"
    assert view["retry"] is False


def test_an_envelope_that_is_not_the_runs_own_leaves_the_run_untouched(monkeypatch):
    refusal = DomainError("FORBIDDEN_SCOPE", "工作信封不属于当前运行。")
    runs, reference, closed = opening(monkeypatch, refusal, owned=False)
    with pytest.raises(ApplicationError) as raised:
        runs.open(reference)
    assert raised.value.type == "FORBIDDEN_SCOPE" and raised.value.non_retryable
    assert closed == []


def test_a_close_that_is_refused_too_keeps_the_original_refusal(monkeypatch):
    refusal = DomainError("FORBIDDEN_SCOPE", "品类运行授权失效。")
    refused = ApplicationError("运行不可用。", type="FORBIDDEN_SCOPE", non_retryable=True)
    runs, reference, closed = opening(monkeypatch, refusal, close=refused)
    with pytest.raises(ApplicationError) as raised:
        runs.open(reference)
    assert raised.value.message == "品类运行授权失效。" and len(closed) == 1
