"""Native tools + JSON schema + bounded SSE for the two configured model protocols.

Official protocol references verified 2026-10-08:
https://developers.openai.com/api/docs/guides/structured-outputs
https://platform.claude.com/docs/en/build-with-claude/structured-outputs
https://platform.claude.com/docs/en/build-with-claude/streaming
MiniMax text/function continuation verified 2026-10-16:
https://platform.minimax.cn/docs/api-reference/text-openai-api
https://platform.minimax.cn/docs/api-reference/text-chat-openai
The host authorizes every attempt; this transport never retries a possibly sent request.
"""

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from time import monotonic

import httpx

from pdos_next.agent.kernel.daily_reply import SCHEMA as DAILY_TEXT
from pdos_next.agent.kernel.types import (
    REPORT_ISSUES,
    UNPARSED_ARGUMENTS,
    ModelTurn,
    ToolCall,
)
from pdos_next.core.egress_address import PublicHTTPTransport
from pdos_next.errors import DomainError
from pdos_next.providers.agent_wire import (
    ASK_TOOL,
    FINISH_TOOL,
    FUNCTION_CODECS,
    MINIMAX_CODEC,
    business_arguments,
    business_name,
    cache_example,
    finish_tool,
    native_channels,
    private_continuation,
    public_text,
    report_tools,
    resolve_name,
    restore_assistant,
    sent_tools,
    tool_name,
    tool_schemas,
    wire_schemas,
)
from pdos_next.providers.client import _identifier, _usage, json_value
from pdos_next.providers.types import ProviderError, ProviderRoute, ProviderTokenCount

# D718: a streamed reply may use this many times response_bytes in raw SSE bytes; the
# assembled body is still held to response_bytes itself.
STREAM_FRAMING_ALLOWANCE = 16
# D718: the longest silence allowed between streamed bytes of one reply.
STREAM_READ_SECONDS = 180
# D718: a reply requested whole (a route with streaming off) arrives only when
# generation ends, so its read limit covers the whole generation.
WHOLE_READ_SECONDS = 300
# D718: which structural check refused a complete reply (an identifier, no text).
_PARSE_CAUSES = {
    "Output function cannot mix with business calls": "report_mixed_with_calls",
    "Duplicate call ids": "duplicate_call_ids",
    "Output over the requested limit": "output_over_limit",
    "One choice required": "choice_count",
    "Native function required": "non_function_call",
    "Unsupported model output block": "unsupported_block",
}
_PROMPT_CACHE_ALLOWED = ContextVar("pdos_anthropic_prompt_cache_allowed", default=True)


@contextmanager
def prompt_cache_policy(allowed):
    """Host-only dispatch fact; preserves the existing synthetic client's turn interface."""
    token = _PROMPT_CACHE_ALLOWED.set(allowed is True)
    try:
        yield
    finally:
        _PROMPT_CACHE_ALLOWED.reset(token)


def _cache_mark(message):
    content = message["content"]
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    else:
        content = [dict(block) for block in content]
    if content:
        content[-1]["cache_control"] = {"type": "ephemeral"}
    message["content"] = content


