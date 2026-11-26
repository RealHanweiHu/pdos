"""One reduction batch per overflow (D591). Synthetic mechanisms, not golden cases.

The graph checkpoints the admitted messages, so each call below starts from what the
previous call was admitted with, as the main graph does.
"""

import json
import math
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from pdos_next.agent.kernel.context_runtime import encoded
from pdos_next.agent.session.context_admission import fit_messages
from pdos_next.agent.session.context_cleanup import cleanup_tools
from pdos_next.agent.session.context_observability import call_metrics
from pdos_next.agent.session.process_view import public_context_metrics
from tests.agent.kernel.test_gateway import configured_route

GOAL = "第{}轮用户原话，必须逐字保留"
CONSTRAINT = "只看 D16，不看其它型号。" * 20


def route():
    # F = 12,000 - (1,000 + 4,000) = 7,000, so one batch owes at least 1,400.
    return replace(configured_route(), context_window_tokens=12_000, max_output_tokens=1_000)


def envelope(*, turns=10, summary=400, context=None):
    return [{"role": "user", "content": json.dumps({
        "goal": "本轮问题原话", "context_ref": str(uuid4()), "context": {
            "work_state": {"constraints": [{"text": CONSTRAINT}],
                           "focus_objects": [{"kind": "artifact", "id": "fixed"}]},
            "conversation": {"turns": [
                {"run_id": f"run-{index}", "goal": GOAL.format(index),
                 "historical_outcome": {"summary": "答" * summary}}
                for index in range(turns)
            ]},
            **(context or {}),
        },
    }, ensure_ascii=False)}]


def tool_round(index, value, name="category.read"):
    return [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": f"call-{index}", "name": name, "arguments": {}},
        ]},
        {"role": "tool", "tool_call_id": f"call-{index}", "content": encoded(value)},
    ]


def receipt(size):
    """Proof-bearing, so the tool pass can never clean it."""
    return {"receipt_id": str(uuid4()), "body": "证" * size}


def compact(name, value):
    handle = "synthetic-controlled:" + value["label"]
    return {"omitted": True, "result_handle": handle, "read_more": {
        "tool": "result.read", "arguments": {"handle": handle, "page": 1},
    }}


def fit(state, **options):
    return fit_messages(route(), "fixed", [], state, compact_tool=compact,
                        allow_envelope=True, **options)


def context_of(state):
    return json.loads(state[0]["content"])["context"]


def run_calls(state, rounds, *, size=240):
    """Each call adds one finished tool round; returns per-call (first message, budget)."""
    observed = []
    for index in range(rounds):
        state = [*state, *tool_round(index, receipt(size))]
        state, budget = fit(state)
        observed.append((state[0], budget))
    return state, observed


def test_a_growing_run_rewrites_the_first_message_once_not_on_every_call():
    start = envelope()
    state, observed = run_calls(start, 12)
    rewritten = [index for index, (first, _) in enumerate(observed)
                 if first != (observed[index - 1][0] if index else start[0])]
    assert rewritten, "the fixture must exceed the focus budget"
    first = rewritten[0]
    cleanup = observed[first][1]["cleanup"]
    assert cleanup["triggered"] and cleanup["applied"]
    assert cleanup["reason"] == "minimum_reached" and cleanup["replaced_results"] == 0
    assert cleanup["minimum_tokens"] == math.ceil(.2 * observed[first][1]["focus"]) == 1_400
    assert cleanup["saved_tokens"] >= cleanup["minimum_tokens"]
    assert cleanup["before_tokens"] - cleanup["after_tokens"] == cleanup["saved_tokens"]
    assert cleanup["cache_invalidation_from_message"] == 0
    # Each round adds about 300 tokens, so a 1,400 batch must cover the next three calls.
    for index in range(first + 1, first + 4):
        assert observed[index][0] == observed[first][0]
        assert observed[index][1]["cleanup"] == {
            "triggered": False, "applied": False, "reason": "within_focus",
        }
        assert observed[index][1]["reductions"] == []
    # Twelve calls of 300 tokens cannot need more than three batches of 1,400.
    assert len(rewritten) <= 3


