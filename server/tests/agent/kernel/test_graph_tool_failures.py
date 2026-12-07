"""D479: a tool that fails must neither end the run early nor leave it shown as completed."""

import json
from types import SimpleNamespace

import pytest

from pdos_next.agent.domain_bindings import domain_adapter
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.read_failures import NOTE, attach
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.errors import DomainError
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope


def run(host, goal="Synthetic tool failure"):
    return pure_graph.execute(AgentKernel(host, default_registry()), scope(), goal=goal)


def tool_answers(host, turn=1):
    return {
        msg["tool_call_id"]: json.loads(msg["content"])
        for msg in host.captured_model_messages[turn] if msg["role"] == "tool"
    }


def test_unregistered_tool_name_is_a_tool_error_and_the_rest_of_the_batch_still_runs():
    host = Host([
        ModelTurn(calls=(
            ToolCall(id="known", name="category.read", arguments={}),
            ToolCall(id="made-up", name="category.lookup_everything", arguments={}),
        )),
        final(),
    ])
    result = run(host)
    answers = tool_answers(host)
    assert answers["known"]["actual"] == "category.read"
    assert answers["made-up"]["error"]["code"] == "FORBIDDEN_SCOPE"
    assert answers["made-up"]["error"]["detail"]["reason_key"] == "tool_not_registered"
    assert result["output"]["status"] == "completed"
    recorded = {item["tool"]: item for item in result["tool_results"]}
    # Nothing ran for the made-up name: its entry is only the server's refusal.
    assert recorded["category.lookup_everything"]["tier"] == "READ"
    assert recorded["category.lookup_everything"]["value"] == answers["made-up"]


def test_only_unregistered_names_still_reach_the_model_as_errors():
    host = Host([
        ModelTurn(calls=(ToolCall(id="a", name="nope.one", arguments={}),
                         ToolCall(id="b", name="nope.two", arguments={}))),
        final(),
    ])
    result = run(host)
    assert {v["error"]["code"] for v in tool_answers(host).values()} == {"FORBIDDEN_SCOPE"}
    assert result["output"]["status"] == "completed"
    assert result["tools_used"] == 2


class FailingRead(Host):
    """``category.read`` fails with the given codes in order, then succeeds."""

    def __init__(self, turns, codes):
        super().__init__(turns)
        self.codes = list(codes)

    def read(self, _, spec, arguments, intent_key):
        if spec.name == "category.read" and self.codes:
            code = self.codes.pop(0)
            if code:
                raise DomainError(code, "Synthetic read failure")
        return {"actual": spec.name}


def read_turn(identity="r"):
    return ModelTurn(calls=(ToolCall(id=identity, name="category.read", arguments={}),))


@pytest.mark.parametrize("code", ["SOURCE_UNAVAILABLE", "SOURCE_STALE"])
def test_a_read_that_never_succeeded_cannot_be_reported_as_completed(code):
    host = FailingRead([read_turn(), final()], [code])
    output = run(host)["output"]
    assert output["status"] == "partial"
    assert output["unfinished"] == [NOTE.format(tools="category.read")]
    assert output["summary"] == "Synthetic verified"  # The model's own text is kept.


def test_a_later_successful_read_of_the_same_tool_clears_the_failure():
    host = FailingRead([read_turn("first"), read_turn("second"), final()],
                       ["SOURCE_UNAVAILABLE", None])
    output = run(host)["output"]
    assert output["status"] == "completed" and output["unfinished"] == []


def test_a_refusal_the_model_caused_itself_does_not_downgrade_the_result():
    host = FailingRead([read_turn(), final()], ["FORBIDDEN_SCOPE"])
    assert run(host)["output"]["status"] == "completed"


def test_attach_leaves_non_completed_results_and_writes_alone():
    failed = {"tool": "memory.search", "tier": "READ",
              "value": {"error": {"code": "SOURCE_UNAVAILABLE"}}}
    asked = {"status": "needs_input", "summary": "s", "result": {}, "questions": [],
             "unfinished": []}
    assert attach(asked, [failed]) == asked
    done = {**asked, "status": "completed"}
    write = {**failed, "tool": "work.task.create", "tier": "T1"}
    assert attach(done, [write]) == done
    assert attach(done, [failed])["unfinished"] == [NOTE.format(tools="memory.search")]
    assert done["unfinished"] == []  # The input is not modified.


