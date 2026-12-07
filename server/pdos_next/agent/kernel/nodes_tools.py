"""The 小Pai graph's tool nodes: run a model's call batch and settle confirmations.

Every call is authorized in its own worker before its fresh query; the per-run
facts arrive as the RunBinding from .nodes_turn. Domain ports stay server bound.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from uuid import UUID

from langgraph.types import interrupt

from pdos_next.errors import DomainError

from .bindings import (
    DeferredRead,
    PendingResolution,
    ReadSource,
    SkillBinding,
    VerifiedResolution,
    WriteSource,
    execution_key,
)
from .nodes_turn import TOOLS_SPENT
from .pipeline import AroundToolContext
from .skills import SkillLoadInput
from .tool_arguments import tool_arguments
from .tool_failures import annotate as annotate_failure
from .tool_failures import failure_event
from .types import UNPARSED_ARGUMENTS, ToolCall


def tools(run, state):
    (ports, registry, catalog, scope, hooks) = (
        run.ports, run.registry, run.catalog, run.scope, run.hooks,
    )
    ports.current(scope)
    loaded = None
    bindings = {b["key"]: b for b in state["loaded"]}
    model_skills = {b["key"]: b for b in state["model_skills"]}
    calls = [ToolCall.model_validate(c) for c in state["calls"]]
    # The skills loaded when the model made these calls set their allowance.
    allowance = run.tool_allowance(state["model_skills"])
    if len(calls) + state["tools_used"] > allowance:
        # D597: none of this batch runs, and each call is told so. A tool call
        # left without a result keeps the model guessing which calls ran, and
        # some OpenAI-compatible providers refuse such a request.
        refused = json.dumps(annotate_failure({"error": DomainError(
            "MODEL_BUDGET_EXCEEDED", TOOLS_SPENT,
            detail={"reason_key": "tool_allowance_spent"},
        ).payload()}, None, []), ensure_ascii=False)
        _emit_failures(ports, scope, calls, {call.id: json.loads(refused) for call in calls})
        return {"calls": [], "tools_used": allowance, "messages": [
            *state["messages"],
            *({"role": "tool", "tool_call_id": call.id, "content": refused}
              for call in calls),
        ]}
    answers = {}

    def call_tool(index, call):
        nonlocal loaded
        ports.current(scope)
        if UNPARSED_ARGUMENTS in call.arguments:
            # D718: the provider wrote this call's arguments as broken JSON; it
            # runs nothing, not even a T0 recovery, and the model may resend it.
            raise DomainError(
                "VALIDATION_FAILED",
                "这次调用的参数不是合法的 JSON，没有执行；请按工具定义重新发出这次调用，"
                "参数较多时分几次调用。",
                422, detail={"reason_key": "arguments_not_json",
                             "shape": call.arguments[UNPARSED_ARGUMENTS]},
            )
        intent = execution_key(
            scope.run_id, state["model_call_id"] or state["tool_batch_id"], index
        )
        registered = registry.get(call.name)
        # P208: short-reference arguments request a human candidate even on a qualified tenant.
        forced_candidate = bool(
            registered.candidate_argument_keys
            and registered.candidate_argument_keys.intersection(call.arguments)
            and model_skills
        )
        recover = getattr(ports, "recover", None)
        if (registered.tier == "T0" and not forced_candidate
                and state["model_call_id"] and callable(recover)):
            # Restore the historical binding without consulting current skill enablement.
            # A miss still goes through all new-write preflight checks below.
            mismatch = None
            for raw in state["model_skills"]:
                source = WriteSource(
                    skill=SkillBinding.model_validate(raw),
                    model_call_id=UUID(state["model_call_id"]), response_index=index,
                )
                try:
                    recovered = recover(
                        scope, registered, call.arguments, intent, source=source
                    )
                except DomainError as error:
                    if error.code != "DUPLICATE_INTENT_CONFLICT":
                        raise
                    mismatch = error
                    continue
                if recovered is not None:
                    return ports.receipt(scope, recovered)
            if mismatch is not None:
                raise mismatch
        if loaded is None:
            loaded = run.restore_loaded(state)
        if call.name == "skill.load":
            registry.authorize(scope, call.name, call.arguments, loaded, ports.enabled)
            request = tool_arguments(SkillLoadInput, call.arguments)
            key, separator, group = request.name.partition("/")
            skill = catalog.load(key, scope, ports.enabled)
            if separator:
                if key not in bindings or group not in skill.group_by_tool.values():
                    raise DomainError("VALIDATION_FAILED",
                                      "请先加载技能，再选择其中列出的工具组。")
                groups = set(bindings[key].get("tool_groups", ()))
                groups.add(group)
                bindings[key] = {**bindings[key], "tool_groups": sorted(groups)}
                names = sorted(name for name, owner in skill.group_by_tool.items()
                               if owner == group and registry.get(name).available_in(scope))
                return registry.check_result(call.name, {
                    "skill": key, "version": skill.version,
                    "content": f"{group} 已加载，下一轮可用：" + "、".join(names),
                })
            loaded[skill.key] = skill
            if skill.key not in bindings or not skill.group_by_tool:
                bindings[skill.key] = run.load_binding(skill)
            result = {"skill": skill.key, "version": skill.version,
                      "content": skill.content}
            if rows := run.extraction_declarations(skill):
                result["row_schemas"] = rows
            project_context = getattr(ports, "skill_context", None)
            if callable(project_context):
                result.update(project_context(scope, state["goal"], bindings=tuple(
                    SkillBinding.model_validate(binding) for binding in bindings.values()
                )))
            return registry.check_result(call.name, result)
        spec = registry.authorize(scope, call.name, call.arguments, loaded, ports.enabled)
        # A group loaded by a sibling call first becomes visible on the next turn.
        # Use the binding that actually generated this call, including for T1/T2.
        sources = [
            skill for skill in loaded.values()
            if (bound := model_skills.get(skill.key))
            and bound["load_event_id"] == bindings[skill.key]["load_event_id"]
            and spec.name in skill.visible_operations(bound.get("tool_groups", ()))
        ] if spec.requires_loaded_skill else []
        if not sources and spec.requires_loaded_skill:
            for skill in loaded.values():
                if group := skill.group_by_tool.get(spec.name):
                    raise DomainError("FORBIDDEN_SCOPE",
                                      f"请先用 skill.load 加载 {skill.key}/{group}。")
        def _execute_tool(_ctx: AroundToolContext):
            if spec.kind != "write":
                if state["model_call_id"]:
                    read = ports.prepare_subtask if spec.subtask else ports.read
                    return read(
                        scope, spec, call.arguments, intent,
                        source=ReadSource(
                            model_call_id=UUID(state["model_call_id"]), response_index=index,
                        ),
                    )
                # Pure graph harnesses may have no persistent model row.
                # BoundHost refuses this path; it never creates trusted reads.
                return ports.read(scope, spec, call.arguments, intent)
            if forced_candidate or spec.tier in {"T1", "T2-prepare-only"}:
                if spec.prepare_requires_source:
                    binding = model_skills[sources[0].key] if sources else None
                    if not binding:
                        raise DomainError(
                            "FORBIDDEN_SCOPE", "准备动作须来自实际已加载方法的模型调用。"
                        )
                    if not state["model_call_id"]:
                        raise DomainError(
                            "SOURCE_UNAVAILABLE", "准备动作缺少实际模型调用账本。",
                        )
                    source = WriteSource(
                        skill=SkillBinding.model_validate(binding),
                        model_call_id=UUID(state["model_call_id"]), response_index=index,
                    )
                    return ports.prepare(scope, spec, call.arguments, intent, source=source)
                return ports.prepare(scope, spec, call.arguments, intent)
            skill = next(
                (s for s in sources if ports.qualified(scope, s, spec.name)),
                None,
            )
            if skill is None:
                return ports.prepare(scope, spec, call.arguments, intent)
            if not state["model_call_id"]:
                raise DomainError("SOURCE_UNAVAILABLE", "T0 缺少实际模型调用账本。")
            source = WriteSource(
                skill=SkillBinding.model_validate(model_skills[skill.key]),
                model_call_id=UUID(state["model_call_id"]), response_index=index,
            )
            try:
                written = ports.write(scope, spec, call.arguments, intent, source=source)
            except DomainError as error:
                if (error.code != "CONFIRMATION_REQUIRED"
                    or not spec.fallback_to_prepare_on_confirmation
                    or error.detail.get("allow_prepare_fallback") is not True):
                    raise
                return ports.prepare(scope, spec, call.arguments, intent)
            return ports.receipt(scope, written)

        tool_ctx = AroundToolContext(
            scope=scope, spec=spec, call=call, index=index, intent=intent,
            state=state, loaded=loaded, model_skills=model_skills,
            sources=sources, forced_candidate=forced_candidate,
        )
        return run.pipeline.run_around_tool(tool_ctx, _execute_tool)

    # Authorization always happens in each worker before its fresh query.
    parallel, serial = [], []
    for index, call in enumerate(calls):
        spec = run.registered(call.name)
        (parallel if spec and spec.tier == "READ" and spec.parallel_safe
         else serial).append((index, call))
    with ThreadPoolExecutor(max_workers=min(4, len(parallel) or 1)) as executor:
        # Each read runs in a copy of this context, so the attempt's stop signal
        # reaches the isolated children it starts (D269).
        futures = {c.id: executor.submit(copy_context().run, call_tool, i, c)
                   for i, c in parallel}
        for _, call in parallel:
            try:
                answers[call.id] = futures[call.id].result()
            except DomainError as exc:
                if exc.code == "CANCELLED_RUN":
                    raise
                answers[call.id] = {"error": exc.payload()}
    for index, call in serial:
        try:
            answers[call.id] = call_tool(index, call)
        except DomainError as exc:
            if exc.code == "CANCELLED_RUN":
                raise
            answers[call.id] = {"error": exc.payload()}
    deferred = [{**value.descriptor, "tool_call_id": key}
                for key, value in answers.items() if isinstance(value, DeferredRead)]
    if deferred:
        ordinary = {}
        for call in calls:
            value = answers[call.id]
            if not isinstance(value, DeferredRead):
                spec = run.registered(call.name)
                ordinary[call.id] = hooks.pack(
                    scope,
                    {
                        "value": value,
                        "tool": call.name,
                        "tier": spec.tier if spec else "READ",
                    },
                )
        return {"pending_subtasks": deferred, "batch_answers": ordinary,
                "loaded": list(bindings.values())}
    return finish_batch(run, state, calls, answers, bindings)


def collect_subtasks(run, state):
    ports, scope, hooks = run.ports, run.scope, run.hooks
    ports.current(scope)
    calls = [ToolCall.model_validate(c) for c in state["calls"]]
    answers = {key: hooks.unpack(scope, [entry])[0]["value"]
               for key, entry in state["batch_answers"].items()}
    names = {call.id: call.name for call in calls}
    for work in state["pending_subtasks"]:
        call_id = work["tool_call_id"]
        try:
            answers[call_id] = ports.collect_subtask(scope, work)
            ports.emit(
                scope, {"type": "tool_finished", "tool": names[call_id], "call_id": call_id}
            )
        except DomainError as error:
            if error.code == "CANCELLED_RUN":
                raise
            answers[call_id] = {"error": error.payload()}
    bindings = {b["key"]: b for b in state["loaded"]}
    return {**finish_batch(run, state, calls, answers, bindings),
            "pending_subtasks": [], "batch_answers": {}}


def finish_batch(run, state, calls, answers, bindings):
    (ports, registry, budget, scope, hooks, native, grounded, text_first) = (
        run.ports, run.registry, run.budget, run.scope, run.hooks, run.native, run.grounded,
        run.text_first,
    )
    # Each failure says what to do next, and stops a repeated one (D246).
    history = list(state["tool_results"])
    canonical = {call.id: registry.canonical_name(call.name, call.arguments) for call in calls}
    for call in calls:
        answers[call.id] = annotate_failure(
            answers[call.id], canonical[call.id], history, classifier=registry.error_classifier
        )
        history.append({"tool": canonical[call.id], "value": answers[call.id]})
    _emit_failures(ports, scope, calls, answers, canonical, registry.error_classifier)
    pending = list(state.get("pending_resolutions", []))
    for call in calls:
        value = answers[call.id]
        spec = run.registered(call.name)
        if (
            not spec
            or not spec.resolution_kind
            or not isinstance(value, dict)
            or value.get("requires_human") is not True
        ):
            continue
        verifier = registry.resolution_verifiers.get(spec.resolution_kind)
        if verifier is None:
            raise DomainError("SOURCE_UNAVAILABLE", "工具缺少已登记的确认回执核验器。")
        ref = verifier.pending(scope, value)
        item = PendingResolution(kind=spec.resolution_kind, tool=call.name, reference=ref)
        same = [row for row in pending if row["kind"] == item["kind"]
                and verifier.key(row["reference"]) == verifier.key(ref)]
        if same and same != [item]:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "候选等待引用已变化。")
        if not same:
            pending.append(item)
    specs = {call.id: run.registered(call.name) for call in calls}
    views = {
        call.id: ports.tool_message(scope, specs[call.id], answers[call.id])
        if specs[call.id] and callable(getattr(ports, "tool_message", None))
        else answers[call.id]
        for call in calls
    }
    messages = [
        *state["messages"],
        *[
            {
                "role": "tool",
                "tool_call_id": c.id,
                "content": json.dumps(
                    views[c.id],
                    ensure_ascii=False, default=str,
                ),
            }
            for c in calls
        ],
    ]
    from .context_runtime import idle_progress, retrieval_progress
    from .working_state import build_working_state

    previously_loaded = {skill["key"] for skill in state["loaded"]}
    for key, hook in registry.skill_hooks.items():
        if key in bindings and key not in previously_loaded:
            for instruction in hook.on_prepare_messages(scope, state["goal"]):
                messages.append(run.server_message(
                    "server_instruction", "runtime_state", {"instruction": instruction},
                    legacy=instruction,
                ))

    retrieval = {}
    # Counted for every main run, so the stall stop does not depend on the prompt
    # version; only the native prompts are also given D602's hint below.
    main = scope.isolation == "main"
    if main:
        previous = state.get("retrieval_progress", {})
        if previous.get("turn") != state["turns"] - 1:
            previous = {}
        # D602's stricter count resets on any round it cannot judge; a reset
        # round stores no ``sources``, so the next one starts it afresh.
        strict = retrieval_progress(
            {key: previous[key] for key in ("sources", "zero_gain_rounds")
             if key in previous},
            calls, answers, registry.search_sources,
        ) if registry.search_sources else {}
        retrieval = {**strict, **idle_progress(previous, calls, answers,
                                                registry.search_sources),
                     "turn": state["turns"]}
    tokens = getattr(ports, "runtime_budget", None)
    zero_gain = retrieval.get("zero_gain_rounds", 0) if native else 0
    ws = build_working_state(
        messages=messages,
        goal=state["goal"],
        turn=state["turns"],
        tools_used=state["tools_used"] + len(calls),
        model_limit=budget.model_turns,
        # Progress describes the next turn, including any skill just loaded in this batch.
        tool_limit=run.tool_allowance(bindings.values()),
        zero_gain_rounds=zero_gain,
        token_remaining=tokens(scope) if state["turns"] >= 4 and callable(tokens) else None,
        tool_results=history,
        pending_resolutions=pending,
    )
    if main:
        ports.emit(scope, {"type": "working_state_updated", **ws.to_process_projection()})
    if state["turns"] >= 4 or zero_gain >= 2:
        messages.append(ws.to_tail_message())
    history_reads_only = False
    if grounded and not text_first:
        only_history_before = (not state["tools_used"]
                               or state.get("history_reads_only", False))
        history_reads_only = only_history_before and all(
            c.name == "conversation.history" and isinstance(answers[c.id], dict)
            and isinstance(answers[c.id].get("turns"), list) and answers[c.id]["turns"]
            and "error" not in answers[c.id] for c in calls
        )
        instruction = (
            "可以直接用正文回答本会话先前说过的内容。"
            if history_reads_only else
            "有充分依据就调用 pdos_agent_output 交付；读取失败的查询没有返回命中数。"
        )
        messages.append(run.server_message("server_instruction", "runtime_state",
                                       {"instruction": instruction}, legacy=instruction))
    elif text_first and any(
        isinstance(answers[c.id], dict) and "error" in answers[c.id] for c in calls
    ):
        instruction = "读取失败的查询没有返回命中数，回答时请如实说明未查到的范围。"
        messages.append(run.server_message("server_instruction", "runtime_state",
                                       {"instruction": instruction}, legacy=instruction))
    return {
        "messages": messages,
        "loaded": list(bindings.values()),
        "calls": [],
        "tool_results": [
            *state["tool_results"],
            *[
                hooks.pack(scope, {
                    "tool": canonical[c.id],
                    # An unregistered name ran nothing: its entry is only the
                    # server's own refusal.
                    "tier": specs[c.id].tier if specs[c.id] else "READ",
                    "taint": specs[c.id].taint if specs[c.id] else "trusted",
                    "value": answers[c.id],
                    **({"model_view": {key: views[c.id][key] for key in (
                        "result_handle", "page", "total_pages",
                    )}} if isinstance(views[c.id], dict) and views[c.id].get("truncated")
                        and "result_handle" in views[c.id] else {}),
                })
                for c in calls
            ],
        ],
        "tools_used": state["tools_used"] + len(calls),
        "pending_resolutions": pending,
        **({"retrieval_progress": retrieval} if main else {}),
        **({"history_reads_only": history_reads_only} if grounded else {}),
    }


def _emit_failures(ports, scope, calls, answers, canonical=None, classifier=None):
    """Record each failed call as a ``tool_failed`` run event (D834).

    A failure used to leave only an unmatched ``tool_started`` (or nothing, when it was
    refused before running), so no run record said which tools fail and why.
    """
    emit = getattr(ports, "emit", None)
    if not callable(emit):
        return
    for call in calls:
        options = {"target": (canonical or {}).get(call.id)}
        if classifier is not None:
            options["classifier"] = classifier
        event = failure_event(call.id, call.name, answers.get(call.id), **options)
        if event is not None:
            emit(scope, event)


def await_resolution(run, state):
    ports, registry, scope, hooks = run.ports, run.registry, run.scope, run.hooks
    ports.current(scope)
    pending = state.get("pending_resolutions", [])
    if not pending:
        return {}
    current = pending[0]
    answer, trusted = hooks.resolution(
        scope, lambda: interrupt({**current["reference"], "type": current["kind"]}),
    )
    ports.current(scope)
    if not isinstance(trusted, VerifiedResolution):
        raise DomainError("FORBIDDEN_SCOPE", "普通答复不能代替服务器回执。")
    envelope = trusted.envelope()
    if answer != envelope or trusted.input_ref in state.get("consumed_input_refs", []):
        raise DomainError("FORBIDDEN_SCOPE", "确认输入未核对或已被消费。")
    verifier = registry.resolution_verifiers.get(trusted.kind)
    if verifier is None:
        raise DomainError("FORBIDDEN_SCOPE", "当前运行没有登记此确认回执类型。")
    resolved_index = next((index for index, item in enumerate(pending)
                          if item["kind"] == trusted.kind and
                          verifier.matches(scope, item["reference"], trusted)), None)
    if resolved_index is None:
        raise DomainError("FORBIDDEN_SCOPE", "确认回执不属于本次运行的待确认候选。")
    selected = pending[resolved_index]
    return {
        "pending_resolutions": pending[:resolved_index] + pending[resolved_index + 1:],
        "consumed_input_refs": [
            *state.get("consumed_input_refs", []), envelope["input_ref"],
        ],
        "messages": [*state["messages"], run.server_message(
            trusted.kind, "server", envelope,
            legacy=json.dumps(envelope, ensure_ascii=False),
        )],
        "tool_results": [*state["tool_results"], {
            "tool": selected["tool"], "tier": "T1", "taint": "trusted",
            "value": {"state": verifier.result_state, **envelope},
        }],
    }
