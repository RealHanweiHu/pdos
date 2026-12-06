"""Current DPA and durable budget before every registered-graph provider attempt."""

import logging
import traceback
from dataclasses import asdict, dataclass, replace
from time import monotonic, sleep

from pdos_agent_runtime.graph import in_registered_agent_graph

from pdos_next.agent.domain_bindings.execution import validate_skill_load
from pdos_next.agent.kernel.disclosure import CHAIN_KEY, record_disclosure
from pdos_next.agent.kernel.run_lease import check_attempt
from pdos_next.agent.session.model_binding import (
    CapabilityTier,
    ModelBinding,
    capability_tier,
    model_facts,
    separate_model,
)
from pdos_next.errors import DomainError
from pdos_next.ops.tracing import (
    span as trace_span_scope,
)
from pdos_next.ops.tracing import (
    timing_attributes,
    token_breakdown_attributes,
)
from pdos_next.providers.agent_client import AgentProviderClient, prompt_cache_policy, request_body
from pdos_next.providers.types import ProviderError, ProviderTokenCount, ProviderUsage

from .policy import egress
from .pricing import CostUsage

_DAILY_FLUSH_MARKERS = ("\n", "。", "！", "？", ". ", "! ", "? ")
_CANCEL_CHECK_INTERVAL_SECONDS = 1.0


class _TextDeltaCoalescer:
    """Batch rapid streaming text deltas to avoid a DB transaction per token."""

    def __init__(self, emit, *, event_type="daily_text_delta", min_chars=24, interval_seconds=0.08):
        self._emit = emit
        self._event_type = event_type
        self._min_chars = min_chars
        self._interval_seconds = interval_seconds
        self._buf: list[str] = []
        self._length = 0
        self._last_flush = monotonic()

    def flush(self):
        if self._buf and self._emit:
            text = "".join(self._buf)
            self._buf.clear()
            self._length = 0
            self._last_flush = monotonic()
            self._emit({"type": self._event_type, "text": text})

    def __call__(self, event):
        if event.get("type") != self._event_type:
            self.flush()
            return self._emit(event)
        chunk = event.get("text")
        if not chunk:
            return None
        self._buf.append(chunk)
        self._length += len(chunk)
        now = monotonic()
        if (
            self._length >= self._min_chars
            or now - self._last_flush >= self._interval_seconds
            or any(marker in chunk for marker in _DAILY_FLUSH_MARKERS)
        ):
            self.flush()
        return None


_DailyDeltaCoalescer = _TextDeltaCoalescer


class _ThrottledCancel:
    """Check persisted cancellation immediately on first chunk, then at most once per interval."""

    def __init__(self, check):
        self._check = check
        self._last: float | None = None

    def __call__(self) -> bool:
        now = monotonic()
        if self._last is not None and now - self._last < _CANCEL_CHECK_INTERVAL_SECONDS:
            return False
        self._last = now
        return bool(self._check())


# P185: how often one model request is asked again after it was cut off or came back
# unusable, the provider outcomes that qualify, and the pause before each resend.
MODEL_RESENDS = 2
RESENT_AFTER = frozenset({
    "PROVIDER_RESULT_UNKNOWN",  # the stream ended early, a read timed out, the link dropped
    "PROVIDER_SERVER_ERROR",
    "PROVIDER_INVALID_RESPONSE",  # complete, but failed a structural check
})
RESEND_PAUSE_SECONDS = 2


@dataclass(frozen=True)
class FailoverCandidate:
    """D784 (P219): Candidate for same-tier, same-whitelist, same-policy model failover."""

    route: object
    provider_key: str
    tier: CapabilityTier
    whitelisted: bool = True
    allowed_data_categories: tuple[str, ...] | None = None