def test_batch_keeps_the_fixed_order_and_everything_that_must_survive():
    start = envelope(context={
        "memory": {"episodes": [{"title": "目录" * 50}]},
        "personal_memory": {"constraints": [{"text": "个人约束", "scope": {"kind": "global"}}],
                            "background": [{"text": "背景" * 50}]},
    })
    state, observed = run_calls(start, 9, size=300)
    order = ["memory_background", "history_directory", "history_answer_preview"]
    batches = [[item["kind"] for item in budget["reductions"]]
               for _, budget in observed if budget["reductions"]]
    assert len(batches) >= 2 and set(sum(batches, [])) == set(order)
    for kinds in batches:
        assert kinds == sorted(kinds, key=order.index)
    # Background memory goes first and whole, in the first batch only.
    assert batches[0][:2] == ["memory_background"] * 2
    assert all("memory_background" not in kinds for kinds in batches[1:])
    context = context_of(state)
    assert context["work_state"] == context_of(start)["work_state"]
    assert [turn["goal"] for turn in context["conversation"]["turns"]] == [
        GOAL.format(index) for index in range(10)]
    # The constraint zone and the current question are not part of the minimum.
    assert context["personal_memory"]["constraints"] == [
        {"text": "个人约束", "scope": {"kind": "global"}}]
    assert json.loads(state[0]["content"])["goal"] == "本轮问题原话"
    for turn in context["conversation"]["turns"]:
        outcome = turn["historical_outcome"]
        assert outcome["summary"] == "答" * len(outcome["summary"])
        assert len(outcome["summary"]) in {60, 120, 400}


def test_envelope_and_tool_results_share_one_minimum_in_one_batch():
    # History alone cannot free 1,400 here; the same batch continues into old results.
    start = envelope(turns=2, summary=400)
    state = [*start,
             *tool_round("a", {"label": "a", "body": "原文" * 300}),
             *tool_round("b", {"label": "b", "body": "原文" * 300}),
             *tool_round("c", {"label": "c", "body": "原文" * 300}),
             *tool_round("latest", receipt(3_300))]
    saved = deepcopy(state)
    reduced, budget = fit(state)
    cleanup = budget["cleanup"]
    kinds = [item["kind"] for item in budget["reductions"]]
    assert kinds[:2] == ["history_answer_preview"] * 2 and "older_tool_result" in kinds
    assert cleanup["applied"] and cleanup["reason"] == "minimum_reached"
    assert cleanup["saved_tokens"] >= cleanup["minimum_tokens"] and not budget["over_focus"]
    assert cleanup["replaced_results"] == kinds.count("older_tool_result")
    assert cleanup["cache_invalidation_from_message"] == 0
    assert json.loads(reduced[0]["content"])["context_reductions"] == budget["reductions"]
    assert reduced[-1] == state[-1] and state == saved
    # The next call of the same run finds nothing left to do.
    again, later = fit([*reduced, *tool_round("next", receipt(100))])
    assert again[0] == reduced[0] and not later["cleanup"]["applied"]


def test_short_envelope_is_reduced_once_and_never_again_when_nothing_else_is_eligible():
    start = envelope(turns=2, summary=400)
    state = [*start, *tool_round("old", receipt(2_000)), *tool_round("latest", receipt(3_200))]
    reduced, budget = fit(state)
    cleanup = budget["cleanup"]
    assert [item["kind"] for item in budget["reductions"]] == ["history_answer_preview"] * 2
    # Applied, but below the minimum: the envelope had no more to give.
    assert cleanup["applied"] and cleanup["reason"] == "no_eligible_results"
    assert 0 < cleanup["saved_tokens"] < cleanup["minimum_tokens"]
    assert cleanup["cache_invalidation_from_message"] == 0 and reduced[1:] == state[1:]
    again, later = fit([*reduced, *tool_round("next", receipt(40))])
    assert again[0] == reduced[0] and not later["cleanup"]["applied"]


