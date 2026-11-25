"""Deterministic per-call admission and reversible reduction (context §4/§6)."""

import json
import math

from .context_calibration import LEGACY_FLOOR

DEFAULT_WINDOW = 32_000
TOOL_RESULT_RESERVE = 4_000
# Context design §3: F = min(W - R, FOCUS_CAP). Raised from 64k on 2026-11-22 (P139,
# D642/D652): with 11-30k of tool definitions and skills loaded during the run, 64k
# left proposal drafting and the first NPI plan no room to finish on a 200k window.
FOCUS_CAP = 128_000
# P67: each call requests this output budget, clamped by the connection's configured
# output limit; R is this budget plus the tool-result reserve. Revised from 8k to 16k
# on 2026-11-04 after W1 measured single outputs of up to 11,167 tokens.
OUTPUT_BUDGET = 16_384
# P140 (D652): on a route whose window reaches LARGE_WINDOW the budget is doubled. A
# first NPI plan written in one reply ran into 16,384 output tokens and was lost. The
# budget is fixed per route, never per call, because a run's route digest is bound.
LARGE_WINDOW = 128_000
LARGE_WINDOW_OUTPUT_BUDGET = 32_768
# D660 (context §6.1): the estimator a request is admitted with. Version 2 counts an
# assistant message with a provider continuation once, as the adapter sends it, and
# admits an append-only request as the previous call's actual input plus the estimated
# increment. Version 1 is the earlier meter; requests frozen under it replay with it.
ESTIMATOR = 2
LEGACY_ESTIMATOR = 1
# The increment factor is a measured floor per route (context_calibration.json): the
# whole-request floor does not cover increments, which are mostly tool results and calls.
# What the Anthropic adapter adds after a saved closing message (agent_client).
_CONTINUATION_ACK = '{"response_received":true}'


def output_budget(route):
    """The output budget the server requests on this route, before the connection clamps it."""
    window = route.context_window_tokens or DEFAULT_WINDOW
    return LARGE_WINDOW_OUTPUT_BUDGET if window >= LARGE_WINDOW else OUTPUT_BUDGET


def _is_wide(char):
    code = ord(char)
    return (
        0x3400 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
    )


def estimate_tokens(text):
    if not text:
        return 0
    wide = sum(1 for char in text if _is_wide(char))
    return wide + math.ceil((len(text) - wide) / 4)


def budget_for(route):
    window = route.context_window_tokens or DEFAULT_WINDOW
    reserve = route.max_output_tokens + TOOL_RESULT_RESERVE
    return {
        "window": window,
        "window_configured": route.context_window_tokens is not None,
        "reserve": reserve,
        "focus": max(0, min(window - reserve, FOCUS_CAP)),
    }


def _text(value):
    return (
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    )


def message_tokens(message, estimator=ESTIMATOR):
    """Estimated tokens of one message as the protocol adapter sends it.

    D660: an assistant message with a provider continuation goes out as the saved
    provider message (its text, reasoning and calls together), in place of the
    message's own text and calls. Version 1 counted all three.
    """
    saved = message.get("provider_continuation")
    if estimator >= 2 and isinstance(saved, dict):
        if "message" in saved:
            return estimate_tokens(_text(saved["message"]))
        if "blocks" in saved:
            return estimate_tokens(_text(saved["blocks"])) + estimate_tokens(_CONTINUATION_ACK)
    return estimate_tokens(_text(message.get("content", ""))) + sum(
        estimate_tokens(_text(message[key]))
        for key in ("tool_calls", "provider_continuation") if message.get(key)
    )


def segments(system, tools, messages, output_schema=None, *, estimator=ESTIMATOR):
    first_assistant = next(
        (i for i, m in enumerate(messages) if m.get("role") == "assistant"), len(messages)
    )
    envelope_text = _text(messages[0].get("content", "")) if messages else ""
    history = 0
    try:
        conversation = json.loads(envelope_text).get("context", {}).get("conversation")
        if conversation is not None:
            history = estimate_tokens(_text(conversation))
    except (ValueError, AttributeError):
        history = 0
    envelope = estimate_tokens(envelope_text)
    skills = sum(
        estimate_tokens(_text(m.get("content", "")))
        for m in messages[1:first_assistant]
        if m.get("role") == "user"
    )
    loop = sum(message_tokens(m, estimator) for m in messages[first_assistant:])
    values = {
        "system": estimate_tokens(system),
        "tools": estimate_tokens(_text(tools))
        + (estimate_tokens(_text(output_schema)) if output_schema else 0),
        "skills": skills,
        "envelope": envelope - history,
        "history": history,
        "loop": loop,
    }
    return {"segments": values, "estimated_total": sum(values.values())}