def request_body(route, system, messages, tools, output_schema, streaming,
                 *, prompt_cache_allowed=None):
    if prompt_cache_allowed is None:
        prompt_cache_allowed = _PROMPT_CACHE_ALLOWED.get()
    streaming = streaming and route.streaming
    if output_schema == DAILY_TEXT:
        if tools or len(messages) != 1 or messages[0].get("role") != "user":
            raise ValueError("Standalone text requires a single user message and no tools")
        if route.protocol == "anthropic-native":
            return {"model": route.model, "system": system, "messages": messages,
                    "max_tokens": route.max_output_tokens, "stream": streaming}
        history = [{"role": "system", "content": system}, *messages]
        body = {"model": route.model, "messages": history,
                route.openai_output_parameter: route.max_output_tokens, "stream": streaming}
        if streaming:
            body["stream_options"] = {"include_usage": True}
        if route.openai_reasoning_effort is not None:
            body["reasoning_effort"] = route.openai_reasoning_effort
        if route.agent_response_codec == MINIMAX_CODEC:
            body["reasoning_split"] = True
        return body
    registered = tools
    # MiniMax-M3 cuts arguments short under an unresolved $ref (see .quirks).
    tools, output_schema = wire_schemas(route, tools, output_schema)
    native = native_channels(output_schema)
    definitions = [{**t, "name": tool_name(t["name"])} for t in tools]
    if native:
        definitions = sent_tools(definitions, output_schema)
    if route.protocol == "openai-compatible":
        history = [{"role": "system", "content": system}]
        for message in messages:
            restored = restore_assistant(route, message, native=native, tools=registered)
            if restored is not None:
                history.extend(restored)
                continue
            value = dict(message)
            value.pop("cache_boundary", None)
            value.pop("provider_continuation", None)
            if value.get("tool_calls"):
                value["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": tool_name(c["name"]),
                            # D596: written as the text it is; escaping every Chinese
                            # character to \uXXXX only made the request longer.
                            "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                        },
                    }
                    for c in value["tool_calls"]
                ]
            history.append(value)
            if prompt_cache_allowed and message.get("cache_boundary") == "skills":
                history.extend(cache_example(route, output_schema))
        body = {
            "model": route.model,
            "messages": history,
            route.openai_output_parameter: route.max_output_tokens,
            "stream": streaming,
            **({"stream_options": {"include_usage": True}} if streaming else {}),
        }
        if route.openai_reasoning_effort is not None:
            body["reasoning_effort"] = route.openai_reasoning_effort
        if definitions:
            body["tools"] = [{"type": "function", "function": t} for t in definitions]
        if native or route.agent_response_codec in FUNCTION_CODECS:
            if not native:
                body.setdefault("tools", []).append(finish_tool(output_schema))
            if route.agent_response_codec == MINIMAX_CODEC:
                body["reasoning_split"] = True
        elif route.openai_response_mode in {"auto", "json_schema"}:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "agent_output", "schema": output_schema, "strict": True,
            }}
        else:
            # Dynamic schemas belong at the context tail, never in the frozen prefix.
            history.append({"role": "user", "content":
                "Return the final response as a JSON object matching this JSON Schema. "
                "Use the available business tools first when needed. Do not wrap JSON in "
                "Markdown. JSON Schema: " + json.dumps(output_schema, ensure_ascii=False)})
            if route.openai_response_mode == "json_object":
                body["response_format"] = {"type": "json_object"}
        return body
    history = []
    for message in messages:
        role, content = message["role"], message.get("content", "")
        saved = message.get("provider_continuation")
        if saved is not None:
            if (not native or not isinstance(saved, dict) or saved.get("protocol") != route.protocol
                    or saved.get("route_digest") != route.digest or role != "assistant"
                    or message.get("tool_calls")):
                raise DomainError("VERSION_CONFLICT", "原模型协议续接不能用于其他协议。")
            blocks = saved.get("blocks", [])
            if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
                raise DomainError("VERSION_CONFLICT", "原模型收尾消息缺少内容块。")
            reports = [b for b in blocks if b.get("type") == "tool_use"]
            if (len(reports) != 1 or reports[0].get("name") not in {FINISH_TOOL, ASK_TOOL}
                    or not reports[0].get("id") or not isinstance(reports[0].get("input"), dict)
                    or any(b.get("type") not in {"text", "tool_use"} for b in blocks)
                    or "".join(b["text"] for b in blocks if b["type"] == "text") != content):
                raise DomainError("VERSION_CONFLICT", "收尾函数与原模型消息不一致。")
            history.append({"role": "assistant", "content": blocks})
            value = {"role": "user", "content": [{"type": "tool_result",
                     "tool_use_id": reports[0]["id"], "content": '{"response_received":true}'}]}
        elif role == "tool":
            value = {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": message["tool_call_id"],
                        "content": content,
                    }
                ],
            }
        elif role == "assistant" and message.get("tool_calls"):
            blocks = ([{"type": "text", "text": content}] if content else []) + [
                {
                    "type": "tool_use",
                    "id": c["id"],
                    "name": tool_name(c["name"]),
                    "input": c["arguments"],
                }
                for c in message["tool_calls"]
            ]
            value = {"role": role, "content": blocks}
        else:
            value = {"role": role, "content": content}
        if (native and prompt_cache_allowed
                and message.get("cache_boundary") in {"skills", "envelope"}):
            _cache_mark(value)
        if native and isinstance(value["content"], str):
            if role == "assistant" and not content:
                continue  # An empty reply awaiting repair has no native text block.
            value["content"] = [{"type": "text", "text": value["content"]}]
        if history and history[-1]["role"] == value["role"] and isinstance(value["content"], list):
            previous = history[-1]["content"]
            if isinstance(previous, str):
                previous = [{"type": "text", "text": previous}]
            history[-1]["content"] = previous + value["content"]
        else:
            history.append(value)
    if history and prompt_cache_allowed and not native:
        _cache_mark(history[0])
        if len(history) > 1:
            _cache_mark(history[-1])
    return {
        "model": route.model,
        "system": [{"type": "text", "text": system,
                    **({"cache_control": {"type": "ephemeral"}} if prompt_cache_allowed else {})}],
        "messages": history,
        "tools": [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in definitions
        ],
        **({} if native else
           {"output_config": {"format": {"type": "json_schema", "schema": output_schema}}}),
        "max_tokens": route.max_output_tokens,
        "stream": streaming,
    }


class PublicTextStream:
    """Remove private thinking envelopes, including tags split across provider frames."""

    def __init__(self, emit):
        self.emit = emit
        self.pending = ""
        self.private = False

    def feed(self, event):
        self.pending += event["text"]
        while self.pending:
            tag = "</think>" if self.private else "<think>"
            before, found, rest = self.pending.partition(tag)
            if found:
                self.publish(before)
                self.private = not self.private
                self.pending = rest
                continue
            keep = next((n for n in range(len(tag) - 1, 0, -1)
                         if before.endswith(tag[:n])), 0)
            self.publish(before[:-keep] if keep else before)
            self.pending = before[-keep:] if keep else ""
            break

    def publish(self, text):
        if text and not self.private:
            self.emit({"type": "daily_text_delta", "text": text})

    def finish(self):
        if self.private:
            raise ValueError("Incomplete private text block")
        self.publish(self.pending)
        self.pending = ""


