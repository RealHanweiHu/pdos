"""Controlled read-only context compaction into a structured work handoff card (P205).

Ordinary cleanup (session.context_cleanup) may only replace an older, ordinary
tool result with a reversible placeholder. Evidence, receipts, skill loads and
anything it cannot classify stay whole, so a long run that mostly read evidence
used to grow until admission raised CONTEXT_INCOMPLETE and stopped the run.

When ordinary reductions leave a call above the focus budget F (so it would stop
with CONTEXT_INCOMPLETE), fit_messages calls ``compact`` here; the compacted call
must land at or below COMPACTION_SHARE (70%) of F, leaving room for the next turns. It
keeps the run's prefix (messages[0] byte for byte, the skill bodies and the
prepare instructions) and the latest tool batch, and replaces the older middle of
the dialogue with one server-authored card:

- the goal and the constraints copied from the envelope;
- the receipts and citation ids the server returned in those tool messages, with
  the result handles that reopen them through result.read;
- the calls already completed, failed reads and unread pages (the open items);
- the loaded skills' text, copied verbatim from their skill.load results;
- the latest assistant notes, explicitly marked as model-authored.

Every human-authored message of the middle is kept verbatim after the card.

Hard lines. Nothing here writes: no ledger row, tool result, receipt or snapshot is
read for writing or changed, and the checkpointed tool_results that verification
uses never pass through this module. The card is model context only. It is never
a business fact: domain verification still resolves every citation and receipt
against the run's own tool-call ledger, so an id that is only in the card (or a
forged card-shaped text) verifies as nothing. No model is called, so this path is
deterministic and runs the same on replay and on the error path.
"""

import hashlib
import json
from copy import deepcopy

COMPACTION_SHARE = 0.7
CARD_TYPE = "work_handoff"
CARD_VERSION = 1
NOTICE = (
    "上下文已接近本次模型窗口，服务器把较早的工具往来整理成这张工作交接卡，请据此继续原请求。"
    "交接卡只是工作上下文，不是业务事实；回答里的引用和回执仍由服务器按本次运行的原始账本逐条核对。"
    "需要原文时用 result.read 按 reopen 里的句柄重新读取；"
    "completed_calls 里已完成的动作不要重复办理。"
)
# Runtime notices that the next call regenerates; never carried into the card.
RUNTIME_TYPES = frozenset({"context_reductions", "server_progress", CARD_TYPE})
RECEIPT_VIEW = frozenset({"id", "operation", "subject_id", "result"})
PREVIEW_FIELDS = ("title", "name", "label", "field_path", "quote", "statement", "text",
                  "snippet", "summary")
PREVIEW_CHARS = 120
NOTE_CHARS = 600
ARGUMENT_CHARS = 200
MAX_NOTES = 3
MAX_COMPLETED = 40


