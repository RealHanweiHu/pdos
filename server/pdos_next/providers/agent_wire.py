"""Native assistant continuation and the documented MiniMax function interface.

Continuation is private protocol data, never a business instruction or authority.
The format is selected from the server route, not from model output.
"""

import json
import re
from copy import deepcopy
from urllib.parse import urlsplit

from pdos_next.errors import DomainError

from .client import json_value

MINIMAX_CODEC = "minimax-functions/v1"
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
    if (getattr(route, "agent_response_codec", None) != MINIMAX_CODEC
            or getattr(route, "model", None) != "MiniMax-M3"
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


def inline_refs(schema):
    """The same JSON Schema with its local ``#/$defs/...`` references written out.

    MiniMax-M3 does not resolve ``$ref`` in function parameters. An array under a
    referenced object comes back as ``{"item": ...}`` and the arguments stop there,
    mid-object, in an otherwise complete reply (2026-11-18: 8 of 8 replayed final
    outputs with question options were cut; 0 of 6 once the references were written
    out; evidence: pdos-next-prompt-layout-ab-20261117/diagnosis.md). A schema that
    refers to itself, or to anything but its own ``$defs``, is returned unchanged.
    """
    if not isinstance(schema, dict):
        return schema
    definitions = schema.get("$defs") or {}

    def expand(node, open_names):
        if isinstance(node, list):
            return [expand(item, open_names) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            prefix, _, name = str(node["$ref"]).rpartition("/")
            if prefix != "#/$defs" or name not in definitions or name in open_names:
                raise LookupError(node["$ref"])
            return {
                **expand(definitions[name], open_names | {name}),
                **{key: expand(value, open_names) for key, value in node.items()
                   if key != "$ref"},
            }
        return {key: expand(value, open_names) for key, value in node.items()
                if key != "$defs"}

    try:
        return expand(schema, frozenset())
    except LookupError:
        return schema


def optional_objects(schema):
    """Optional object parameters declared as ``anyOf [object, null]`` sent as the object.

    MiniMax-M3 drops a large object under such a parameter: the model writes it (the
    output tokens are billed) and the arguments come back with ``null`` in its place.
    2026-11-22, D652: a 22-task plan draft under ``work.plan.apply`` came back null 3
    of 5 times with the null branch and 0 of 5 without it, at the same output budget
    (evidence: pdos-next-context-d642-20261122). Only a property that defaults to
    null is changed, so leaving it out still means the same thing to the server, and
    the registered schema it validates against is not touched.
    """
    if isinstance(schema, list):
        return [optional_objects(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    value = {key: optional_objects(item) for key, item in schema.items()}
    properties = value.get("properties")
    if isinstance(properties, dict):
        for name, item in properties.items():
            branches = item.get("anyOf") if isinstance(item, dict) else None
            if (not isinstance(branches, list) or len(branches) != 2
                    or {"type": "null"} not in branches or "default" not in item
                    or item["default"] is not None):
                continue
            kept = next(branch for branch in branches if branch != {"type": "null"})
            if not isinstance(kept, dict) or kept.get("type") != "object":
                continue
            properties[name] = {
                **{key: part for key, part in item.items() if key not in {"anyOf", "default"}},
                **kept,
            }
    return value


def wire_schemas(route, tools, output_schema):
    """Tool definitions and the output schema as this route sends them.

    Admission measures what this returns, so the estimate follows the request.
    """
    if getattr(route, "agent_response_codec", None) != MINIMAX_CODEC:
        return tools, output_schema
    return [
        {**tool, "parameters": optional_objects(inline_refs(tool["parameters"]))}
        if isinstance(tool, dict) and "parameters" in tool else tool
        for tool in tools or []
    ], optional_objects(inline_refs(output_schema))


def tool_name(name):
    return name.replace("_", "_1").replace(".", "_0")


def business_name(name):
    return re.sub(r"_([01])", lambda match: "." if match[1] == "0" else "_", name)


def business_arguments(route, name, arguments):
    """Decode known MiniMax-M3 array envelopes before recording the domain call."""
    if (
        route.agent_response_codec != MINIMAX_CODEC
        or route.model != "MiniMax-M3"
        or not isinstance(arguments, dict)
    ):
        return arguments
    if name == "category.create":
        return _category_arguments(arguments)
    if name != "proposal.create":
        return arguments

    groups = _json_container(arguments.get("groups"), dict)
    if not isinstance(groups, dict):
        return arguments

    groups = dict(groups)
    if "items" in groups:
        items = _proposal_list(groups["items"])
        if isinstance(items, list):
            items = [
                {**item, "source_refs": _proposal_list(item["source_refs"], empty_string=True)}
                if isinstance(item, dict) and "source_refs" in item else item
                for item in items
            ]
        groups["items"] = items
    if "questions" in groups:
        groups["questions"] = _proposal_list(groups["questions"], empty_string=True)
    return {**arguments, "groups": groups}


_CONTENT_LISTS = {
    "boundary": ("includes", "excludes", "criteria", "edge_cases"),
    "segment": ("jtbd", "buying_criteria", "channels", "regions"),
}


def _category_arguments(arguments, *, empty_fields=True):
    groups = arguments.get("groups")
    if not isinstance(groups, dict):
        return arguments
    groups = dict(groups)
    parameters = groups.get("parameters")
    if empty_fields and isinstance(parameters, list):
        optional_text = {"unit", "standard_condition", "method", "acceptance_criterion"}
        groups["parameters"] = [
            {key: None if key in optional_text and value == {} else value
             for key, value in item.items()} if isinstance(item, dict) else item
            for item in parameters
        ]
    if not isinstance(groups.get("knowledge"), list):
        return {**arguments, "groups": groups}
    knowledge = []
    for row in groups["knowledge"]:
        if isinstance(row, dict) and isinstance(row.get("content"), dict):
            content = row["content"]
            decoded = {}
            for field in _CONTENT_LISTS.get(str(row.get("kind")), ()):
                wrapper = content.get(field)
                if isinstance(wrapper, dict) and wrapper.keys() == {"item"}:
                    item = wrapper["item"]
                    if isinstance(item, (list, str, dict)):
                        decoded[field] = item if isinstance(item, list) else [item]
            if empty_fields and row.get("kind") == "competitor":
                decoded.update({key: [] for key in ("metrics", "features", "prices")
                                if content.get(key) == {}})
            if decoded:
                row = {**row, "content": {**content, **decoded}}
        knowledge.append(row)
    return {**arguments, "groups": {**groups, "knowledge": knowledge}}


def _json_container(value, expected):
    if isinstance(value, str):
        try:
            decoded = json_value(value)
        except (ValueError, RecursionError):
            return value
        if isinstance(decoded, expected):
            return decoded
    return value


def _proposal_list(value, *, empty_string=False):
    # The envelope names the array element. A bare object is still invalid.
    if isinstance(value, dict) and value.keys() == {"item"}:
        item = value["item"]
        if isinstance(item, dict):
            return [item]
        if isinstance(item, list):
            return item
    if empty_string and value == "":
        return []
    return _json_container(value, list)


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


def restore_assistant(route, message, *, native=False):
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
        # A historical batch can contain a decoded proposal and a still-raw
        # category draft. Match each call in order and replay the native message.
        if len(normal) != len(saved_calls):
            raise ValueError
        for call, recorded in zip(normal, saved_calls, strict=True):
            if call != recorded and {
                **call, "arguments": business_arguments(route, call["name"], call["arguments"]),
            } != recorded:
                # Older category ledgers have only the lists decoded.
                if not (route.agent_response_codec == MINIMAX_CODEC and route.model == "MiniMax-M3"
                        and call["name"] == "category.create"
                        and isinstance(call["arguments"], dict)
                        and {**call, "arguments": _category_arguments(
                            call["arguments"], empty_fields=False,
                        )} == recorded):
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