_ANSWER_FLUSH_MARKERS = ("\n", "。", "！", "？", ". ", "! ", "? ")


class AnswerTextStream:
    """Stream public prose for business turns: strip <think>, drop JSON, coalesce chunks."""

    def __init__(self, emit, *, min_chunk_chars=24):
        self.emit = emit
        self.min_chunk_chars = min_chunk_chars
        self.buffer = ""
        self.decided = False
        self.suppressed = False
        self._public = PublicTextStream(self._accept_public)

    def feed(self, event):
        self._public.feed(event)

    def _accept_public(self, event):
        if self.suppressed:
            return
        text = event["text"]
        if not text:
            return
        self.buffer += text
        if not self.decided:
            stripped = self.buffer.lstrip()
            if not stripped:
                return
            self.decided = True
            if stripped[0] in {"{", "["}:
                self.suppressed = True
                self.buffer = ""
                return
        if self._should_flush():
            self._flush()

    def _should_flush(self):
        return len(self.buffer) >= self.min_chunk_chars or any(
            marker in self.buffer for marker in _ANSWER_FLUSH_MARKERS
        )

    def _flush(self):
        if self.buffer and self.decided and not self.suppressed:
            chunk = self.buffer
            self.buffer = ""
            self.emit({"type": "answer_text_delta", "text": chunk})

    def finish(self):
        self._public.finish()
        self._flush()


def _daily_turn(body, route, usage, request_id):
    if route.protocol == "openai-compatible":
        [choice] = body["choices"]
        message = choice["message"]
        stop = choice["finish_reason"]
        if stop == "length":
            raise ProviderError("PROVIDER_OUTPUT_TRUNCATED", usage=usage)
        if (stop != "stop" or message.get("role") != "assistant" or message.get("tool_calls")
                or message.get("refusal")):
            raise ProviderError("PROVIDER_REFUSAL", usage=usage)
        content = message["content"]
    else:
        if body["stop_reason"] == "max_tokens":
            raise ProviderError("PROVIDER_OUTPUT_TRUNCATED", usage=usage)
        if body["stop_reason"] != "end_turn" or any(
            b["type"] != "text" for b in body["content"]
        ):
            raise ProviderError("PROVIDER_REFUSAL", usage=usage)
        content = "".join(block["text"] for block in body["content"])
    parts = []
    public = PublicTextStream(lambda event: parts.append(event["text"]))
    public.feed({"text": content})
    public.finish()
    text = "".join(parts)
    if not text.strip() or usage.output_tokens > route.max_output_tokens:
        raise ValueError("Invalid daily response")
    return ModelTurn(text=text, usage=usage, request_id=request_id)