def test_wrong_write_arguments_are_a_tool_error_with_the_failing_fields(monkeypatch):
    monkeypatch.setattr(domain_adapter, "check_run_binding", lambda run, scope: None)
    run_row = SimpleNamespace(product_id=None, proposal_id=None, project_id=None)
    session = SimpleNamespace(get=lambda model, identity: run_row)
    commands = domain_adapter.DomainCommands(None, catalog=None, registry=None, route=None)
    with pytest.raises(DomainError) as refused:
        commands.command(session, scope(), "work.task.create", {"title": ["not text"]}, "intent")
    assert refused.value.code == "VALIDATION_FAILED"
    paths = {field["path"] for field in refused.value.detail["fields"]}
    assert "title" in paths and "project_id" in paths


# D246: each failure tells the model what to do next, and a repeated one says stop.

def step(host, turn=1, identity="r"):
    return tool_answers(host, turn)[identity]["error"]["next_step"]


@pytest.mark.parametrize(("reason", "code", "action"), [
    ("MODEL_BUDGET_EXCEEDED", "RATE_LIMITED", "deliver_partial"),
    ("SOURCE_UNAVAILABLE", "SOURCE_UNAVAILABLE", "retry_once"),
    ("FORBIDDEN_SCOPE", "FORBIDDEN_SCOPE", "respect_boundary"),
    ("INVALID_PAYLOAD", "VALIDATION_FAILED", "fix_arguments"),
    ("SOURCE_STALE", "SOURCE_STALE", "reread"),
])
def test_the_public_code_stays_and_the_model_is_told_the_next_step(reason, code, action):
    host = FailingRead([read_turn(), final()], [reason])
    result = run(host)
    error = tool_answers(host)["r"]["error"]
    assert error["code"] == code and error["detail"]["reason"] == reason
    assert error["next_step"]["action"] == action and error["next_step"]["hint"]
    # What the run records is what the model saw.
    assert result["tool_results"][0]["value"]["error"] == error


def test_a_transient_failure_gets_one_retry_then_the_model_is_told_to_stop():
    host = FailingRead([read_turn("first"), read_turn("second"), final()],
                       ["SOURCE_UNAVAILABLE", "SOURCE_UNAVAILABLE"])
    run(host)
    first = step(host, 1, "first")
    assert first["action"] == "retry_once" and "failures" not in first
    second = step(host, 2, "second")
    assert second["action"] == "stop" and second["failures"] == 2
    assert "category.read" in second["hint"]


def test_a_success_in_between_resets_the_count():
    host = FailingRead(
        [read_turn("a"), read_turn("b"), read_turn("c"), final()],
        ["SOURCE_UNAVAILABLE", None, "SOURCE_UNAVAILABLE"],
    )
    run(host)
    assert step(host, 3, "c") == {"action": "retry_once", "hint": step(host, 1, "a")["hint"]}


def test_an_unregistered_name_is_told_to_use_the_disclosed_tools():
    host = Host([ModelTurn(calls=(ToolCall(id="x", name="nope.one", arguments={}),)), final()])
    run(host)
    assert step(host, 1, "x")["action"] == "change_approach"


def test_classify_uses_the_reason_where_the_category_misleads():
    from pdos_next.agent.domain_bindings.tool_recovery import CITATION_HINT, classify

    citation = {"code": "FORBIDDEN_SCOPE",
                "detail": {"reason": "FORBIDDEN_SCOPE", "reason_key": "assistant_unknown_citation"}}
    assert classify(citation) == ("fix_arguments", CITATION_HINT)
    # D838: no enterprise citation was ever issued; point at the research results instead.
    unissued = {"code": "FORBIDDEN_SCOPE",
                "detail": {"reason_key": "assistant_citation_not_issued"}}
    action, hint = classify(unissued)
    assert action == "change_approach" and "research.fanout" in hint
    skill = {"code": "FORBIDDEN_SCOPE", "detail": {"reason_key": "write_skill_required"}}
    assert classify(skill)[0] == "fix_arguments"
    assert classify({"code": "INTERNAL_ERROR", "detail": {}})[0] == "stop"
    assert classify({"code": "RATE_LIMITED", "detail": {"reason": "RATE_LIMITED"}})[0] \
        == "retry_once"