class AgentGateway:
    def __init__(
        self,
        store,
        *,
        route_for,
        provider_for=None,
        rate_card_for=None,
        cost_required=True,
        client=None,
        context_guard=None,
        data_categories_for=None,
        context_admitter=None,
        egress_for=None,
        failover_for=None,
    ):
        # route_for captures tenant configuration/secrets/capability qualification at the host.
        self.store, self.route_for = store, route_for
        self.provider_for = provider_for or (lambda scope, route: route.version)
        self.rate_card_for, self.cost_required = rate_card_for, cost_required
        self.egress_for = egress_for
        self.failover_for = failover_for
        self._owns_client = client is None
        self.client = client or AgentProviderClient(egress_for=egress_for)
        self.context_guard = context_guard
        self.data_categories_for = data_categories_for
        self.context_admitter = context_admitter

    def close(self):
        if self._owns_client:
            self.client.close()

    def _egress_via(self, target):
        """D614: name the proxy host a call leaves through; no field on a direct call."""
        if self.egress_for is None:
            return {}
        from urllib.parse import urlsplit

        proxy = self.egress_for(target)
        if proxy is None:
            return {}
        parsed = urlsplit(proxy)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return {"egress_via": f"{parsed.hostname}:{port}"}

    def context_baseline(self, scope, route, request_key):
        return self.context_admission(scope, route, request_key)[0]

    def context_admission(self, scope, route, request_key):
        return self._admission(scope, route, request_key)[:2]

    def _admission(self, scope, route, request_key):
        """Freeze the estimator input, the floors and the estimator before admission,
        also on replay.

        Returns (calibration, floor, meter); meter holds the estimator version and the
        increment floor (D660). Only digests/numbers persist here. A later provider
        observation, a changed calibration file or a newer estimator cannot change an
        already admitted request's reductions or durable call key. Requests admitted
        before the floor or the estimator was recorded replay with what was then in
        force.
        """
        from pdos_next.agent.kernel.context_budget import ESTIMATOR, LEGACY_ESTIMATOR
        from pdos_next.agent.kernel.context_calibration import (
            LEGACY_FLOOR,
            floor_for,
            increment_floor_for,
        )

        with self.store.transaction(scope, lock=True) as (_, run):
            admissions = run.versions.get("context_admissions", {})
            if request_key in admissions:
                entry = admissions[request_key]
                return (entry["calibration"], entry.get("floor", LEGACY_FLOOR), {
                    "estimator": entry.get("estimator", LEGACY_ESTIMATOR),
                    "increment_floor": entry.get("increment_floor"),
                })
            previous = run.versions.get("context_observations", {}).get(scope.isolation)
            if previous and previous.get("route_digest") != route.digest:
                previous = None
            floor = floor_for(route, scope.isolation)
            meter = {"estimator": ESTIMATOR,
                     "increment_floor": increment_floor_for(route, scope.isolation)}
            run.versions = {**run.versions, "context_admissions": {
                **admissions, request_key: {"calibration": previous, "floor": floor, **meter},
            }}
            return previous, floor, meter

    def observe_context(self, scope, route, budget, usage, *, only_if_missing=False):
        if usage.input_tokens <= 0:
            return
        with self.store.transaction(scope, lock=True) as (_, run):
            observations = run.versions.get("context_observations", {})
            if only_if_missing and scope.isolation in observations:
                return
            observation = {
                "route_digest": route.digest,
                "estimated_total": budget["estimated_total"],
                "actual_input_tokens": usage.input_tokens,
            }
            # D660: digests of what this request sent, so the next one can tell whether
            # it only appends to it and take this actual input as its baseline.
            if budget.get("request_prefix"):
                observation["prefix"] = budget["request_prefix"]
            run.versions = {**run.versions, "context_observations": {
                **observations, scope.isolation: observation,
            }}

    def turn(
        self, scope, *, system, messages, tools, output_schema, emit=None, loaded_skills=(),
        prompt_identity=None,
    ):
        with trace_span_scope("pdos.gateway.turn", {
            "pdos.span.kind": "gateway_turn",
            "pdos.run_id": str(scope.run_id),
            "pdos.isolation": scope.isolation,
            "pdos.prompt_version": (prompt_identity or {}).get("version"),
            "pdos.skills.count": len(loaded_skills),
            "pdos.tools.disclosed_count": len(tools),
        }) as active_span:
            try:
                return self._turn(
                    scope,
                    system=system,
                    messages=messages,
                    tools=tools,
                    output_schema=output_schema,
                    emit=emit,
                    loaded_skills=loaded_skills,
                    prompt_identity=prompt_identity,
                    active_span=active_span,
                )
            except DomainError as error:
                detail = error.detail if isinstance(error.detail, dict) else {}
                active_span.set_error(
                    error.code,
                    error_type=type(error).__name__,
                    provider_reason=(
                        detail.get("provider_reason")
                        or (error.reason if error.reason != error.code else None)
                    ),
                    provider_cause=detail.get("provider_cause"),
                    unknown_outcome=(error.code == "EXTERNAL_OUTCOME_UNKNOWN"),
                )
                raise

    def _turn(
        self, scope, *, system, messages, tools, output_schema, emit=None, loaded_skills=(),
        prompt_identity=None, active_span=None,
    ):
        if not in_registered_agent_graph():
            raise DomainError("FORBIDDEN_SCOPE", "模型只能由登记的小Pai执行图调用。")
        from pdos_next.agent.kernel import daily_reply
        from pdos_next.domain.automations.runtime import guard_tool

        if output_schema == daily_reply.SCHEMA or scope.daily_reply:
            with self.store.transaction(scope) as (_, bound):
                if (not scope.daily_reply or scope.isolation != "main"
                        or bound.versions.get("reply_profile") != daily_reply.PROFILE
                        or system != daily_reply.SYSTEM or prompt_identity != daily_reply.IDENTITY
                        or output_schema != daily_reply.SCHEMA or tools or loaded_skills
                        or messages != [{"role": "user", "content": bound.goal}]):
                    raise DomainError("FORBIDDEN_SCOPE", "日常正文只能读取本轮独立问题。")
        guard_tool(self.store, scope, "model")
        self.store.current(scope)
        from pdos_next.agent.domain_bindings.proposal_context import check

        check(self.store, scope)
        if self.context_guard is not None:
            self.context_guard(scope)
        source_categories = self.data_categories_for(scope) if self.data_categories_for else None
        route = self.route_for(scope)
        if route is None:
            raise DomainError("SOURCE_UNAVAILABLE", "当前模型未配置，AI 暂不可用。")
        if active_span is not None:
            active_span.set_attributes({
                "pdos.model": route.model,
                "pdos.model_version": route.version,
                "pdos.protocol": route.protocol,
            })
        provider_key = self.provider_for(scope, route)
        if not isinstance(provider_key, str) or not provider_key:
            raise DomainError("SOURCE_UNAVAILABLE", "当前服务商身份未登记。")
        if not isinstance(system, str) or any(
            not isinstance(message, dict) or not isinstance(message.get("content", ""), str)
            for message in messages
        ):
            raise DomainError("VALIDATION_FAILED", "当前费用资格只覆盖纯文本模型请求。")
        from pdos_next.core.service import digest

        if route.evaluated_contract is not None and route.evaluated_contract != (
            digest(system), digest(tools), digest(output_schema)
        ):
            raise DomainError("VERSION_CONFLICT", "实际子任务提示、工具或结构与同题评测不一致。")
        if prompt_identity is not None and (
            not isinstance(prompt_identity, dict)
            or set(prompt_identity) != {"key", "version", "content_digest", "system_digest"}
            or any(not isinstance(prompt_identity.get(key), str) or not prompt_identity[key]
                   for key in ("key", "version", "content_digest", "system_digest"))
            or prompt_identity["system_digest"] != digest(system)
        ):
            raise DomainError("VERSION_CONFLICT", "提示词版本身份与实际前缀不一致。")

        from pdos_next.agent.kernel.context_budget import resolve
        from pdos_next.agent.session.context_admission import fit_messages

        calibration, floor, meter = self._admission(
            scope, route, digest([
                system, messages, tools, output_schema, route.digest, scope.isolation,
            ]),
        )
        # D660: fixed once from the arriving messages; every measure below shares it.
        calibration = resolve(route, system, tools, messages, output_schema,
                              calibration=calibration, floor=floor,
                              loaded_skills=loaded_skills, **meter)

        try:
            if self.context_admitter is not None:
                messages, context_budget = self.context_admitter(
                    scope, route=route, system=system, tools=tools, messages=messages,
                    output_schema=output_schema, loaded_skills=loaded_skills,
                    calibration=calibration, floor=floor,
                )
            else:
                messages, context_budget = fit_messages(
                    route, system, tools, messages, output_schema,
                    calibration=calibration, floor=floor, loaded_skills=loaded_skills,
                )
        except DomainError as error:
            if error.reason == "CONTEXT_INCOMPLETE":
                self.store.emit(scope, {"type": "context_incomplete", **error.detail})
            raise
        # Message layout 2 changes only what is sent; graph state, admission and the
        # snapshots keep the admitted messages (see .wire_layout).
        from pdos_next.agent.kernel.wire_layout import arrange

        wire_messages = arrange(
            messages, version=(prompt_identity or {}).get("version"),
            isolation=scope.isolation, skills=loaded_skills,
        )
        request = {
            "system": system,
            "messages": wire_messages,
            "tools": tools,
            "output_schema": output_schema,
            "route": route.digest,
            "provider_key": provider_key,
        }
        replay_only = False
        with self.store.transaction(scope, lock=True) as (session, run):
            for binding in loaded_skills:
                validate_skill_load(session, scope, binding)
            prior = model_facts(run.versions, scope.isolation)
            prior_model = prior.get("model_version")
            prior_route = prior.get("model_route_digest")
            prior_provider = prior.get("provider_key")
            if (
                prior_model is not None
                and prior_model != route.version
                or prior_route is not None
                and prior_route != route.digest
                or prior_provider is not None
                and prior_provider != provider_key
            ):
                raise DomainError("VERSION_CONFLICT", "原运行的模型版本不能静默替换。")
            from pdos_next.core.service import digest

            tool_digests = run.versions.get("tool_definitions", {})
            prompt_digests = run.versions.get("prompt_prefixes", {})
            prompt_identities = run.versions.get("prompt_identities", {})
            record_prompt_identity = prompt_identity is not None and (
                scope.isolation in prompt_identities or scope.isolation not in prompt_digests
            )
            if (
                prompt_identity is not None
                and prompt_identities.get(scope.isolation, prompt_identity) != prompt_identity
            ):
                raise DomainError("VERSION_CONFLICT", "原运行的提示词版本不能静默替换。")
            if prompt_digests.get(scope.isolation, digest(system)) != digest(system):
                raise DomainError("VERSION_CONFLICT", "原运行的提示前缀不能静默替换。")
            # The disclosure may grow when a skill loads, and only that way: the
            # chain keeps every earlier, narrower list verifiable (see .disclosure).
            chain = record_disclosure(
                run.versions,
                scope.isolation,
                [item["name"] for item in tools],
                digest(tools),
            )
            facts = {"model_version": route.version, "model_route_digest": route.digest,
                     "provider_key": provider_key}
            if (scope.isolation == "main" and run.versions.get("subtask_routing") == 1
                    and route.configuration_digest):
                facts["main_configuration_digest"] = route.configuration_digest
            if separate_model(run.versions, scope.isolation):
                facts = {"subtask_models": {**run.versions.get("subtask_models", {}),
                                            scope.isolation: facts}}
            run.versions = {
                **run.versions, **facts,
                "tool_definitions": {**tool_digests, scope.isolation: digest(tools)},
                "prompt_prefixes": {**prompt_digests, scope.isolation: digest(system)},
                **({"prompt_identities": {
                    **prompt_identities, scope.isolation: prompt_identity,
                }} if record_prompt_identity else {}),
                CHAIN_KEY: chain,
                **({"budget_policy": route.budget_policy}
                   if route.budget_policy != "enforced" else {}),
            }
            binding = ModelBinding(
                model_version=route.version, model_route_digest=route.digest,
                tool_definitions_digest=digest(tools), prompt_digest=digest(system),
                isolation=scope.isolation, cancel_epoch=scope.cancel_epoch,
                loaded_skills=tuple(loaded_skills),
            ).model_dump(mode="json")
            request["execution_binding"] = binding
            decision = egress(session, scope, provider_key, data_categories=source_categories)
            cache_allowed = getattr(decision, "prompt_cache_allowed", False) is True
            active_tier = capability_tier(run.versions, scope.isolation)
            active_categories = tuple(
                sorted(source_categories if source_categories is not None else run.data_categories)
            )
            from pdos_next.providers.agent_wire import cache_example

            cache_sensitive = (route.protocol == "anthropic-native"
                               or bool(cache_example(route, output_schema)))
            if cache_sensitive:
                # True is the historical wire default, preserving existing keys.
                if not cache_allowed:
                    request["prompt_cache_allowed"] = False
                if prior_model is not None:
                    from sqlalchemy import case, select

                    from pdos_next.agent.session.models import AgentToolCall

                    alternate = dict(request)
                    if cache_allowed:
                        alternate["prompt_cache_allowed"] = False
                    else:
                        alternate.pop("prompt_cache_allowed")
                    current_key, alternate_key = ("model:" + digest(value)
                                                  for value in (request, alternate))
                    existing_key = session.scalar(select(AgentToolCall.call_key).where(
                        AgentToolCall.run_id == scope.run_id, AgentToolCall.tool == "model",
                        AgentToolCall.call_key.in_([current_key, alternate_key]),
                    ).order_by(case((AgentToolCall.call_key == current_key, 0), else_=1))
                        .limit(1).with_for_update())
                    if existing_key == alternate_key:
                        # Only the original claim may restore a completed result or
                        # reject an unknown/started one; no new outbound dispatch.
                        request, replay_only = alternate, True
        import json

        from pdos_next.core.service import digest

        # P185: a model request that was cut off or came back unusable is closed in the
        # ledger and asked again as a new request, at most MODEL_RESENDS times.
        # D784: same-tier, same-whitelist, same-policy failover runs only at model-call boundaries.
        original, resend = request, 0
        tried_routes = {(route.digest, provider_key)}
        active_failover = None
        while True:
            request = original if not resend else {**original, "resend": resend}
            call_key = "model:" + digest(request)

            wire = request_body(route, system, wire_messages, tools, output_schema, bool(emit),
                                prompt_cache_allowed=cache_allowed)
            wire_bytes = len(json.dumps(wire, ensure_ascii=False).encode())
            # Explicitly unmetered synthetic transport fixtures only.
            input_upper = wire_bytes + 4096
            pricing = self.rate_card_for(scope, route) if self.rate_card_for else None
            if self.cost_required and pricing is None:
                raise DomainError("SOURCE_UNAVAILABLE", "模型费用尚无当前价格卡与验证预算。")
            cost_lease = None
            if pricing:
                pricing.validate(provider_key, route)
                input_upper = pricing.input_upper_bound(wire_bytes)
                cost_lease = (
                    pricing.reserve(input_upper, route.max_output_tokens),
                    input_upper,
                    route.max_output_tokens,
                    pricing.snapshot(),
                )
            reserve = input_upper + route.max_output_tokens
            # The last safe point of a given-up attempt (D243, D269). Once claimed, the call
            # is sent and settled as usual, so the next attempt replays it instead of meeting
            # a started call it would have to reconcile; children on startup hosts see the
            # attempt's signal through its scope.
            check_attempt()
            try:
                call_id, saved = self.store.claim(
                    scope, call_key, "model", request, reservation=reserve,
                    cost_lease=cost_lease, execution_binding=binding,
                    **({"budget_policy": route.budget_policy}
                       if route.budget_policy != "enforced" else {}),
                )
            except DomainError as error:
                if error.code != "EXTERNAL_OUTCOME_UNKNOWN" or not error.detail.get("call_id"):
                    raise
                # This request already has a row without a result. If an earlier attempt
                # of this node closed it under P185, follow the resends to the row that
                # holds the outcome; a row left open by a lost worker is not followed.
                closed, followed = self._resend_state(
                    scope, call_key, "model:" + digest({**original, "resend": resend + 1}),
                    failed_call_id=error.detail["call_id"], next_attempt=resend + 2,
                )
                if closed and followed and resend < MODEL_RESENDS:
                    resend += 1
                    continue
                if closed and resend == MODEL_RESENDS:
                    # That attempt used every resend. Nothing is sent again.
                    raise DomainError(
                        "MODEL_REPLY_UNAVAILABLE", "模型服务连续多次没有给出可用回复。",
                        detail={"attempts": resend + 1},
                    ) from None
                raise
            if saved is not None:
                from pdos_next.agent.kernel.types import ModelTurn, ToolCall

                saved_usage = ProviderUsage(**saved["usage"])
                if saved.get("context_budget"):
                    self.observe_context(
                        scope, route, saved["context_budget"], saved_usage,
                        only_if_missing=True,
                    )
                if active_span is not None:
                    active_span.set_attributes({
                        "pdos.replayed": True,
                        "pdos.call_id": str(call_id),
                        "pdos.outcome": "completed",
                        **token_breakdown_attributes(saved.get("context_budget"), saved_usage),
                        **timing_attributes(saved.get("timing")),
                    })
                return ModelTurn(
                    saved["text"],
                    tuple(ToolCall.model_validate(c) for c in saved["calls"]),
                    usage=saved_usage,
                    request_id=saved["request_id"],
                    structured=saved["structured"],
                    ledger_call_id=call_id,
                    continuation=saved.get("continuation"),
                )
            if replay_only:
                self.store.release_call(scope, call_id, error="VERSION_CONFLICT", usage=0)
                raise DomainError("VERSION_CONFLICT", "原模型调用已变化，不能重新发送。")
            dispatch_started = False
            try:
                self.store.emit(
                    scope,
                    {
                        "type": "egress_checked",
                        **{
                            k: v.isoformat() if hasattr(v, "isoformat") else v
                            for k, v in asdict(decision).items()
                        },
                        **self._egress_via(route.target_url),
                    },
                )
                self._recheck_dispatch(
                    scope, route, provider_key, decision, pricing,
                    cache_sensitive=cache_sensitive,
                    failover_active=active_failover is not None,
                )
                if (route.protocol == "anthropic-native"
                        and context_budget["admission_tokens"] * 10 >= context_budget["focus"] * 9):
                    count, count_call_id = self._count_context(
                        scope, route, request, binding, decision, pricing,
                    )
                    context_budget = {
                        **context_budget, "provider_counted_input_tokens": count.input_tokens,
                        "provider_count_call_id": str(count_call_id),
                    }
                    # Count is preflight metadata, never a generation usage/calibration.
                    if count.input_tokens > context_budget["focus"]:
                        from pdos_next.agent.kernel.context_budget import required_items

                        detail = {"reason_key": "provider_count_exceeds_focus",
                                  "context_budget": context_budget,
                                  "missing": required_items(system, tools, messages, output_schema)}
                        self.store.emit(scope, {"type": "context_incomplete", **detail})
                        raise DomainError(
                            "CONTEXT_INCOMPLETE", "服务商预先计量超过当前上下文预算，请缩小范围。",
                            detail=detail, recovery={"action": "reduce_required_context"},
                        )
                    self._recheck_dispatch(scope, route, provider_key, decision, pricing,
                                           cache_sensitive=cache_sensitive)
                dispatch_started = True
                delta_coalescer = None
                if emit and scope.daily_reply:
                    delta_coalescer = _TextDeltaCoalescer(
                        emit, event_type="daily_text_delta", min_chars=24, interval_seconds=0.08
                    )
                elif emit and scope.isolation == "main":
                    delta_coalescer = _TextDeltaCoalescer(
                        emit, event_type="answer_text_delta", min_chars=48, interval_seconds=0.1
                    )

                def forward_event(event, *, _coalescer=delta_coalescer):
                    kind = event.get("type")
                    if kind == "text_delta":
                        return None
                    if kind == "answer_text_delta" and scope.isolation != "main":
                        return None
                    if _coalescer is not None:
                        return _coalescer(event)
                    return emit(event)

                effective_emit = forward_event if emit else None
                cancelled_probe = _ThrottledCancel(lambda: self._cancelled(scope))

                with prompt_cache_policy(cache_allowed):
                    try:
                        result = self.client.turn(
                            route,
                            system=system,
                            messages=wire_messages,
                            tools=tools,
                            output_schema=output_schema,
                            emit=effective_emit,
                            cancelled=cancelled_probe,
                        )
                    finally:
                        if delta_coalescer is not None:
                            delta_coalescer.flush()
            except ProviderError as error:
                usage = error.usage
                unknown = error.unknown or bool(
                    usage
                    and (
                        usage.input_tokens > input_upper
                        or usage.output_tokens > route.max_output_tokens
                    )
                )
                charged = usage.input_tokens + usage.output_tokens if usage else 0
                cancellation_code = None
                if error.code == "MODEL_CANCELLED":
                    # The native transport also closes on revoked ACL/budget. Only the
                    # actual persisted cancel epoch/state can call this a cancelled Run.
                    try:
                        self.store.current(scope)
                    except DomainError as current_error:
                        cancellation_code = current_error.code
                    else:
                        cancellation_code = (
                            "EXTERNAL_OUTCOME_UNKNOWN" if unknown else "SOURCE_UNAVAILABLE"
                        )
                code = (
                    cancellation_code
                    if error.code == "MODEL_CANCELLED"
                    else (
                        "EXTERNAL_OUTCOME_UNKNOWN"
                        if unknown
                        else "RATE_LIMITED"
                        if error.code == "PROVIDER_RATE_LIMITED"
                        else "SOURCE_UNAVAILABLE"
                    )
                )
                self.store.release_call(
                    scope,
                    call_id,
                    usage=0 if unknown else charged,
                    unknown=unknown,
                    error=code,
                    request_id=error.request_id,
                    cost_usage=CostUsage(
                        usage.input_tokens, usage.output_tokens, pricing.actual(usage)
                    )
                    if pricing and usage and not unknown
                    else CostUsage(0, 0, pricing.actual(ProviderUsage(0, 0)))
                    if pricing and not unknown
                    else None,
                )
                if error.code in RESENT_AFTER and code != "RATE_LIMITED" and not (
                    usage and unknown
                ):
                    # P185. ``usage and unknown`` is usage beyond the reservation, which
                    # stays an unknown outcome for reconciliation.
                    resend = self._resend(
                        scope, call_id, resend, unknown=unknown,
                        reason=error.code, cause=error.cause,
                    )
                    continue
                if (
                    code == "RATE_LIMITED"
                    and not unknown
                    and self.failover_for is not None
                ):
                    switched = self._failover_at_boundary(
                        scope,
                        route=route,
                        provider_key=provider_key,
                        active_tier=active_tier,
                        active_categories=active_categories,
                        source_categories=source_categories,
                        tried_routes=tried_routes,
                        reason=error.code,
                        failed_call_id=call_id,
                        tools=tools,
                        system=system,
                        loaded_skills=loaded_skills,
                    )
                    if switched is not None:
                        route, provider_key, decision, binding, active_failover = switched
                        cache_allowed = getattr(decision, "prompt_cache_allowed", False) is True
                        tried_routes.add((route.digest, provider_key))
                        original = {
                            **original,
                            "route": route.digest,
                            "provider_key": provider_key,
                            "execution_binding": binding,
                            "failover_from": str(call_id),
                        }
                        resend = 0
                        continue
                raise DomainError(
                    "MODEL_PROVIDER_RATE_LIMITED" if code == "RATE_LIMITED" else code,
                    "模型服务暂时限流。" if code == "RATE_LIMITED"
                    else "模型调用未形成可用结果，请查看原调用回执。",
                    detail={"provider_reason": error.code, "call_id": str(call_id),
                            **({"provider_cause": error.cause} if error.cause else {})},
                ) from None
            except DomainError as error:
                self.store.release_call(
                    scope,
                    call_id,
                    usage=0,
                    unknown=dispatch_started,
                    error=error.code,
                    request_id=error.detail.get("provider_request_id"),
                )
                raise
            except Exception as error:
                code = "EXTERNAL_OUTCOME_UNKNOWN" if dispatch_started else "SOURCE_UNAVAILABLE"
                self.store.release_call(scope, call_id, unknown=dispatch_started, error=code)
                # The class name only: a message can carry request or response text.
                cause = type(error).__name__
                if dispatch_started:
                    # Where it failed, as code locations without the message or values.
                    logging.getLogger(__name__).error(
                        "Model call failed locally after dispatch (%s):\n%s",
                        cause, "".join(traceback.format_tb(error.__traceback__)),
                    )
                if dispatch_started:
                    resend = self._resend(
                        scope, call_id, resend, unknown=True,
                        reason="LOCAL_FAILURE_AFTER_DISPATCH", cause=cause,
                    )
                    continue
                raise DomainError(
                    code, "模型调用未形成可用结果。",
                    detail={"call_id": str(call_id), "provider_cause": cause},
                ) from None
            context_budget = {
                **context_budget, "actual_input_tokens": result.usage.input_tokens,
                "input_estimate_error_ratio": abs(
                    context_budget["estimated_total"] - result.usage.input_tokens
                ) / result.usage.input_tokens if result.usage.input_tokens else None,
            }
            saved = {
                "context_budget": context_budget,
                "text": result.text,
                "calls": [c.model_dump(mode="json") for c in result.calls],
                "structured": result.structured,
                "usage": asdict(result.usage),
                "request_id": result.request_id,
            }
            if result.continuation is not None:
                saved["continuation"] = result.continuation
            if result.timing is not None:
                saved["timing"] = result.timing  # D578: read back only by the observation.
            if active_failover is not None:
                saved["failover"] = active_failover
            usage = result.usage.input_tokens + result.usage.output_tokens
            cost_usage = None
            if pricing:
                if (
                    result.usage.input_tokens > input_upper
                    or result.usage.output_tokens > route.max_output_tokens
                ):
                    self.store.release_call(
                        scope, call_id, unknown=True, error="EXTERNAL_OUTCOME_UNKNOWN"
                    )
                    raise DomainError(
                        "EXTERNAL_OUTCOME_UNKNOWN", "服务商用量超出预约口径，需对账。"
                    )
                cost_usage = CostUsage(
                    result.usage.input_tokens, result.usage.output_tokens,
                    pricing.actual(result.usage),
                )
            try:
                check(self.store, scope)
                self.store.settle(
                    scope,
                    call_id,
                    result=saved,
                    usage=usage,
                    request_id=result.request_id,
                    cost_usage=cost_usage,
                )
            except DomainError as error:
                self.store.release_call(scope, call_id, usage=usage, unknown=True, error=error.code)
                raise
            self.store.current(scope)
            self.observe_context(scope, route, context_budget, result.usage)
            if active_span is not None:
                active_span.set_attributes({
                    "pdos.replayed": False,
                    "pdos.call_id": str(call_id),
                    "pdos.resend_attempt": resend,
                    "pdos.outcome": "completed",
                    **token_breakdown_attributes(context_budget, result.usage),
                    **timing_attributes(result.timing),
                })
            return replace(result, ledger_call_id=call_id)

    def _resend_state(self, scope, call_key, next_key, *, failed_call_id, next_attempt):
        """Recover a closed attempt's successor, including an authorized but unclaimed one."""
        from sqlalchemy import select

        from pdos_next.agent.session.models import AgentEvent, AgentToolCall

        with self.store.transaction(scope) as (session, _):
            states = dict(session.execute(
                select(AgentToolCall.call_key, AgentToolCall.state).where(
                    AgentToolCall.run_id == scope.run_id, AgentToolCall.tool == "model",
                    AgentToolCall.call_key.in_([call_key, next_key]),
                )
            ).all())
            closed = states.get(call_key) == "failed"
            if not closed or next_key in states or next_attempt > MODEL_RESENDS + 1:
                return closed, next_key in states
            # A worker can exit during the backoff, after the decision was committed.
            # A failed ledger row alone is insufficient (e.g. provider refusal).
            decided = session.scalar(select(AgentEvent.id).where(
                AgentEvent.run_id == scope.run_id,
                AgentEvent.body.contains({"type": "model_resent", "call_id": failed_call_id,
                                          "attempt": next_attempt}),
            ).limit(1))
            return closed, decided is not None

    def _resend(self, scope, call_id, resend, *, unknown, reason, cause):
        """Close a model call that gave no usable reply; return the next resend number.

        A model request runs no business action, so what is unknown about a cut-off one
        is its cost, and that was charged at the reserved ceiling when it was released.
        The row is closed as failed with that estimate kept, never as free. When the
        resends are used up the graph is told so and ends the run with what it has.
        """
        if unknown:
            self.store.reconcile(scope, call_id, receipt_lookup=lambda *_: None, final=True)
        detail = {"provider_reason": reason, "call_id": str(call_id),
                  **({"provider_cause": cause} if cause else {})}
        if resend >= MODEL_RESENDS:
            raise DomainError(
                "MODEL_REPLY_UNAVAILABLE",
                "模型服务连续多次没有给出可用回复。",
                detail={**detail, "attempts": resend + 1},
            ) from None
        self.store.emit(scope, {
            "type": "model_resent", "call_id": str(call_id), "attempt": resend + 2,
            "reason": reason, "isolation": scope.isolation,
            **({"cause": cause} if cause else {}),
        })
        sleep(RESEND_PAUSE_SECONDS * (resend + 1))
        return resend + 1

    def _failover_at_boundary(
        self,
        scope,
        *,
        route,
        provider_key: str,
        active_tier: CapabilityTier,
        active_categories: tuple[str, ...],
        source_categories,
        tried_routes: set,
        reason: str,
        failed_call_id,
        tools,
        system,
        loaded_skills,
    ):
        """Select and bind a same-whitelist, same-tier, same-policy fallback at call boundary."""
        from pdos_next.core.service import digest

        candidates = self.failover_for(
            scope, route, tier=active_tier, data_categories=active_categories,
        )
        if not candidates:
            return None
        with self.store.transaction(scope, lock=True) as (session, run):
            for candidate in candidates:
                if not isinstance(candidate, FailoverCandidate):
                    continue
                if not candidate.whitelisted or candidate.tier != active_tier:
                    continue
                if (candidate.route.digest, candidate.provider_key) in tried_routes:
                    continue
                if (
                    candidate.allowed_data_categories is not None
                    and not set(active_categories) <= set(candidate.allowed_data_categories)
                ):
                    continue
                try:
                    new_decision = egress(
                        session, scope, candidate.provider_key, data_categories=source_categories,
                    )
                except DomainError:
                    continue
                failover_record = {
                    "from_provider": provider_key,
                    "to_provider": candidate.provider_key,
                    "from_model_version": route.version,
                    "to_model_version": candidate.route.version,
                    "tier": active_tier,
                    "reason": reason,
                    "failed_call_id": str(failed_call_id),
                }
                facts = {
                    "model_version": candidate.route.version,
                    "model_route_digest": candidate.route.digest,
                    "provider_key": candidate.provider_key,
                }
                if separate_model(run.versions, scope.isolation):
                    facts = {
                        "subtask_models": {
                            **run.versions.get("subtask_models", {}),
                            scope.isolation: facts,
                        }
                    }
                history = list(run.versions.get("failover_history", ()))
                history.append(failover_record)
                run.versions = {
                    **run.versions,
                    **facts,
                    "failover_history": history,
                }
                new_binding = ModelBinding(
                    model_version=candidate.route.version,
                    model_route_digest=candidate.route.digest,
                    tool_definitions_digest=digest(tools),
                    prompt_digest=digest(system),
                    isolation=scope.isolation,
                    cancel_epoch=scope.cancel_epoch,
                    loaded_skills=tuple(loaded_skills),
                ).model_dump(mode="json")
                self.store.emit(scope, {"type": "model_failover", **failover_record})
                return (
                    candidate.route,
                    candidate.provider_key,
                    new_decision,
                    new_binding,
                    failover_record,
                )
        return None

    def _recheck_dispatch(self, scope, route, provider_key, decision, pricing, *,
                          cache_sensitive=False, failover_active=False):
        """Every count/generation attempt uses the same current host-bound scope."""
        from pdos_next.agent.domain_bindings.proposal_context import check

        self.store.current(scope)
        if not failover_active:
            latest = self.route_for(scope)
            if (latest is None or latest.digest != route.digest
                    or self.provider_for(scope, latest) != provider_key):
                raise DomainError("VERSION_CONFLICT", "模型配置已变化。")
        else:
            latest = route
        check(self.store, scope)
        if self.context_guard is not None:
            self.context_guard(scope)
        categories = self.data_categories_for(scope) if self.data_categories_for else None
        with self.store.transaction(scope) as (session, _):
            checked = egress(session, scope, provider_key, data_categories=categories)
            if checked.data_categories != decision.data_categories:
                raise DomainError("SOURCE_STALE", "本次发送的资料类别已变化，请重新核对。")
            if ((cache_sensitive or route.protocol == "anthropic-native")
                    and getattr(checked, "prompt_cache_allowed", False)
                    != getattr(decision, "prompt_cache_allowed", False)):
                raise DomainError("SOURCE_STALE", "服务商缓存许可已变化，请重新发起。")
        if pricing:
            latest_price = self.rate_card_for(scope, latest)
            if latest_price is None or latest_price.snapshot() != pricing.snapshot():
                raise DomainError("VERSION_CONFLICT", "价格卡已变化。")
            latest_price.validate(provider_key, latest)

    def _count_context(self, scope, route, request, binding, decision, pricing):
        """A separate technical ledger call, carrying no business READ or model usage."""
        from pdos_next.core.service import digest

        cache_allowed = request.get("prompt_cache_allowed", True)
        payload = {**request, "prompt_cache_allowed": cache_allowed,
                   "endpoint": route.token_count_url}
        count_id, saved = self.store.claim(
            scope, "model.count_tokens:" + digest(payload), "model.count_tokens", payload,
            execution_binding={"kind": "unbound", "dispatch": "anthropic-count-tokens/v1",
                               "model_binding": binding},
        )
        if saved is not None:
            return ProviderTokenCount(saved["input_tokens"]), count_id
        try:
            self._recheck_dispatch(scope, route, decision.provider, decision, pricing)
            self.store.emit(scope, {"type": "egress_checked", "operation": "model.count_tokens",
                                   **{key: val.isoformat() if hasattr(val, "isoformat") else val
                                      for key, val in asdict(decision).items()},
                                   **self._egress_via(route.token_count_url)})
            with prompt_cache_policy(cache_allowed):
                count = self.client.count_tokens(
                    route, system=request["system"], messages=request["messages"],
                    tools=request["tools"], output_schema=request["output_schema"],
                    cancelled=lambda: self._cancelled(scope),
                )
            self.store.current(scope)
            self.store.settle(scope, count_id, result={"input_tokens": count.input_tokens},
                              usage=0, request_id=count.request_id)
            return count, count_id
        except ProviderError as error:
            code = "RATE_LIMITED" if error.code == "PROVIDER_RATE_LIMITED" else "SOURCE_UNAVAILABLE"
            if error.code == "MODEL_CANCELLED":
                try:
                    self.store.current(scope)
                except DomainError as current_error:
                    code = current_error.code
            self.store.release_call(scope, count_id, error=code, unknown=error.unknown,
                                    request_id=error.request_id)
            raise DomainError(code, "上下文预先计量未成功，未发起模型生成。",
                              detail={"provider_reason": error.code,
                                      "count_call_id": str(count_id)}) from None
        except Exception:
            self.store.release_call(scope, count_id, error="SOURCE_UNAVAILABLE", unknown=True)
            raise

    def _cancelled(self, scope):
        try:
            self.store.current(scope)
            return False
        except DomainError:
            return True