def parse_turn(body, route, request_id=None, *, output_schema=None, tools=None):
    """One complete provider reply as a ModelTurn.

    ``tools`` are the registered definitions this request sent; a route's quirk
    profile repairs returned arguments only against these schemas (P206).
    """
    valid_request_id = usage = None
    schemas = tool_schemas(tools)
    try:
        valid_request_id = _identifier(request_id or body.get("id"))
        usage = _usage(body, route.protocol)
        if output_schema == DAILY_TEXT:
            return _daily_turn(body, route, usage, valid_request_id)
        calls, text, continuation, native_output = [], "", None, None
        native = native_channels(output_schema)
        report = None
        if route.protocol == "openai-compatible":
            if len(body["choices"]) != 1:
                raise ValueError("One choice required")
            choice = body["choices"][0]
            if choice["finish_reason"] == "length":
                raise ProviderError("PROVIDER_OUTPUT_TRUNCATED", usage=usage)
            if choice["finish_reason"] not in {"stop", "tool_calls"}:
                raise ProviderError("PROVIDER_REFUSAL", usage=usage)
            message = choice["message"]
            if message.get("refusal") or message.get("role") != "assistant":
                raise ProviderError("PROVIDER_REFUSAL", usage=usage)
            minimax = route.agent_response_codec == MINIMAX_CODEC
            text = public_text(message.get("content")) if minimax else message.get("content") or ""
            unparsed = {}

            def reports(call):
                return (native and call["function"]["name"] in {ASK_TOOL, FINISH_TOOL}
                        or route.agent_response_codec in FUNCTION_CODECS
                        and call["function"]["name"] == FINISH_TOOL)

            # P185: a report written in the same turn as business calls came too early.
            # Nothing has run and the reply is complete, so the business calls are kept
            # and the report is left out, here and in the message replayed to the
            # provider; the model reports again once it has their results.
            requested = message.get("tool_calls") or []
            kept = [call for call in requested
                    if not (call["type"] == "function" and reports(call))]
            if kept and len(kept) < len(requested):
                message = {**message, "tool_calls": kept}
            for call in message.get("tool_calls") or []:
                if call["type"] != "function":
                    raise ValueError("Native function required")
                wire_name = call["function"]["name"]
                finishing = reports(call)
                if finishing:
                    report = wire_name
                try:
                    arguments = json_value(call["function"]["arguments"])
                    if native and finishing and not isinstance(arguments, dict):
                        raise ValueError("A report requires an object")
                except ValueError:
                    # D611: the reply is complete and its usage known, and the output
                    # function runs nothing, so arguments that are not JSON (MiniMax-M3
                    # has cut them off mid-object, D610) are a known, billable turn. An
                    # empty result sends it to the graph's bounded format repair, as a
                    # badly written result_json does (D244). D718: a business call
                    # written this way has run nothing either, so it is answered with a
                    # validation error the model can act on, not an unknown outcome.
                    if not finishing and isinstance(call["function"]["arguments"], str):
                        marked = {UNPARSED_ARGUMENTS: _broken_shape(call["function"]["arguments"])}
                        calls.append(ToolCall(
                            id=call["id"], name=resolve_name(business_name(wire_name), schemas),
                            arguments=marked))
                        unparsed[call["id"]] = json.dumps(marked)
                        continue
                    if (
                        not finishing
                        or len(message["tool_calls"]) != 1
                        or not isinstance(call["function"]["arguments"], str)
                    ):
                        raise
                    ToolCall(id=call["id"], name=wire_name, arguments={})
                    native_output = {}
                    # The broken text is not sent back: the stored native message
                    # carries an empty object in its place.
                    message = {**message, "tool_calls": [
                        {**call, "function": {**call["function"], "arguments": "{}"}},
                    ]}
                    continue
                if finishing:
                    if len(message["tool_calls"]) != 1 or not isinstance(arguments, dict):
                        raise ValueError("Output function cannot mix with business calls")
                    # Validate the protocol identity without exposing an executable tool.
                    ToolCall(id=call["id"], name=wire_name, arguments=arguments)
                    native_output = arguments
                    continue
                name = resolve_name(business_name(call["function"]["name"]), schemas)
                calls.append(
                    ToolCall(
                        id=call["id"],
                        name=name,
                        arguments=business_arguments(route, name, arguments, schemas.get(name)),
                    )
                )
            if unparsed:
                # The stored native message is replayed to the provider with the results
                # and must decode to the recorded call, so it carries the same marker
                # where the broken text was; the broken text itself is not kept.
                message = {**message, "tool_calls": [
                    {**item, "function": {**item["function"], "arguments": unparsed[item["id"]]}}
                    if item["id"] in unparsed else item
                    for item in message["tool_calls"]
                ]}
            if (
                native or route.agent_response_codec in FUNCTION_CODECS
                or message.get("reasoning_content") is not None
            ):
                continuation = private_continuation(route, message)
        else:
            if body["stop_reason"] == "max_tokens":
                raise ProviderError("PROVIDER_OUTPUT_TRUNCATED", usage=usage)
            if body["stop_reason"] not in {"end_turn", "tool_use"}:
                raise ProviderError("PROVIDER_REFUSAL", usage=usage)
            used = [b for b in body["content"] if b["type"] == "tool_use"]
            business = sum(not (native and b["name"] in {ASK_TOOL, FINISH_TOOL}) for b in used)
            for block in body["content"]:
                if block["type"] == "text":
                    text += block["text"]
                elif block["type"] == "tool_use":
                    if native and block["name"] in {ASK_TOOL, FINISH_TOOL}:
                        if business:
                            continue  # P185: an early report, as above.
                        if len(used) != 1:
                            raise ValueError("Output function cannot mix with business calls")
                        ToolCall(id=block["id"], name=block["name"], arguments=block["input"])
                        report, native_output = block["name"], block["input"]
                        continuation = {"protocol": route.protocol, "route_digest": route.digest,
                                        "blocks": body["content"]}
                        continue
                    name = resolve_name(business_name(block["name"]), schemas)
                    calls.append(
                        ToolCall(
                            id=block["id"],
                            name=name,
                            arguments=business_arguments(
                                route, name, block["input"], schemas.get(name)),
                        )
                    )
                else:
                    raise ValueError("Unsupported model output block")
        if len({c.id for c in calls}) != len(calls):
            raise ValueError("Duplicate call ids")
        if usage.output_tokens > route.max_output_tokens:
            raise ValueError("Output over the requested limit")
        if native:
            structured = None
            if report:
                from jsonschema import Draft202012Validator

                definition = next(t for t in report_tools(output_schema) if t["name"] == report)
                native_output = _report_lists(native_output)
                validator = Draft202012Validator(definition["parameters"])
                if validator.is_valid(native_output):
                    structured = ({**native_output, "status": "needs_input",
                                   "summary": native_output.get("summary", "")}
                                  if report == ASK_TOOL else native_output)
                else:
                    # Route to bounded format repair, retaining only the P122 summary.
                    # D983: and where the report broke its schema. Without it the repair
                    # only said `status` was missing (the field this turn dropped), and
                    # the model moved `status` around until the retries ran out.
                    structured = {"summary": native_output.get("summary", ""),
                                  REPORT_ISSUES: _report_issues(validator, native_output)}
            elif not calls and text.lstrip().startswith("{"):
                # A reporting envelope written as prose is not a daily chat answer.
                misplaced = _final_object(text)
                if misplaced and {"status", "summary"} <= misplaced.keys():
                    structured = {"summary": misplaced.get("summary", "")}
            return ModelTurn(text, tuple(calls), usage, valid_request_id, structured,
                             continuation=continuation)
        # D244: by here the reply is complete and its usage known. A final object the
        # model wrote badly (re-escaped result_json, or plain text instead of JSON) is
        # still a known, billable turn. Leaving the business result out sends it to the
        # graph's bounded format repair instead of an unknown outcome and reconciliation.
        structured = native_output if native_output is not None else (
            (_final_object(text) or {}) if not calls else None
        )
        if isinstance(structured, dict) and "result_json" in structured:
            # None (not an object) fails AgentOutput, so verification asks for a repair;
            # an absent result would silently default to an empty one.
            structured["result"] = _final_object(structured.pop("result_json"))
        if isinstance(structured, dict):
            structured = _report_lists(structured)
        if not calls and not isinstance(structured, dict):
            structured = {}
        return ModelTurn(text, tuple(calls), usage, valid_request_id, structured,
                         continuation=continuation)
    except ProviderError as error:
        error.request_id = error.request_id or valid_request_id
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        # P185: once the usage has been read the reply is complete and its cost known.
        # A reply that then fails a structural check is a known failed turn; only one
        # whose usage could not be read is still an unknown outcome.
        raise ProviderError(
            "PROVIDER_INVALID_RESPONSE", unknown=usage is None, usage=usage,
            request_id=valid_request_id,
            cause=_PARSE_CAUSES.get(str(error), type(error).__name__),
        ) from None