def test_an_unknown_parameter_version_says_which_field_to_use():
    """D745: the model retried the version row's id unchanged after a 'transient' hint."""
    from pdos_next.agent.domain_bindings.tool_recovery import classify

    error = {"code": "SOURCE_UNAVAILABLE", "detail": {"reason": "parameter_unreadable"}}
    action, hint = classify(error)
    assert action == "fix_arguments" and "parameter_id" in hint and "不是该项的 id" in hint
    other = {"code": "SOURCE_UNAVAILABLE", "detail": {"reason": "source_offline"}}
    assert classify(other)[0] == "retry_once"


def test_fixable_arguments_get_two_attempts_and_other_tools_do_not_count():
    from pdos_next.agent.kernel.tool_failures import annotate

    bad = {"error": {"code": "VALIDATION_FAILED", "detail": {"reason": "INVALID_PAYLOAD"}}}
    history = []
    actions = []
    for tool in ("a.read", "b.read", "a.read", "a.read"):
        value = annotate(bad, tool, history)
        history.append({"tool": tool, "value": value})
        actions.append(value["error"]["next_step"]["action"])
    assert actions == ["fix_arguments", "fix_arguments", "fix_arguments", "stop"]
    assert annotate({"ok": True}, "a.read", history) == {"ok": True}
    assert "next_step" not in bad["error"]  # The input is not modified.


# D681 (11-25, run 993ff345): the server's replies to work.plan.apply, shapes as recorded.
MALFORMED = {"error": {"code": "VALIDATION_FAILED", "detail": {
    "fields": [{"path": "draft.reason", "type": "missing", "message": "Field required"}],
    "reason": "VALIDATION_FAILED"}}}
REFUSED = {"error": {"code": "VALIDATION_FAILED", "detail": {
    "framework_id": "framework", "framework_revision": 2,
    "issues": [{"code": "MILESTONE_EXIT_NOT_COVERED", "key": "dvt"}],
    "reason": "VALIDATION_FAILED"}}}


def plan_apply_steps(results):
    from pdos_next.agent.domain_bindings.tool_recovery import classify
    from pdos_next.agent.kernel.tool_failures import annotate

    history, steps = [], []
    for result in results:
        value = annotate(result, "work.plan.apply", history, classifier=classify)
        history.append({"tool": "work.plan.apply", "value": value})
        steps.append(value["error"]["next_step"])
    return steps


def test_two_malformed_calls_leave_the_framework_correction_open():
    """D681: two schema failures, then the framework check: the model may still correct."""
    steps = plan_apply_steps([MALFORMED, MALFORMED, REFUSED])
    assert [item["action"] for item in steps] == ["fix_arguments"] * 3
    assert steps[1]["failures"] == 2 and "failures" not in steps[2]


def test_three_framework_refusals_in_a_row_stop():
    steps = plan_apply_steps([REFUSED, REFUSED, REFUSED])
    assert [item["action"] for item in steps] == ["fix_arguments", "fix_arguments", "stop"]
    assert steps[2]["failures"] == 3 and "work.plan.apply" in steps[2]["hint"]


def test_three_malformed_calls_in_a_row_still_stop():
    steps = plan_apply_steps([MALFORMED, MALFORMED, MALFORMED])
    assert [item["action"] for item in steps] == ["fix_arguments", "fix_arguments", "stop"]
    assert steps[2]["failures"] == 3


def test_a_refusal_in_between_does_not_clear_the_malformed_count():
    steps = plan_apply_steps([MALFORMED, MALFORMED, REFUSED, MALFORMED])
    assert [item["action"] for item in steps] == ["fix_arguments"] * 3 + ["stop"]
    assert steps[3]["failures"] == 3 and "合计" not in steps[3]["hint"]


def test_alternating_kinds_stop_at_five_fixable_failures_in_all():
    steps = plan_apply_steps([MALFORMED, REFUSED, MALFORMED, REFUSED, MALFORMED])
    # Neither kind has reached three by the fourth, so the model may still correct.
    assert [item["action"] for item in steps] == ["fix_arguments"] * 4 + ["stop"]
    assert steps[4]["failures"] == 5 and "合计" in steps[4]["hint"]