def _estimate(route, system, tools, messages, output_schema, loaded_skills, estimator):
    from pdos_next.providers.agent_wire import (
        cache_example,
        native_channels,
        report_tools,
        wire_schemas,
    )

    # Measure the definitions as the route sends them (MiniMax: references written out).
    tools, output_schema = wire_schemas(route, tools, output_schema)
    if native_channels(output_schema):
        from .prompts import NATIVE_OUTPUT_VERSION
        from .wire_layout import arranged

        sent, boundary = arranged(messages, version=NATIVE_OUTPUT_VERSION, isolation="main",
                                  skills=loaded_skills)
        # Attribute the wire headers to skills and the split fixed context to the envelope.
        # Keep the history attribution and the loop's continuation accounting.
        refs = boundary or 0
        grouped = ([sent[refs + 1], *sent[:refs], *sent[refs + 2:]] if sent else [])
        amounts = segments(system, [*tools, *report_tools(output_schema)], grouped,
                           estimator=estimator)["segments"]
        if sent:
            amounts["envelope"] += estimate_tokens(sent[refs]["content"])
            example = cache_example(route, output_schema)
            if example:
                amounts["skills"] += estimate_tokens(json.dumps(example, ensure_ascii=False))
        return {**budget_for(route), "segments": amounts, "estimated_total": sum(amounts.values())}
    return {**budget_for(route), **segments(system, tools, messages, output_schema,
                                            estimator=estimator)}


def request_prefix(system, tools, messages, output_schema=None):
    """Digests only: what the next request must start with to extend this one (D660).

    The order sent is system prompt, tool definitions, messages, so a request whose
    system prompt, tools and output schema are unchanged and whose messages begin with
    these exact messages is this request with messages appended. The wire layout only
    rearranges the leading skill bodies and the envelope, and appends the rest as they
    are, so an extension of the admitted messages is an extension of what was sent.
    """
    from pdos_next.core.service import digest

    return {"estimator": ESTIMATOR, "fixed": digest([system, tools, output_schema]),
            "messages": len(messages), "messages_digest": digest(messages)}


def _extends(prefix, system, tools, messages, output_schema):
    from pdos_next.core.service import digest

    if not isinstance(prefix, dict) or prefix.get("estimator") != ESTIMATOR:
        return "no_prefix"
    if prefix.get("fixed") != digest([system, tools, output_schema]):
        return "fixed_changed"
    count = prefix.get("messages")
    if (type(count) is not int or not 0 < count <= len(messages)
            or digest(messages[:count]) != prefix.get("messages_digest")):
        return "messages_changed"
    return "append_only"


def resolve(route, system, tools, messages, output_schema=None, *, calibration=None,
            floor=LEGACY_FLOOR, loaded_skills=(), estimator=ESTIMATOR, increment_floor=None):
    """The admission factor of one request, fixed from the messages it arrived with.

    Context §6.1: the previous call's actual input is the baseline. If this request is
    the previous one with messages appended and the route has a measured increment
    floor, admission is that actual input plus the appended estimate times the
    increment floor, so the part already measured is not multiplied again (D660). The
    effective factor is that admission over this request's whole estimate. Reductions
    are then measured with the same factor, so what a cut frees is comparable with the
    uncut request. Otherwise the whole estimate is multiplied, as before:
    max(floor, previous actual / previous estimate).

    A resolved value passes through unchanged, so the gateway can fix it once and the
    admitter, the cleanup and any re-measure after a new snapshot share it.
    """
    if isinstance(calibration, dict) and calibration.get("resolved"):
        return calibration
    factor = floor
    if calibration and calibration.get("estimated_total", 0) > 0:
        factor = max(factor, calibration["actual_input_tokens"] / calibration["estimated_total"])
    resolved = {"resolved": True, "estimator": estimator, "floor": floor, "factor": factor,
                "basis": "previous_actual_input" if calibration else "first_call_estimate",
                "previous": calibration}
    if estimator < 2 or not calibration or calibration.get("estimated_total", 0) <= 0:
        return resolved
    reason = _extends(calibration.get("prefix"), system, tools, messages, output_schema)
    if reason == "append_only" and increment_floor is None:
        reason = "no_increment_floor"
    resolved["prefix"] = reason
    if reason != "append_only":
        return resolved
    estimated = _estimate(route, system, tools, messages, output_schema, loaded_skills,
                          estimator)["estimated_total"]
    increment = max(0, estimated - calibration["estimated_total"])
    admitted = calibration["actual_input_tokens"] + increment * increment_floor
    resolved.update(
        factor=admitted / estimated if estimated > 0 else factor,
        estimated_total=estimated, admission_tokens=math.ceil(admitted),
        baseline={"previous_actual_input_tokens": calibration["actual_input_tokens"],
                  "previous_estimated_tokens": calibration["estimated_total"],
                  "increment_estimated_tokens": increment, "increment_factor": increment_floor},
    )
    return resolved