def _broken_shape(text):
    """How a call's argument JSON broke, with no argument text (D718).

    The decoder's own label and position tell a reply cut off mid-object ("Unterminated
    string") from text written twice or resent whole ("Extra data") or a bad escape.
    """
    try:
        json.loads(text)
    except json.JSONDecodeError as error:
        shape = {"error": re.sub(r"[^A-Za-z ]+", "", error.msg).strip()[:40],
                 "at": error.pos, "length": len(text)}
        if error.msg.startswith("Extra data"):
            head = text[: min(16, error.pos)]
            shape["restarts"] = bool(head) and text[error.pos:].lstrip().startswith(head)
        return shape
    except (ValueError, RecursionError) as error:
        return {"error": type(error).__name__, "length": len(text)}
    return {"error": "rejected after decoding", "length": len(text)}


def _final_object(content):
    """The model's final JSON object, or None when it did not write one (D244)."""
    try:
        value = json_value(content) if isinstance(content, str | bytes) else None
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _report_issues(validator, report, limit=8):
    """Where a native report broke its schema: field path, rule and the names involved.

    Values the model wrote are never copied. For each failed top-level rule the most
    specific failure inside it is kept (``best_match`` descends into ``anyOf``), so an
    optional object reports the field it broke rather than "not null". Captured
    2026-12-06 (D983): table cells written as ``{"text": {"$text": ...}}`` or with the
    cell's own fields used as column keys, and a memory ``trigger`` written as an object.
    """
    from jsonschema.exceptions import best_match, relevance

    issues = []
    for error in sorted(validator.iter_errors(report), key=relevance):
        leaf = best_match([error])
        issue = {"path": ".".join(str(part) for part in leaf.absolute_path)[:200],
                 "type": leaf.validator}
        instance, rule = leaf.instance, leaf.validator_value
        if leaf.validator == "type":
            issue["expected"] = rule
        elif leaf.validator == "required" and isinstance(instance, dict):
            issue["missing"] = [name for name in rule if name not in instance][:5]
        elif leaf.validator == "additionalProperties" and isinstance(instance, dict):
            allowed = leaf.schema.get("properties", {})
            issue["unexpected"] = [str(key)[:60] for key in instance if key not in allowed][:5]
            issue["allowed"] = sorted(allowed)[:12]
        elif leaf.validator == "enum":
            issue["allowed"] = list(rule)[:12]
        elif leaf.validator in {"anyOf", "oneOf"}:
            issue["expected"] = [branch.get("type", "object") for branch in rule][:4]
        if issue in issues:
            continue  # Two required names at one level read as one issue.
        issues.append(issue)
        if len(issues) == limit:
            break
    return issues


def _report_lists(report):
    """Decode only the declared reply lists. Keep the original wire message for resume."""
    output = dict(report)
    for name in ("questions", "unfinished"):
        if name in output:
            output[name] = _listed(output[name])
    if isinstance(output.get("questions"), list):
        questions = []
        for question in output["questions"]:
            if isinstance(question, dict):
                question = question.copy()
                for name in ("options", "depends_on"):
                    if name in question:
                        question[name] = _listed(question[name])
            questions.append(question)
        output["questions"] = questions
    return output