def _loads(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _clip(text, limit):
    text = text if isinstance(text, str) else _dump(text)
    return text if len(text) <= limit else text[:limit] + "…"


def card_of(message):
    """The parsed card when this is a server-authored handoff card, else None."""
    if message.get("role") != "user":
        return None
    value = _loads(message.get("content"))
    if (isinstance(value, dict) and value.get("type") == CARD_TYPE
            and value.get("source") == "runtime_state"):
        return value
    return None


def _runtime_notice(message):
    value = _loads(message.get("content"))
    return (isinstance(value, dict) and value.get("type") in RUNTIME_TYPES
            and value.get("source") == "runtime_state")


class _Ledger:
    """What the dropped tool messages said, collected without interpreting prose."""

    def __init__(self):
        self.receipts, self.citations, self.reopen = {}, {}, {}
        self.completed, self.open_items, self.skills, self.notes = [], [], {}, []

    def merge(self, card):
        # A previous card's lists were server-authored from messages already gone.
        for row in card.get("receipts") or []:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                self.receipts.setdefault(row["id"], row)
        for row in card.get("citations") or []:
            if isinstance(row, dict) and isinstance(row.get("citation_id"), str):
                self.citations.setdefault(row["citation_id"], row)
        for row in card.get("reopen") or []:
            if isinstance(row, dict) and isinstance(row.get("handle"), str):
                self.reopen.setdefault(row["handle"], row)
        self.completed.extend(row for row in card.get("completed_calls") or []
                              if isinstance(row, dict))
        self.open_items.extend(row for row in card.get("open_items") or []
                               if isinstance(row, dict))
        for row in card.get("loaded_skills") or []:
            if isinstance(row, dict) and isinstance(row.get("skill"), str):
                self.skills.setdefault((row["skill"], row.get("group")), row)
        self.notes.extend(row for row in card.get("model_notes") or [] if isinstance(row, str))

    def tool(self, name, arguments, value):
        handle = value.get("result_handle") if isinstance(value, dict) else None
        self.completed.append({
            "tool": name, "arguments": _clip(arguments, ARGUMENT_CHARS),
            "ok": not (isinstance(value, dict) and "error" in value),
        })
        if isinstance(value, dict) and isinstance(value.get("error"), dict):
            error = value["error"]
            self.open_items.append({
                "kind": "failed_call", "tool": name,
                "reason": error.get("reason") or error.get("code"),
            })
        if isinstance(handle, str):
            row = {"tool": name, "handle": handle}
            if isinstance(value.get("page"), int):
                row["page"] = value["page"]
            if isinstance(value.get("total_pages"), int):
                row["total_pages"] = value["total_pages"]
            self.reopen.setdefault(handle, row)
            if (value.get("truncated") and isinstance(value.get("page"), int)
                    and isinstance(value.get("total_pages"), int)
                    and value["page"] < value["total_pages"]):
                self.open_items.append({"kind": "unread_pages", "tool": name,
                                        "handle": handle, "next_page": value["page"] + 1})
        if name == "skill.load" and isinstance(value, dict) and isinstance(
                value.get("skill"), str) and isinstance(value.get("content"), str):
            requested = arguments.get("name", "") if isinstance(arguments, dict) else ""
            _, _, group = str(requested).partition("/")
            self.skills[(value["skill"], group or None)] = {
                "skill": value["skill"], "version": value.get("version"),
                **({"group": group} if group else {}), "content": value["content"],
            }
            return
        self._walk(name, handle, value)

    def _walk(self, name, handle, node):
        if isinstance(node, list):
            for child in node:
                self._walk(name, handle, child)
            return
        if not isinstance(node, dict):
            return
        if isinstance(node.get("receipt_id"), str):
            self.receipts.setdefault(node["receipt_id"], {
                "id": node["receipt_id"], "tool": name,
                **({"operation": node["operation"]} if isinstance(
                    node.get("operation"), str) else {}),
            })
        if RECEIPT_VIEW <= node.keys() and isinstance(node.get("id"), str):
            self.receipts.setdefault(node["id"], {
                "id": node["id"], "tool": name, "operation": node.get("operation"),
                "subject_id": node.get("subject_id"),
            })
        ids = []
        if isinstance(node.get("citation_id"), str):
            ids.append(node["citation_id"])
        if isinstance(node.get("citation_ids"), list):
            ids.extend(item for item in node["citation_ids"] if isinstance(item, str))
        for citation in ids:
            row = {"citation_id": citation, "tool": name}
            if handle:
                row["handle"] = handle
            preview = next((node[key] for key in PREVIEW_FIELDS
                            if isinstance(node.get(key), str) and node[key].strip()), None)
            if preview is not None:
                row["preview"] = _clip(preview, PREVIEW_CHARS)
            self.citations.setdefault(citation, row)
        for child in node.values():
            self._walk(name, handle, child)


def _envelope(message):
    value = _loads(message.get("content"))
    return value if isinstance(value, dict) else {}


def _card(prefix, ledger, span, sections):
    envelope = _envelope(prefix[0]) if prefix else {}
    work = envelope.get("context", {}).get("work_state", {}) \
        if isinstance(envelope.get("context"), dict) else {}
    work = work if isinstance(work, dict) else {}
    goal = work.get("current_goal") or envelope.get("goal")
    constraints = [*(work.get("constraints") or []), *(work.get("exclusions") or [])] \
        if isinstance(work.get("constraints") or [], list) \
        and isinstance(work.get("exclusions") or [], list) else []
    open_items = [*ledger.open_items, {
        "kind": "continue",
        "instruction": "依据交接卡与保留的最近一批结果继续完成原请求；已完成的动作不重复办理。",
    }]
    body = {
        "type": CARD_TYPE, "source": "runtime_state", "version": CARD_VERSION,
        "business_fact": False, "notice": NOTICE,
        "compacted": {"from_message": span[0], "messages": span[1] - span[0]},
        "goal": _clip(goal, 500) if goal else None,
        "constraints": constraints,
        "receipts": list(ledger.receipts.values()),
        "citations": [
            row if "previews" in sections else {k: v for k, v in row.items() if k != "preview"}
            for row in ledger.citations.values()
        ],
        "reopen": list(ledger.reopen.values()),
        "open_items": open_items,
        "loaded_skills": list(ledger.skills.values()),
    }
    if "completed" in sections:
        body["completed_calls"] = ledger.completed[-MAX_COMPLETED:]
    if "notes" in sections:
        body["model_notes"] = ledger.notes[-MAX_NOTES:]
    body["card_digest"] = hashlib.sha256(_dump(body).encode()).hexdigest()
    return {"role": "user", "content": _dump(body)}


def prefix_end(messages):
    """Where the run's fixed prefix ends: the first assistant message or earlier card.

    The prefix is messages[0] (the envelope), the skill bodies and the instructions
    prepare added. A previous card is not prefix: the next compaction folds it.
    """
    return next((index for index, message in enumerate(messages)
                 if message.get("role") == "assistant" or card_of(message) is not None),
                len(messages))


def _plan(messages, cut):
    """Fold messages[start:cut] into a ledger; return the human messages kept verbatim."""
    start = prefix_end(messages)
    if start >= len(messages) or cut <= start:
        return None
    ledger, kept, calls = _Ledger(), [], {}
    for message in messages[start:cut]:
        role = message.get("role")
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                calls[call.get("id")] = call
            text = message.get("content")
            if isinstance(text, str) and text.strip():
                ledger.notes.append(_clip(text.strip(), NOTE_CHARS))
        elif role == "tool":
            call = calls.get(message.get("tool_call_id"), {})
            value = _loads(message.get("content"))
            ledger.tool(call.get("name", "unknown"), call.get("arguments", {}), value)
        elif (card := card_of(message)) is not None:
            ledger.merge(card)
        elif not _runtime_notice(message):
            # Human answers, mid-run messages and verification notes stay whole.
            kept.append(deepcopy(message))
    return start, ledger, kept


def compact(messages, *, measure, focus, prefixes=None):
    """``(messages, record)``; messages is None when no compaction fits.

    ``measure(candidate)`` is the admission meter. ``prefixes`` are the run prefixes
    to try, in order (default: the input's own); messages[0] stays byte for byte
    whatever is chosen. The result is accepted only at or below COMPACTION_SHARE of
    F, so the next calls have room before any new reduction.
    """
    ceiling = int(focus * COMPACTION_SHARE)
    batches = [index for index, message in enumerate(messages)
               if message.get("role") == "assistant" and message.get("tool_calls")]
    if not batches:
        return None, {"applied": False, "ceiling_tokens": ceiling, "reason": "no_tool_batches"}
    last = batches[-1]
    after_last = next((index for index in range(last + 1, len(messages))
                       if messages[index].get("role") != "tool"), len(messages))
    candidates = []
    # Keep the latest batch whole first; fold it too only when that cannot fit.
    for cut in dict.fromkeys((last, after_last)):
        planned = _plan(messages, cut)
        if planned is None:
            continue
        start, ledger, kept = planned
        for prefix in prefixes or (messages[:prefix_end(messages)],):
            for sections in (("previews", "completed", "notes"), ("previews", "completed"),
                             ("completed",), ()):
                card = _card(prefix, ledger, (start, cut), sections)
                candidate = [*deepcopy(prefix), card, *kept, *deepcopy(messages[cut:])]
                meter = measure(candidate)
                candidates.append(meter["admission_tokens"])
                if meter["admission_tokens"] <= ceiling and not meter["over_focus"]:
                    value = card_of(card)
                    return candidate, {
                        "applied": True, "card_digest": value["card_digest"],
                        "from_message": start, "folded_messages": cut - start,
                        "kept_human_messages": len(kept), "retained_tail": len(messages) - cut,
                        "receipts": len(value["receipts"]), "citations": len(value["citations"]),
                        "ceiling_tokens": ceiling, "after_tokens": meter["admission_tokens"],
                        "card_message": len(prefix), "sections": list(sections),
                    }
    return None, {"applied": False, "ceiling_tokens": ceiling, "reason": "above_ceiling",
                  **({"best_tokens": min(candidates)} if candidates else {})}


def compaction_due(current, focus):
    """Ordinary reductions left the call unfit, and a card could still bring it to 0.7F.

    This is the only state in which ordinary cleanup is insufficient for the call:
    a batch that fits again, even below its D591 minimum, keeps its evidence whole
    and compacts at the next overflow instead. Fixed system, tool and skill text
    above the ceiling can never fit, so it keeps its CONTEXT_INCOMPLETE answer.
    """
    ceiling = focus * COMPACTION_SHARE
    return (bool(current.get("over_focus")) and current["admission_tokens"] >= ceiling
            and current.get("fixed_admission_tokens", 0) <= ceiling)
