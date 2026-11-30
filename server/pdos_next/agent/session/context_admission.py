"""Reduce recoverable session material before egress."""
import json
from copy import deepcopy

from pdos_next.agent.kernel.context_budget import (
    _envelope,
    _text,
    estimate_tokens,
    measure,
    required_items,
    resolve,
)
from pdos_next.agent.kernel.context_calibration import LEGACY_FLOOR
from pdos_next.errors import DomainError


def fit_messages(route, system, tools, messages, output_schema=None, *, compact_tool=None,
                 allow_envelope=False, calibration=None, compact_fragment=None,
                 floor=LEGACY_FLOOR, loaded_skills=(), compaction=None):
    """Shrink only recoverable data, in the design's fixed order.

    The input/checkpoint remains intact. A trusted host signs any derived server
    envelope before egress. Full results used by domain verification never pass
    through this function.

    One overflow is one batch (D591). The graph checkpoints what was admitted, so a
    batch that stopped as soon as the call fitted would rewrite the first message
    again on the next call and the provider cache would be invalid from message 0
    each time. Background memory, history and older tool results are therefore
    reduced until the call fits and the batch has freed context_runtime.MINIMUM_SHARE
    of F, or they have no more to give. The constraint zone of personal notes and
    the current object's details are only cut while the call still does not fit.

    cleanup["cache_invalidation_from_message"] is the first admitted message this
    batch rewrote: 0 whenever the envelope itself changed, or the first cleaned
    tool message when only older tool results were compacted (P202 appends the
    reduction notice at the tail so messages[0] stays byte-identical). It indexes
    the admitted messages; the order sent is in the prefix outline (context_layout).

    P205: when ordinary reductions still leave the call above F (evidence and
    receipts are never cleaned), a main run's batch ends with the controlled
    read-only compaction of agent.subtasks.compaction instead of CONTEXT_INCOMPLETE:
    the older middle of the dialogue becomes one server-authored handoff card, and
    the call must then fit within 70% of F. It is on
    whenever the envelope may be reduced (``allow_envelope``) unless ``compaction``
    is False; cleanup["compaction"] records the attempt either way.
    """
    # D660: fix the factor from the messages as they arrived, before any cut.
    calibration = resolve(route, system, tools, messages, output_schema,
                          calibration=calibration, floor=floor, loaded_skills=loaded_skills)
    result = deepcopy(messages)
    reductions = []
    envelope = _envelope(result) if allow_envelope else {}
    previous_reductions = deepcopy(envelope.get("context_reductions", []))
    envelope_modified = False
    tail_notice_appended = False

    def measured():
        return measure(route, system, tools, result, output_schema, calibration=calibration,
                       floor=floor, loaded_skills=loaded_skills)

    def commit_envelope():
        nonlocal envelope_modified, tail_notice_appended
        if tail_notice_appended:
            result.pop()
            tail_notice_appended = False
        envelope["context_reductions"] = [*previous_reductions, *reductions]
        result[0]["content"] = json.dumps(envelope, ensure_ascii=False)
        envelope_modified = True

    def over():
        return measured()["over_focus"]

    before = measured()
    if not before["over_focus"]:
        return result, {**before, "reductions": reductions, "cleanup": {
            "triggered": False, "applied": False, "reason": "within_focus",
        }}
    from .context_cleanup import cleanup_tools, minimum_tokens

    minimum = minimum_tokens(before["focus"])

    def owed():
        """Why the batch must go on: the call does not fit, or the minimum is not freed."""
        current = measured()
        if current["over_focus"]:
            return "over"
        freed = before["admission_tokens"] - current["admission_tokens"]
        return "minimum" if freed < minimum else None

    use_facades = any(
        isinstance(item, dict) and item.get("name") == "workspace.inspect"
        for item in (tools or ())
    )

    def _memory_read_more(extra_args: dict | None = None) -> dict:
        if use_facades:
            return {
                "tool": "workspace.search",
                "arguments": {"kind": "memory", **({"params": extra_args} if extra_args else {})},
            }
        return {"tool": "memory.search", "arguments": extra_args or {}}

    context = envelope.get("context", {})
    if isinstance(context, dict) and isinstance(context.get("memory"), dict) and owed():
        # Memory design §8: the background zone (episode catalog) is cut first.
        context.pop("memory")
        reductions.append({"kind": "memory_background", "field": "memory",
                           "read_more": _memory_read_more()})
        commit_envelope()
    notes = context.get("personal_memory") if isinstance(context, dict) else None
    if isinstance(notes, dict) and notes.get("background") and owed():
        # §8: background-zone notes go with the catalog, before any other step.
        notes["omitted"] = notes.get("omitted", 0) + len(notes["background"])
        notes["background"] = []
        reductions.append({"kind": "memory_background", "field": "personal_memory.background",
                           "read_more": _memory_read_more({"kinds": ["note"]})})
        commit_envelope()
    if isinstance(context, dict) and isinstance(context.get("scope_recent"), dict) and owed():
        # §8 第 1 步: 范围近况 goes with the episode catalog (background zone first).
        context.pop("scope_recent")
        reductions.append({"kind": "memory_background", "field": "scope_recent",
                           "read_more": _memory_read_more({"kinds": ["scope_note"]})})
        commit_envelope()
    team = context.get("team_memory") if isinstance(context, dict) else None
    if isinstance(team, dict) and team.get("background") and owed():
        team["omitted"] = team.get("omitted", 0) + len(team["background"])
        team["background"] = []
        reductions.append({"kind": "memory_background", "field": "team_memory.background",
                           "read_more": _memory_read_more({"kinds": ["scope_note"]})})
        commit_envelope()
    conversation = envelope.get("context", {}).get("conversation", {})
    for phase, indices, limit in (
        ("history_directory", range(3, len(conversation.get("turns", []))), 60),
        ("history_answer_preview", range(min(3, len(conversation.get("turns", [])))), 120),
    ):
        for index in indices:
            need = owed()
            if not need:
                break
            turn = conversation["turns"][index]
            outcome = turn.get("historical_outcome")
            if not isinstance(outcome, dict) or len(outcome.get("summary", "")) <= limit:
                continue
            untouched, tokens = dict(outcome), measured()["admission_tokens"]
            outcome["summary"] = outcome["summary"][:limit]
            outcome["truncated"] = True
            history_read_more = (
                {
                    "tool": "workspace.inspect",
                    "arguments": {"kind": "conversation_history", "params": {"page_size": 25}},
                    "locate_run_id": turn["run_id"],
                }
                if use_facades
                else {
                    "tool": "conversation.history",
                    "arguments": {"page_size": 25},
                    "locate_run_id": turn["run_id"],
                }
            )
            reduction = {"kind": phase, "field": f"conversation.turns[{index}].historical_outcome",
                         "run_id": turn["run_id"], "read_more": history_read_more}
            reductions.append(reduction)
            commit_envelope()
            if need == "minimum" and measured()["admission_tokens"] >= tokens:
                # Once the call fits, a cut whose notice costs more than it frees
                # (a summary barely over the limit) only loses content: undo it.
                outcome.clear()
                outcome.update(untouched)
                reductions.pop()
                commit_envelope()

    base_len = len(result)

    def decorate(candidate, tool_reductions):
        if not envelope:
            return
        if envelope_modified:
            updated = _envelope(candidate)
            updated["context_reductions"] = [
                *previous_reductions, *reductions, *tool_reductions,
            ]
            candidate[0]["content"] = json.dumps(updated, ensure_ascii=False)
            return
        notice = {
            "role": "user",
            "content": json.dumps(
                {
                    "type": "context_reductions",
                    "source": "runtime_state",
                    "reductions": tool_reductions,
                },
                ensure_ascii=False,
            ),
        }
        if len(candidate) > base_len:
            candidate[base_len] = notice
        else:
            candidate.append(notice)

    result, tool_reductions, cleanup = cleanup_tools(
        result, measure=lambda candidate: measure(
            route, system, tools, candidate, output_schema, calibration=calibration,
            floor=floor, loaded_skills=loaded_skills,
        ), compact_tool=compact_tool, decorate=decorate, compact_fragment=compact_fragment,
        batch_before=before,
    )
    if not envelope_modified and len(result) > base_len:
        tail_notice_appended = True
    reductions.extend(tool_reductions)
    if envelope:
        envelope = _envelope(result)
    notes = envelope.get("context", {}).get("personal_memory") if envelope else None
    if isinstance(notes, dict) and over():
        # §8: before object details, personal notes keep only this range's own
        # entries; the constraint zone is trimmed, never removed as a whole.
        for zone in ("constraints", "aliases"):
            kept = [item for item in notes.get(zone, [])
                    if item.get("scope", {}).get("kind") != "global"]
            if len(kept) != len(notes.get(zone, [])):
                notes["omitted"] = notes.get("omitted", 0) + len(notes[zone]) - len(kept)
                notes[zone] = kept
                reductions.append({"kind": "memory_constraint_scope_only",
                                   "field": f"personal_memory.{zone}",
                                   "read_more": _memory_read_more({"kinds": ["note"]})})
                commit_envelope()
    if over():
        proposal = envelope.get("context", {}).get("proposal", {})
        for index, item in enumerate(proposal.get("items", [])):
            if not over():
                break
            if not isinstance(item, dict) or estimate_tokens(_text(item.get("content", {}))) <= 256:
                continue
            item_params = {
                "proposal_id": proposal["id"], "item_ids": [item["item_id"]],
            }
            read_more = (
                {
                    "tool": "workspace.inspect",
                    "arguments": {"kind": "proposal_items", "params": item_params},
                }
                if use_facades
                else {"tool": "proposal.items.read", "arguments": item_params}
            )
            item["content"] = {"omitted": True, "read_more": read_more}
            reductions.append({"kind": "object_detail_directory",
                               "field": f"proposal.items[{index}].content",
                               "read_more": read_more})
            commit_envelope()
    value = {**measured(), "reductions": reductions, "cleanup": cleanup}
    # The record covers the whole batch, not only the tool pass.
    rewritten = next(
        (
            index
            for index in range(max(len(result), len(messages)))
            if index >= len(messages) or index >= len(result) or result[index] != messages[index]
        ),
        None,
    )
    cleanup.update(
        applied=rewritten is not None, after_tokens=value["admission_tokens"],
        saved_tokens=before["admission_tokens"] - value["admission_tokens"],
        cache_invalidation_from_message=rewritten,
    )
    if cleanup["applied"] and cleanup["saved_tokens"] >= minimum:
        cleanup["reason"] = "minimum_reached"
    if compaction is None:
        compaction = allow_envelope
    from pdos_next.agent.subtasks.compaction import compact, compaction_due, prefix_end

    if compaction and compaction_due(value, value["focus"]):
        kept_reductions = [item for item in reductions if item["kind"] != "older_tool_result"]
        # The untouched prefix first, so messages[0] and the provider cache survive; the
        # envelope this batch already reduced only when that alone cannot fit.
        prefixes = [messages[:prefix_end(messages)]]
        reduced_prefix = deepcopy(result[:prefix_end(result)])
        if envelope and reduced_prefix and reduced_prefix[0] != messages[0]:
            reduced_envelope = _envelope(reduced_prefix)
            reduced_envelope["context_reductions"] = [*previous_reductions, *kept_reductions]
            reduced_prefix[0] = {**reduced_prefix[0],
                                 "content": json.dumps(reduced_envelope, ensure_ascii=False)}
            prefixes.append(reduced_prefix)
        compacted, record = compact(
            messages, measure=lambda candidate: measure(
                route, system, tools, candidate, output_schema, calibration=calibration,
                floor=floor, loaded_skills=loaded_skills,
            ), focus=value["focus"], prefixes=prefixes,
        )
        cleanup["compaction"] = record
        if compacted is not None:
            result = compacted
            envelope_kept = result[0] == messages[0]
            reductions = [*([] if envelope_kept else kept_reductions), {
                "kind": "work_handoff", "field": f"messages[{record['from_message']}]",
                "messages": record["folded_messages"], "card_digest": record["card_digest"],
                "read_more": {"tool": "result.read", "arguments": {}},
            }]
            value = {**measured(), "reductions": reductions, "cleanup": cleanup}
            rewritten = next(
                (index for index in range(max(len(result), len(messages)))
                 if index >= len(messages) or index >= len(result)
                 or result[index] != messages[index]),
                None,
            )
            cleanup.update(
                applied=True, after_tokens=value["admission_tokens"],
                saved_tokens=before["admission_tokens"] - value["admission_tokens"],
                cache_invalidation_from_message=rewritten,
                reason="minimum_reached"
                if before["admission_tokens"] - value["admission_tokens"] >= minimum
                else cleanup["reason"],
            )
    if value["over_focus"]:
        missing = required_items(system, tools, result, output_schema)
        # Include every still-carried segment that could not be removed safely.
        # These are jointly unfit, not individually declared absent/truncated.
        for index, message in enumerate(result):
            if message.get("role") in {"tool", "assistant"}:
                missing.append({"field": f"messages[{index}]",
                                "estimated_tokens": estimate_tokens(_text(message))})
        fixed_overflow = value["fixed_admission_tokens"] > value["focus"]
        raise DomainError(
            "CONTEXT_INCOMPLETE",
            "固定系统提示、工具定义与必需技能已超过当前模型窗口预算。"
            "请核对模型的上下文窗口配置，或选择窗口足够的模型后重新发起。"
            if fixed_overflow else
            "必需上下文超过当前模型预算，请缩小范围、清理本次携带或开新会话。",
            detail={"missing": missing, "context_budget": value,
                    "reason_key": "fixed_context_exceeds_window" if fixed_overflow
                    else "required_context_exceeds_window"},
            recovery={"action": "configure_model_context_window" if fixed_overflow
                      else "reduce_required_context", "new_run_required": fixed_overflow},
        )
    return result, value