def _listed(value):
    """A JSON array the model encoded another way, else the value unchanged (D477).

    Captured from MiniMax-M3 final calls on 2026-11-13: an empty list written as
    ``""``; a list wrapped as ``{"item": [...]}``; a list written as its own JSON text
    ``"[...]"``; and, in the rerun the same day, an empty list written as ``{}``.
    ``null`` is read as empty too. The rerun after P122 added two more (user
    2026-11-14): the wrapper nested, ``{"item": {"item": [...]}}``, and the wrapper
    around one piece of text, ``{"item": "q_scope"}``, read as a list of that one
    text. The items are not touched and nothing is guessed: a value in any other
    form, a wrapper around a single object included, is returned as it came, so the
    structure check still rejects it and the model is asked to rewrite it.
    """
    if value is None or value == "" or value == {}:
        return []
    inner, depth = value, 0
    while (isinstance(inner, dict) and len(inner) == 1 and depth < 4
           and next(iter(inner)) in {"item", "items"}):
        inner, depth = next(iter(inner.values())), depth + 1
    if depth:
        if isinstance(inner, list):
            return inner
        if isinstance(inner, str) and inner.strip():
            read = _listed(inner)
            return read if isinstance(read, list) else [inner]
        return value
    if isinstance(value, str):
        try:
            parsed = json_value(value)
        except (ValueError, RecursionError):
            return value
        if isinstance(parsed, list):
            return parsed
    return value