def test_a_success_clears_both_counts_and_the_total():
    from pdos_next.agent.domain_bindings.tool_recovery import classify
    from pdos_next.agent.kernel.tool_failures import annotate

    history = []
    for result in (MALFORMED, MALFORMED, REFUSED, REFUSED):
        history.append({"tool": "work.plan.apply",
                        "value": annotate(result, "work.plan.apply", history, classifier=classify)})
    history.append({"tool": "work.plan.apply", "value": {"ok": True}})
    step = annotate(MALFORMED, "work.plan.apply", history, classifier=classify)["error"][
        "next_step"]
    assert step["action"] == "fix_arguments" and "failures" not in step


# D834: every failed call leaves a ``tool_failed`` event with codes only, so failure
# rates can be counted per tool from run records.

def failures(host):
    return [event for event in host.events if event["type"] == "tool_failed"]


def test_a_failed_read_is_recorded_with_its_code_and_next_step_but_no_message():
    host = FailingRead([read_turn("first"), read_turn("second"), final()],
                       ["SOURCE_UNAVAILABLE", "SOURCE_UNAVAILABLE"])
    run(host)
    first, second = failures(host)
    assert first == {"type": "tool_failed", "tool": "category.read", "call_id": "first",
                     "code": "SOURCE_UNAVAILABLE", "next_step": "retry_once"}
    assert second["next_step"] == "stop" and second["failures"] == 2
    assert all("message" not in event and "hint" not in event for event in failures(host))


def test_a_refused_unregistered_name_is_recorded_though_nothing_started():
    host = Host([ModelTurn(calls=(ToolCall(id="known", name="category.read", arguments={}),
                                  ToolCall(id="x", name="nope.one", arguments={}))),
                 final()])
    run(host)
    (event,) = failures(host)
    assert event["tool"] == "nope.one" and event["code"] == "FORBIDDEN_SCOPE"
    assert event["reason_key"] == "tool_not_registered"
    assert not any(e["type"] == "tool_started" and e["call_id"] == "x" for e in host.events)


def test_malformed_arguments_are_told_apart_from_a_domain_refusal():
    from pdos_next.agent.kernel.tool_failures import failure_event
    schema = {"error": {"code": "VALIDATION_FAILED", "message": "secret text",
                        "detail": {"fields": [
                            {"path": "title", "type": "string_type", "message": "secret"},
                            {"path": "bad key!", "type": "extra_forbidden"}]},
                        "next_step": {"action": "fix_arguments", "hint": "..."}}}
    domain = {"error": {"code": "VALIDATION_FAILED", "detail": {"reason_key": "bad state"},
                        "next_step": {"action": "fix_arguments"}}}
    assert failure_event("c", "workspace.inspect", schema, target="category.read") == {
        "type": "tool_failed", "tool": "workspace.inspect", "call_id": "c",
        "target": "category.read", "code": "VALIDATION_FAILED",
        "next_step": "fix_arguments", "origin": "arguments", "fields": ["title:string_type"]}
    # A reason that is not a plain key is dropped rather than stored as free text.
    event = failure_event("c", "work.task.create", domain)
    assert event["origin"] == "domain" and "reason_key" not in event
    assert failure_event("c", "category.read", {"actual": "ok"}) is None
    # A domain service names its reason in ``reason``; one that only repeats the code is not.
    knowledge = {"error": {"code": "SOURCE_UNAVAILABLE",
                           "detail": {"reason": "knowledge_unreadable"}}}
    assert failure_event("c", "proposal.create", knowledge)["reason_key"] == "knowledge_unreadable"
    provider = {"error": {"code": "SOURCE_UNAVAILABLE",
                          "detail": {"provider_reason": "PROVIDER_REJECTED"}}}
    assert failure_event("c", "research.fanout", provider)["provider_reason"] == "PROVIDER_REJECTED"
    plain = {"error": {"code": "SOURCE_UNAVAILABLE", "detail": {"reason": "SOURCE_UNAVAILABLE"}}}
    assert "reason_key" not in failure_event("c", "category.read", plain)