def test_past_the_overflow_a_cut_that_frees_nothing_is_not_taken():
    start = envelope(turns=4, summary=130)
    value = json.loads(start[0]["content"])
    turns = value["context"]["conversation"]["turns"]
    for turn in turns[:3]:
        # Ten characters over the preview limit: the notice costs more than the cut.
        turn["historical_outcome"]["summary"] = "a" * 130
    turns[3]["historical_outcome"]["summary"] = "答" * 1_000
    start[0]["content"] = json.dumps(value, ensure_ascii=False)
    state = [*start, *tool_round("old", receipt(1_900)), *tool_round("latest", receipt(3_200))]
    reduced, budget = fit(state)
    assert [item["field"] for item in budget["reductions"]] == [
        "conversation.turns[3].historical_outcome"]
    assert not budget["over_focus"]
    assert budget["cleanup"]["saved_tokens"] < budget["cleanup"]["minimum_tokens"]
    kept = context_of(reduced)["conversation"]["turns"]
    assert [turn["historical_outcome"] for turn in kept[:3]] == [{"summary": "a" * 130}] * 3
    assert json.loads(reduced[0]["content"])["context_reductions"] == budget["reductions"]


def test_invalidation_start_is_the_first_rewritten_message():
    rounds = [*tool_round("a", {"label": "a", "body": "原文" * 1_400}),
              *tool_round("b", {"label": "b", "body": "原文" * 1_400}),
              *tool_round("c", {"label": "c", "body": "原文" * 1_400}),
              *tool_round("latest", receipt(10))]
    bare = [{"role": "user", "content": "子任务原话"}, *rounds]
    # No envelope to rewrite (isolated child graphs): the first cleaned result.
    reduced, budget = fit_messages(route(), "fixed", [], bare, compact_tool=compact)
    assert reduced[0] == bare[0] and reduced[2] != bare[2]
    assert budget["cleanup"]["cache_invalidation_from_message"] == 2
    # P202: with an unmodified envelope, tool-only cleanup keeps messages[0]
    # byte-identical and appends a compact tail notice so cache invalidation
    # starts at the first cleaned tool message instead of 0.
    main = [*envelope(turns=0), *rounds]
    reduced, budget = fit(main)
    assert reduced[0] == main[0] and reduced[2] != main[2] and budget["cleanup"]["applied"]
    assert reduced[-2] == main[-1]
    tail = json.loads(reduced[-1]["content"])
    assert reduced[-1]["role"] == "user"
    assert tail == {
        "type": "context_reductions",
        "source": "runtime_state",
        "reductions": budget["reductions"],
    }
    assert {item["kind"] for item in budget["reductions"]} == {"older_tool_result"}
    assert budget["cleanup"]["cache_invalidation_from_message"] == 2
    # The same field reaches the observation event and its public projection.
    metrics = call_metrics(budget=budget, usage={"input_tokens": 1}, messages=reduced)
    assert metrics["cleanup"]["cache_invalidation_from_message"] == 2
    public = public_context_metrics({**metrics, "version": 1}, "context_observed")
    assert public["cleanup"]["cache_invalidation_from_message"] == 2


def test_tool_pass_counts_what_the_batch_already_saved():
    state = [{"role": "user", "content": "原话"},
             *tool_round("a", {"label": "a", "body": "原文" * 300}),
             *tool_round("latest", receipt(10))]

    def meter(candidate):
        # 1,000 focus; the batch started at 1,100 and the envelope already freed 150.
        cleaned = sum("omitted" in message.get("content", "") for message in candidate)
        return {"focus": 1_000, "admission_tokens": 950 - 60 * cleaned, "over_focus": False}

    started = {"focus": 1_000, "admission_tokens": 1_100, "over_focus": True}
    reduced, reductions, status = cleanup_tools(
        state, measure=meter, compact_tool=compact, batch_before=started)
    assert len(reductions) == 1 and status["applied"]
    assert status["before_tokens"] == 1_100 and status["after_tokens"] == 890
    assert status["saved_tokens"] == 210 >= status["minimum_tokens"] == 200
    # Without a batch the same input is within focus and stays untouched.
    untouched, reductions, status = cleanup_tools(state, measure=meter, compact_tool=compact)
    assert untouched == state and reductions == [] and status["reason"] == "within_focus"
