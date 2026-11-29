"""Deterministic reversible cleanup and bounded server progress (context §6.4/§7)."""

import json


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def retrieval_progress(previous, calls, answers, source_keys):
    """Count complete model rounds, including parallel searches as a single round."""
    sources = set()
    for call in calls:
        found = source_keys(call, answers[call.id])
        if found is None:
            return {}
        sources.update(found)
    seen = set(previous.get("sources", []))
    return {"sources": sorted(seen | sources),
            "zero_gain_rounds": 0 if sources - seen else previous.get("zero_gain_rounds", 0) + 1}


def _learned(call, value, source_keys):
    """What one call taught the run, as identities; empty when it taught nothing.

    A failed call or an empty list teaches nothing. A search teaches its fixed sources.
    Any other successful result teaches itself, once: the same result read again is not
    new. A result with changing fields only ever looks new, which keeps the run going.
    """
    if not isinstance(value, dict) or "error" in value:
        return set()
    lists = [item for item in value.values() if isinstance(item, list)]
    if lists and not any(lists):
        # {"items": []}, {"tools": []}, {"turns": []}: a listing that came back empty.
        return set()
    found = source_keys(call, value) if source_keys else None
    if found is not None:
        return set(found)
    import hashlib

    return {"result:" + hashlib.sha256(encoded([call.name, value]).encode()).hexdigest()[:32]}


def idle_progress(previous, calls, answers, source_keys):
    """Count complete rounds in a row that looked something up and learned nothing new.

    11-20/11-22 real runs: rounds that mixed an empty search with a failed one or a read
    reset D602's stricter count every time, so a no-result question still ran 9–11
    model calls. Here failures and empty lists count as nothing learned.
    """
    seen = set(previous.get("seen", []))
    learned = set()
    for call in calls:
        learned |= _learned(call, answers[call.id], source_keys)
    new = learned - seen
    return {"seen": sorted(seen | learned)[-400:],
            "idle_rounds": 0 if new else previous.get("idle_rounds", 0) + 1}


def progress_message(*, messages, goal, turn, tools_used, model_limit, tool_limit,
                     token_remaining=None, zero_gain_rounds=0, tool_results=(),
                     pending_resolutions=()):
    """At round 4+, restate only frozen quotes and deterministic runtime facts (D788 unified)."""
    if turn < 4 and zero_gain_rounds < 2:
        return None
    from .working_state import build_working_state

    ws = build_working_state(
        messages=messages,
        goal=goal,
        turn=turn,
        tools_used=tools_used,
        model_limit=model_limit,
        tool_limit=tool_limit,
        token_remaining=token_remaining,
        zero_gain_rounds=zero_gain_rounds,
        tool_results=tool_results,
        pending_resolutions=pending_resolutions,
    )
    return ws.to_tail_message()
