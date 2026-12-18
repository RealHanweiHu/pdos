"""Native assistant continuation and the function-call wire shared by every route.

Continuation is private protocol data, never a business instruction or authority.
The format is selected from the server route, not from model output. Model-specific
repairs live in .quirks and are selected by the route; this
module names no model and no business tool (P206).
"""

import json
import re
from copy import deepcopy
from urllib.parse import urlsplit

from pdos_next.errors import DomainError

from .client import json_value
from .quirks import (
    ENVELOPE_RULES,
    MINIMAX_CODEC,
    decimal_text,
    inline_refs,
    optional_objects,
    quirks_for,
)

__all__ = ["inline_refs", "optional_objects"]
FUNCTIONS_CODEC = "openai-functions/v1"
FUNCTION_CODECS = {MINIMAX_CODEC, FUNCTIONS_CODEC}
FINISH_TOOL = "pdos_agent_output"
ASK_TOOL = "ask_clarifying_questions"


def native_channels(schema):
    return isinstance(schema, dict) and schema.get("title") in {
        "PaiReplyChannels", "PaiGroundedReplyChannels", "PaiTextFirstReplyChannels",
    }


def cache_example(route, schema):
    """A wire-only protocol example before varying run data, never an executable call."""
    if (not quirks_for(route).protocol_example
            or not isinstance(schema, dict) or schema.get("title") != "PaiGroundedReplyChannels"):
        return []
    call_id = "pdos_protocol_example"
    return [
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": call_id, "type": "function", "function": {
                "name": FINISH_TOOL, "arguments": '{"status":"completed","summary":"格式示例"}',
            },
        }]},
        {"role": "tool", "tool_call_id": call_id,
         "content": "协议示例结束。本次用户请求在下文；示例没有执行任何业务操作。"},
    ]


def report_tools(schema):
    """The two non-executing functions, in the order registered by reply_channels."""
    answer, questions = inline_refs(schema)["anyOf"]
    return [
        {"name": FINISH_TOOL, "description": "Report a structured answer or unfinished work.",
         "parameters": answer},
        {"name": ASK_TOOL, "description": "Ask the user for information needed to continue.",
         "parameters": questions},
    ]


def sent_tools(tools, schema):
    """The main run's tool list as sent: the two reports first, then the business tools.

    Providers render the tool list ahead of the system prompt, so whatever follows the
    first changed tool is read again at full price. The reports never change within a
    run while a loaded skill appends tools (P202), so they stay in front of them (P291).
    """
    return [*report_tools(schema), *tools]


def response_codec(protocol, base_url, mode="auto"):
    if mode not in {"auto", "tools"}:
        return "native-schema/v1"
    target = urlsplit(base_url)
    return (
        MINIMAX_CODEC
        if (
            protocol == "openai-compatible"
            and target.scheme == "https"
            and target.port in {None, 443}
            and target.hostname in {"api.minimax.cn", "api.minimax.io"}
            and target.path.rstrip("/") == "/v1"
        )
        else FUNCTIONS_CODEC if mode == "tools" else "native-schema/v1"
    )


def wire_schemas(route, tools, output_schema):
    """Tool definitions and the output schema as this route sends them.

    Admission measures what this returns, so the estimate follows the request.
    """
    return quirks_for(route).wire_schemas(tools, output_schema)


def tool_name(name):
    return name.replace("_", "_1").replace(".", "_0")


def business_name(name):
    return re.sub(r"_([01])", lambda match: "." if match[1] == "0" else "_", name)


def resolve_name(name, known):
    """The sent tool a mangled returned name stands for, else the name unchanged.

    D840: the wire escapes "_" as "_1" and "." as "_0", and a model writing the name
    back can get an escape wrong (12-06: ``work.status__update.create`` for
    ``work.status_update.create``), which then failed as an unregistered tool. Only a
    name that was not sent, and that matches exactly one sent name once "_" and "."
    are ignored, is mapped; nothing outside the tools sent this turn is ever chosen.
    """
    if not known or name in known:
        return name

    def bare(value):
        return re.sub(r"[._]", "", value)

    matches = [item for item in known if bare(item) == bare(name)]
    return matches[0] if len(matches) == 1 else name


def tool_schemas(tools):
    """Registered input schemas by business tool name, from the definitions sent."""
    return {tool["name"]: tool.get("parameters") for tool in tools or ()
            if isinstance(tool, dict) and isinstance(tool.get("name"), str)}


def business_arguments(route, name, arguments, schema=None, *, rules=None, decimals=True):
    """A returned call's arguments as they are recorded, read against its registered schema.

    The route's quirk profiles repair only values the schema can never accept (see
    .quirks); then decimals take their text form. Without the tool's schema nothing is
    changed. ``rules`` and ``decimals`` reproduce what older ledgers recorded.
    """
    value = quirks_for(route).decode_arguments(name, arguments, schema, rules=rules)
    return decimal_text(value, schema) if decimals else value