def measure(route, system, tools, messages, output_schema=None, *, calibration=None,
            floor=LEGACY_FLOOR, loaded_skills=(), estimator=ESTIMATOR, increment_floor=None):
    resolved = resolve(route, system, tools, messages, output_schema, calibration=calibration,
                       floor=floor, loaded_skills=loaded_skills, estimator=estimator,
                       increment_floor=increment_floor)
    estimator, floor, calibration = (
        resolved["estimator"], resolved["floor"], resolved["previous"])
    value = _estimate(route, system, tools, messages, output_schema, loaded_skills, estimator)
    # Actual input on this same route calibrates the character estimate. The floor
    # is the measured one for this route and isolation (context_calibration.json,
    # D248); unmeasured routes keep the conservative 15% floor.
    factor = resolved["factor"]
    if "baseline" in resolved and value["estimated_total"] == resolved["estimated_total"]:
        value["admission_tokens"] = resolved["admission_tokens"]
    else:
        value["admission_tokens"] = math.ceil(value["estimated_total"] * factor)
    value["estimation_margin"] = round(floor - 1, 4)
    value["calibration_floor"] = floor
    value["calibration_factor"] = factor
    value["estimation_basis"] = resolved["basis"]
    if calibration:
        value["previous_actual_input_tokens"] = calibration["actual_input_tokens"]
        value["previous_estimated_tokens"] = calibration["estimated_total"]
    if estimator >= 2:
        value["estimator"] = estimator
        if "prefix" in resolved:
            value["baseline"] = {"prefix": resolved["prefix"], **resolved.get("baseline", {})}
        value["request_prefix"] = request_prefix(system, tools, messages, output_schema)
    value["over_focus"] = value["admission_tokens"] > value["focus"]
    value["fixed_over_half"] = (
        value["segments"]["system"] + value["segments"]["tools"]
        + value["segments"]["skills"]
    ) > value["focus"] / 2
    value["fixed_admission_tokens"] = math.ceil((
        value["segments"]["system"] + value["segments"]["tools"]
        + value["segments"]["skills"]
    ) * factor)
    return value


def _envelope(messages):
    try:
        value = json.loads(messages[0]["content"])
        return value if isinstance(value, dict) and isinstance(value.get("context"), dict) else {}
    except (IndexError, KeyError, TypeError, ValueError):
        return {}


def required_items(system, tools, messages, output_schema=None):
    """Names/estimates only: never echo private content in a failure event."""
    envelope = _envelope(messages)
    context = envelope.get("context", {})
    work = context.get("work_state", {})
    rows = []

    def add(field, value):
        if value not in (None, "", [], {}):
            rows.append({"field": field, "estimated_tokens": estimate_tokens(_text(value))})

    add("system", system)
    add("tool_definitions", tools)
    add("output_schema", output_schema)
    add("current_question", envelope.get("goal", context.get("goal")))
    for key in ("root_goal", "current_goal", "constraints", "exclusions", "focus_objects",
                "citations"):
        add("work_state." + key, work.get(key))
    add("sources", context.get("sources"))
    for key, value in context.items():
        if key not in {"work_state", "conversation", "goal", "sources"}:
            add("context." + key, value)
    for key, value in work.items():
        if key not in {"root_goal", "current_goal", "constraints", "exclusions", "focus_objects",
                       "citations"}:
            add("work_state." + key, value)
    first_assistant = next((i for i, item in enumerate(messages)
                            if item.get("role") == "assistant"), len(messages))
    for index, message in enumerate(messages):
        if index == 0 and not envelope:
            add("current_question", message.get("content"))
        elif message.get("role") == "user" and index < first_assistant:
            add(f"skill_body[{index}]", message.get("content"))
        elif message.get("role") == "user":
            add(f"human_or_verification_message[{index}]", message.get("content"))
    # User originals in history must survive every reduction, even when they
    # alone exhaust the window. Refer to the exact turn instead of a generic gap.
    conversation = context.get("conversation", {})
    add("conversation.root_goal", conversation.get("root_goal"))
    for index, turn in enumerate(conversation.get("turns", [])):
        add(f"conversation.turns[{index}].goal", turn.get("goal"))
        add(f"conversation.turns[{index}].historical_outcome", turn.get("historical_outcome"))
    return rows