class StreamAccumulator:
    def __init__(self, protocol, emit, *, minimax=False):
        self.protocol, self.emit = protocol, emit
        self.minimax = minimax
        self.minimax_final = False
        self.body = (
            {
                "usage": {},
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "", "tool_calls": []},
                        "finish_reason": None,
                    }
                ],
            }
            if protocol == "openai-compatible"
            else {}
        )
        self.calls = {}
        self.stopped = False
        self.first_output_at = None  # D578: clock reading at the first model output.

    def accept(self, data):
        if self.protocol == "openai-compatible":
            if data == "[DONE]":
                self.stopped = True
                return
            chunk = json_value(data)
            if self.minimax:
                if self.minimax_final:
                    raise ValueError("Data after MiniMax terminal usage")
                prior_id = self.body.get("id")
                if prior_id and chunk.get("id", prior_id) != prior_id:
                    raise ValueError("Stream response identity changed")
                if "base_resp" in chunk:
                    if not isinstance(chunk["base_resp"], dict):
                        raise ValueError("Invalid MiniMax status")
                    status = chunk["base_resp"].get("status_code")
                    if (
                        type(status) is not int or status != 0
                        or chunk.get("choices") != []
                        or not prior_id or chunk.get("id") != prior_id
                        or not self.body["choices"][0]["finish_reason"]
                    ):
                        raise ValueError("Invalid MiniMax terminal usage")
                    _usage(chunk, self.protocol)
                    self.minimax_final = True
            if chunk.get("usage") is not None:
                self.body["usage"] = chunk["usage"]
            choices = chunk.get("choices", [])
            if not choices:
                return
            if len(choices) != 1 or choices[0].get("index", 0) != 0:
                raise ValueError("One streamed choice required")
            delta = choices[0].get("delta", {})
            message = self.body["choices"][0]["message"]
            if self.first_output_at is None and (
                delta.get("reasoning_content") or delta.get("content") or delta.get("tool_calls")
            ):
                self.first_output_at = monotonic()
            if delta.get("reasoning_content") is not None:
                if not isinstance(delta["reasoning_content"], str):
                    raise ValueError("Reasoning stream must be text")
                message["reasoning_content"] = message.get("reasoning_content", "") + delta[
                    "reasoning_content"
                ]
            if delta.get("refusal"):
                message["refusal"] = True
            if delta.get("content"):
                message["content"] += delta["content"]
                self.emit({"type": "text_delta", "text": delta["content"]})
            for value in delta.get("tool_calls") or []:
                call = self.calls.setdefault(
                    value["index"],
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                # D254: some providers resend the call's full id on every chunk. The
                # first id stands; an identical repeat is ignored, a different one is
                # a broken stream.
                if value.get("id"):
                    if not call["id"]:
                        call["id"] = value["id"]
                    elif value["id"] != call["id"]:
                        raise ValueError("Streamed tool call identity changed")
                for key in ("name", "arguments"):
                    call["function"][key] += value.get("function", {}).get(key, "")
            message["tool_calls"] = [self.calls[n] for n in sorted(self.calls)]
            if choices[0].get("finish_reason"):
                self.body["choices"][0]["finish_reason"] = choices[0]["finish_reason"]
            self.body["id"] = chunk.get("id", self.body.get("id"))
            return
        chunk = json_value(data)
        kind = chunk["type"]
        if kind == "message_start":
            self.body = chunk["message"]
            self.body["content"] = []
        elif kind == "content_block_start":
            self.calls[chunk["index"]] = chunk["content_block"]
        elif kind == "content_block_delta":
            if self.first_output_at is None:
                self.first_output_at = monotonic()
            block = self.calls[chunk["index"]]
            delta = chunk["delta"]
            if delta["type"] == "text_delta":
                block["text"] += delta["text"]
                self.emit({"type": "text_delta", "text": delta["text"]})
            elif delta["type"] == "input_json_delta":
                block["_json"] = block.get("_json", "") + delta["partial_json"]
            else:
                raise ValueError("Unsupported stream delta")
        elif kind == "content_block_stop":
            block = self.calls[chunk["index"]]
            if "_json" in block:
                block["input"] = json_value(block.pop("_json"))
        elif kind == "message_delta":
            self.body.update(chunk["delta"])
            self.body["usage"].update(chunk.get("usage", {}))
        elif kind == "message_stop":
            self.body["content"] = [self.calls[n] for n in sorted(self.calls)]
            self.stopped = True
        elif kind == "error":
            raise ProviderError("PROVIDER_SERVER_ERROR", unknown=True)
        elif kind != "ping":
            raise ValueError("Unsupported stream event")


def _proxy_transport(proxy):
    # D884: the proxy resolves; the provider host's answer is still checked.
    return PublicHTTPTransport(retries=0, proxy=proxy, pin=False)


class AgentProviderClient:
    def __init__(self, transport=None, *, egress_for=None, proxy_transport=_proxy_transport):
        self.client = httpx.Client(
            transport=transport or PublicHTTPTransport(retries=0),
            trust_env=False,
            follow_redirects=False,
        )
        # D614: a server-configured proxy per exact provider host; environment proxies
        # stay ignored. None keeps every call on the direct client.
        self.egress_for, self.proxy_transport, self._proxied = egress_for, proxy_transport, {}

    def _client_for(self, target):
        proxy = self.egress_for(target) if self.egress_for is not None else None
        if proxy is None:
            return self.client
        client = self._proxied.get(proxy)
        if client is None:
            client = httpx.Client(
                transport=self.proxy_transport(proxy), trust_env=False, follow_redirects=False,
            )
            self._proxied[proxy] = client
        return client

    def close(self):
        self.client.close()
        for client in self._proxied.values():
            client.close()
        self._proxied.clear()

    def count_tokens(self, route, *, system, messages, tools, output_schema,
                     cancelled=lambda: False):
        """Same-host preflight only; no generation, caching, retries or usage object.

        https://platform.claude.com/docs/en/build-with-claude/token-counting
        https://platform.claude.com/docs/en/api/typescript/messages/count_tokens
        """
        target = route.token_count_url
        route.assert_target_allowed(target)
        body = request_body(route, system, messages, tools, output_schema, False)
        body.pop("max_tokens")
        body.pop("stream")
        if cancelled():
            raise ProviderError("MODEL_CANCELLED")
        request_id = None
        client = self._client_for(target)
        try:
            with client.stream("POST", target, json=body, headers={
                "Accept-Encoding": "identity", "x-api-key": route.api_key.get_secret_value(),
                "anthropic-version": "2023-06-01",
            }, timeout=route.timeout_seconds) as response:
                request_id = _identifier(response.headers.get("request-id"))
                if response.status_code == 429:
                    raise ProviderError("PROVIDER_RATE_LIMITED")
                if response.is_redirect:
                    raise ProviderError("PROVIDER_REDIRECT_DENIED")
                if response.status_code != 200:
                    raise ProviderError("PROVIDER_COUNT_REJECTED")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ProviderError("PROVIDER_ENCODING_DENIED", unknown=True)
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if cancelled():
                        raise ProviderError("MODEL_CANCELLED", unknown=True)
                    raw.extend(chunk)
                    if len(raw) > min(route.response_bytes, 16384):
                        raise ProviderError("PROVIDER_RESPONSE_TOO_LARGE", unknown=True)
                return ProviderTokenCount(json_value(raw)["input_tokens"], request_id)
        except ProviderError as error:
            error.request_id = error.request_id or request_id
            raise
        except (httpx.HTTPError, ValueError, UnicodeDecodeError, KeyError, TypeError):
            raise ProviderError(
                "PROVIDER_COUNT_INVALID", unknown=True, request_id=request_id,
            ) from None

    def turn(
        self,
        route: ProviderRoute,
        *,
        system,
        messages,
        tools,
        output_schema,
        emit=None,
        cancelled=lambda: False,
    ):
        route.assert_target_allowed(route.target_url)
        streaming = emit is not None and route.streaming
        body = request_body(route, system, messages, tools, output_schema, streaming)
        headers = {"Accept-Encoding": "identity"}
        if route.protocol == "openai-compatible":
            headers["Authorization"] = f"Bearer {route.api_key.get_secret_value()}"
        else:
            headers.update(
                {"x-api-key": route.api_key.get_secret_value(), "anthropic-version": "2023-06-01"}
            )
        if cancelled():
            raise ProviderError("MODEL_CANCELLED")
        client = self._client_for(route.target_url)
        request_id = None
        started = monotonic()

        def elapsed(moment):
            return None if moment is None else round((moment - started) * 1000)

        try:
            # D718: a streamed reply can go quiet while the provider composes one long
            # function argument (a final report or a batch of extraction rows), and the
            # 30-second read limit ended those calls as unknown outcomes. Connecting and
            # sending keep the route's limit; only the wait between streamed bytes grows.
            timeout = httpx.Timeout(route.timeout_seconds, read=max(
                route.timeout_seconds, STREAM_READ_SECONDS if streaming else WHOLE_READ_SECONDS))
            with client.stream(
                "POST", route.target_url, json=body, headers=headers, timeout=timeout
            ) as response:
                headers_at = monotonic()
                request_id = _identifier(
                    response.headers.get("request-id") or response.headers.get("x-request-id")
                )
                if response.status_code == 429:
                    raise ProviderError("PROVIDER_RATE_LIMITED")
                if response.is_redirect:
                    raise ProviderError("PROVIDER_REDIRECT_DENIED")
                if response.status_code >= 500:
                    raise ProviderError("PROVIDER_SERVER_ERROR", unknown=True)
                if response.status_code != 200:
                    raise ProviderError("PROVIDER_REQUEST_REJECTED")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ProviderError("PROVIDER_ENCODING_DENIED", unknown=True)
                raw, size = bytearray(), 0
                minimax = route.agent_response_codec == MINIMAX_CODEC
                # P203: native-channel business replies stream filtered public prose as
                # answer_text_delta (thinking stripped, raw JSON suppressed); the gateway
                # restricts persistence to scope.isolation == "main".
                verified_reply = native_channels(output_schema)
                daily = output_schema == DAILY_TEXT
                public = PublicTextStream(emit) if streaming and daily else None
                answer = (
                    AnswerTextStream(emit) if streaming and not daily and verified_reply else None
                )
                listener = (lambda _: None) if minimax else emit
                if public:
                    on_event = public.feed
                elif answer:
                    def on_event(event):
                        if event.get("type") == "text_delta":
                            answer.feed(event)
                        else:
                            emit(event)
                else:
                    on_event = listener
                accumulator = StreamAccumulator(
                    route.protocol, on_event,
                    minimax=minimax,
                )
                # D718: response_bytes bounds the response itself. A streamed reply also
                # carries per-packet SSE framing (ids, roles, indices) around every few
                # tokens, so its raw bytes run several times the assembled body; counting
                # them against the same limit cut off the longest structured outputs.
                limit = route.response_bytes * (STREAM_FRAMING_ALLOWANCE if streaming else 1)
                for chunk in response.iter_bytes():
                    if cancelled():
                        raise ProviderError("MODEL_CANCELLED", unknown=True)
                    size += len(chunk)
                    if size > limit:
                        raise ProviderError("PROVIDER_RESPONSE_TOO_LARGE", unknown=True,
                                            cause="raw_stream" if streaming else "raw_body")
                    raw.extend(chunk)
                    if streaming:
                        # Native SSE may use LF or CRLF. Normalize only complete CRLFs,
                        # preserving a trailing CR until the following chunk arrives.
                        raw = bytearray(raw.replace(b"\r\n", b"\n"))
                        while b"\n\n" in raw:
                            packet, _, tail = raw.partition(b"\n\n")
                            raw = bytearray(tail)
                            values = [
                                line[5:].strip()
                                for line in packet.splitlines()
                                if line.startswith(b"data:")
                            ]
                            if values:
                                accumulator.accept(b"\n".join(values).decode())
                if streaming:
                    # MiniMax can close normally after its identified success/usage
                    # summary without [DONE]. Never accept a partial SSE packet.
                    if raw.strip() or not (accumulator.stopped or accumulator.minimax_final):
                        # D718: name what had arrived when the stream ended, so a stream
                        # cut before its usage can be told from one that only lacked a
                        # terminal marker. Neither is accepted as complete.
                        choices = accumulator.body.get("choices") or [{}]
                        usage = accumulator.body.get("usage") or {}
                        cause = "stream_partial" if raw.strip() else "stream_incomplete"
                        cause += "_finish" if choices[0].get("finish_reason") else "_nofinish"
                        cause += "_usage" if "completion_tokens" in usage else "_nousage"
                        raise ProviderError(
                            "PROVIDER_RESULT_UNKNOWN", unknown=True,
                            request_id=_identifier(accumulator.body.get("id")), cause=cause,
                        )
                    payload = accumulator.body
                    assembled = len(json.dumps(payload, ensure_ascii=False).encode())
                    if assembled > route.response_bytes:
                        raise ProviderError(
                            "PROVIDER_RESPONSE_TOO_LARGE", unknown=True,
                            request_id=_identifier(payload.get("id")), cause="assembled_body",
                        )
                else:
                    payload = json_value(raw)
                result = parse_turn(
                    payload,
                    route,
                    request_id,
                    output_schema=output_schema,
                    tools=tools,
                )
                if public:
                    public.finish()
                if answer:
                    answer.finish()
                if minimax and not daily and not verified_reply and emit and result.text:
                    # MiniMax can inline thinking tags even on a split request. Only
                    # publish text after the complete native response is parsed.
                    emit({"type": "text_delta", "text": result.text})
                # D578: time to the first output is only known for a streamed call.
                return replace(result, timing={
                    "streamed": streaming, "headers_ms": elapsed(headers_at),
                    "first_output_ms": elapsed(accumulator.first_output_at) if streaming else None,
                    "total_ms": elapsed(monotonic()),
                })
        except ProviderError as error:
            error.request_id = error.request_id or request_id
            raise
        except DomainError as error:
            if request_id:
                error.detail = {**error.detail, "provider_request_id": request_id}
            raise
        except (httpx.HTTPError, ValueError, UnicodeDecodeError, KeyError) as error:
            # The class name tells a read timeout from a dropped connection or a reply
            # that did not parse; its message can carry response text, so it is left out.
            raise ProviderError(
                "PROVIDER_RESULT_UNKNOWN", unknown=True, request_id=request_id,
                cause=type(error).__name__,
            ) from None