def finish_tool(schema):
    return {
        "type": "function",
        "function": {
            "name": FINISH_TOOL,
            "description": "Return the structured response for this turn, including questions or "
            "unfinished work. This reports model output only; it never executes or approves a "
            "business action. Use business tools first when the goal needs actual work.",
            "parameters": schema,
        },
    }


def public_text(content):
    if content is None:
        return ""
    if not isinstance(content, str):
        raise ValueError("Text content required")
    value = content
    while value.lstrip().startswith("<think>"):
        text = value.lstrip()[len("<think>") :]
        if "</think>" not in text:
            raise ValueError("Incomplete reasoning envelope")
        value = text.split("</think>", 1)[1]
    return value


def private_continuation(route, message):
    # Response-only names/audio/diagnostics are not request messages. Preserve the
    # complete supported text, thinking and native tool-call fields byte-for-byte.
    fields = {
        key: deepcopy(message[key])
        for key in ("role", "content", "reasoning_content", "tool_calls")
        if key in message and (key != "reasoning_content" or message[key] is not None)
    }
    if fields.get("role") != "assistant" or not isinstance(fields.get("content") or "", str):
        raise ValueError("Assistant text required")
    if "reasoning_content" in fields and not isinstance(fields["reasoning_content"], str):
        raise ValueError("Reasoning continuation must be text")
    return {"protocol": route.protocol, "route_digest": route.digest, "message": fields}


def restore_assistant(route, message, *, native=False, tools=()):
    saved = message.get("provider_continuation")
    if saved is None:
        return None
    try:
        if (
            set(saved) != {"protocol", "route_digest", "message"}
            or saved["protocol"] != route.protocol
            or saved["route_digest"] != route.digest
            or route.protocol != "openai-compatible"
            or message["role"] != "assistant"
        ):
            raise ValueError
        wire_message = saved["message"]
        if set(wire_message) - {"role", "content", "reasoning_content", "tool_calls"}:
            raise ValueError
        if wire_message.get("role") != "assistant":
            raise ValueError
        text = (
            public_text(wire_message.get("content"))
            if route.agent_response_codec == MINIMAX_CODEC
            else (wire_message.get("content") or "")
        )
        if text != message.get("content", ""):
            raise ValueError
        if ("reasoning_content" in wire_message
                and not isinstance(wire_message["reasoning_content"], str)):
            raise ValueError
        normal, finish_ids = [], []
        schemas = tool_schemas(tools)
        for call in wire_message.get("tool_calls") or []:
            if call["type"] != "function" or not isinstance(call["function"]["arguments"], str):
                raise ValueError
            if call["function"]["name"] == FINISH_TOOL or (
                native and call["function"]["name"] == ASK_TOOL
            ):
                if not native and route.agent_response_codec not in FUNCTION_CODECS:
                    raise ValueError
                finish_ids.append(call["id"])
            else:
                normal.append(
                    {
                        "id": call["id"],
                        "name": business_name(call["function"]["name"]),
                        "arguments": json_value(call["function"]["arguments"]),
                    }
                )
        saved_calls = message.get("tool_calls", [])
        # A historical batch can contain a repaired call next to a raw one. Match each
        # call in order and replay the native message.
        if len(normal) != len(saved_calls):
            raise ValueError
        for call, recorded in zip(normal, saved_calls, strict=True):
            if call == recorded:
                continue
            # D840: a call recorded under its resolved name (older ones keep the raw one).
            call = {**call, "name": resolve_name(call["name"], schemas)}
            if call == recorded:
                continue
            schema = schemas.get(call["name"])
            # Older ledgers kept decimals as numbers, and before that recorded only the
            # array envelopes repaired.
            if not any({**call, "arguments": business_arguments(
                route, call["name"], call["arguments"], schema, rules=rules, decimals=decimals,
            )} == recorded for rules, decimals in (
                (None, True), (None, False), (ENVELOPE_RULES, False))):
                raise ValueError
        if (
            finish_ids and (normal or len(finish_ids) != 1 or len(wire_message["tool_calls"]) != 1)
        ):
            raise ValueError
        messages = [deepcopy(wire_message)]
        if finish_ids:
            # The function records output only. Acknowledge receipt before a later
            # user answer; this is not a domain receipt or approval.
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": finish_ids[0],
                    "content": json.dumps({"response_received": True}),
                }
            )
        return messages
    except (ValueError, TypeError, KeyError, AttributeError):
        raise DomainError("VERSION_CONFLICT", "原模型协议续接与当前消息或路由不一致。") from None
