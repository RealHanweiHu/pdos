"""Version-bound main-graph wire layout, applied after admission.

The graph keeps the signed envelope first for snapshots and reversible reduction.
Layout 2 sends the preloaded skills and a frozen assistant separator before the
envelope. The native-answer candidate replaces the separator with a user-role
block for fixed scope data, and identifies the skill and envelope cache boundaries.
Child graphs retain their own protocol.
"""

import json

from .prompts import NATIVE_OUTPUT_VERSIONS, RECALL_VERSIONS

LAYOUT_PROMPT_VERSIONS = RECALL_VERSIONS | {"1.2.0-layout-draft", "1.3.0-turn-times-draft"}
# Byte-frozen: it is part of the reusable prefix of every run.
OPENING_REPLY = "Acknowledged."
NO_SKILL = "No skill is preloaded for this run."


def enabled(version, isolation="main"):
    return isolation == "main" and version in LAYOUT_PROMPT_VERSIONS


def _dump(value):
    return json.dumps(value, ensure_ascii=False)


def typed(version, isolation, kind, source, body, *, legacy):
    """A server-authored user message: typed in layout 2, ``legacy`` text otherwise."""
    if not enabled(version, isolation):
        return {"role": "user", "content": legacy}
    return {"role": "user", "content": _dump({"type": kind, "source": source, **body})}


def _is_typed(message):
    try:
        value = json.loads(message.get("content", ""))
    except (TypeError, ValueError):
        return False
    return isinstance(value, dict) and isinstance(value.get("type"), str)


PAGE_MATERIAL_BOUNDARY = (
    "\n\n当前页面资料（请按服务器权限重新读取固定版本；未保存输入仅供讨论）：\n"
)

def _envelope(message):
    """The run envelope as sent: typed, reference data first, the request last."""

    try:
        value = json.loads(message["content"])
    except (KeyError, TypeError, ValueError):
        return message
    if not isinstance(value, dict) or not isinstance(value.get("goal"), str):
        return message
    request, boundary, material = value["goal"].partition(PAGE_MATERIAL_BOUNDARY)
    rest = {key: child for key, child in value.items() if key != "goal"}
    return {**message, "content": _dump({
        "type": "run_envelope", "source": "server", **rest,
        **({"page_material": material} if boundary else {}),
        "goal": request,
    })}


def arranged(messages, *, version, isolation, skills=()):
    """Wire messages and the number of leading skill messages (None for layout 1).

    ``skills`` are the run's loaded skill bindings in load order; the preloaded ones
    come first and match the leading skill bodies one to one.
    """
    if not enabled(version, isolation) or not messages:
        return messages, None
    end = 1
    while (end < len(messages) and messages[end].get("role") == "user"
           and not _is_typed(messages[end])):
        end += 1
    bodies = []
    for index, message in enumerate(messages[1:end]):
        binding = skills[index] if index < len(skills) else None
        header = {"type": "skill_body", "source": "server",
                  "skill": getattr(binding, "key", None),
                  "version": getattr(binding, "version", None)}
        bodies.append({**message, "content": _dump(header) + "\n" + message["content"]})
    if not bodies:
        bodies = [{"role": "user", "content": _dump({
            "type": "skill_body", "source": "server", "skill": None, "note": NO_SKILL,
        })}]
    if version in NATIVE_OUTPUT_VERSIONS:
        # Only the adapter consumes cache_boundary. These marks come from the assembler,
        # never from a string inside a skill, tool result or user goal.
        bodies[-1] = {**bodies[-1], "cache_boundary": "skills"}
        envelope = json.loads(_envelope(messages[0])["content"])
        context = dict(envelope.get("context", {}))
        fixed = {key: context.pop(key) for key in ("category", "product", "project", "sources")
                 if key in context}
        reference = {"role": "user", "content": _dump({
            "type": "run_context", "source": "server", "context": fixed,
        })}
        envelope["context"] = context
        request = {"role": "user", "content": _dump(envelope), "cache_boundary": "envelope"}
        return [*bodies, reference, request, *messages[end:]], len(bodies)
    return [*bodies, {"role": "assistant", "content": OPENING_REPLY},
            _envelope(messages[0]), *messages[end:]], len(bodies)


def arrange(messages, *, version, isolation, skills=()):
    return arranged(messages, version=version, isolation=isolation, skills=skills)[0]
