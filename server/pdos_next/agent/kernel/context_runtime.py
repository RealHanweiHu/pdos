"""Deterministic reversible cleanup and bounded server progress (context §6.4/§7)."""

import json

from .context_budget import estimate_tokens


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _prefix(text, limit):
    """An exact prefix, never a paraphrase. The original remains at context_ref."""
    if not isinstance(text, str):
        return ""
    while estimate_tokens(encoded(text)) > limit:
        text = text[:max(0, len(text) - max(1, len(text) // 8))]
    return text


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
                     token_remaining=None, zero_gain_rounds=0):
    """At round 4+, restate only frozen quotes and deterministic runtime facts."""
    if turn < 4 and zero_gain_rounds < 2:
        return None
    try:
        envelope = json.loads(messages[0]["content"])
    except (IndexError, KeyError, TypeError, ValueError):
        envelope = {}
    work = envelope.get("context", {}).get("work_state", {})
    question = work.get("current_goal") or envelope.get("goal") or goal
    if not isinstance(question, str):
        question = goal
    unfinished = work.get("unfinished", [])
    unfinished = unfinished if isinstance(unfinished, list) else []
    # The runtime does not declare a subgoal complete based on model prose.
    # Copied carry-over items are explicitly historical, not fresh domain facts.
    quotes = [_prefix(item, 20) for item in unfinished[:2] if isinstance(item, str)]
    body = {
        "type": "server_progress", "source": "runtime_state", "data_only": True,
        "context_ref": envelope.get("context_ref"), "turn": turn,
        "remaining_goal_quote": _prefix(question, 45),
        "goal_quote_truncated": _prefix(question, 45) != question,
        "carried_unfinished_quotes": quotes,
        "carried_unfinished_count": len(unfinished),
        "unfinished": "本轮结果尚待最终结构与依据核对",
        "remaining_budget": {"model_turns": max(0, model_limit - turn),
                             "tool_calls": max(0, tool_limit - tools_used),
                             "tokens": token_remaining},
    }
    if zero_gain_rounds >= 2:
        body["retrieval_hint"] = (f"连续 {zero_gain_rounds} 轮检索没有新增来源。"
                                  "若当前范围未找到记录，请说明查找范围并收尾。")
    # Framing is counted too. This bound is independent of user goal length.
    while estimate_tokens(encoded(body)) > 300 and body["carried_unfinished_quotes"]:
        body["carried_unfinished_quotes"].pop()
    if estimate_tokens(encoded(body)) > 300:
        body["remaining_goal_quote"] = _prefix(question, 10)
        body["goal_quote_truncated"] = body["remaining_goal_quote"] != question
    return {"role": "user", "content": encoded(body)}
