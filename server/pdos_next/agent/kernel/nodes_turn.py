"""The 小Pai graph's turn nodes and the facts bound to one run.

graph.AgentKernel.nodes binds a RunBinding once per run; every node receives it
with the checkpointed state. This module holds the turn: prepare the context,
call the model, route its questions, verify and finalize the result. Tool
execution lives in .nodes_tools. Domain and provider ports remain server bound.
"""

import json
from uuid import uuid4

from langgraph.types import interrupt
from pydantic import ValidationError

from pdos_next.errors import DomainError

from . import daily_reply
from .bindings import SkillBinding
from .disclosure import disclosure
from .pipeline import (
    BeforeFinishContext,
    BeforeModelContext,
    build_default_pipeline,
)
from .types import REPORT_ISSUES, AgentOutput, ModelTurn
from .wire_layout import typed

# P188 (D745): a loaded skill may declare more main-loop tool calls than the default,
# up to this ceiling. A text declaration stays advisory, and a lower one does not tighten.
SKILL_TOOL_CEILING = 96


def skill_tool_allowance(default, skills):
    declared = []
    for skill in skills:
        budget = skill.metadata.get("budget")
        value = budget.get("tool_calls") if isinstance(budget, dict) else None
        if type(value) is int and value > 0:
            declared.append(min(SKILL_TOOL_CEILING, value))
    return max([default, *declared])


# P122 (D477): told to the model on its last turn of the main graph, at the context tail.
FINAL_TURN = (
    "运行预算只剩这最后一轮。不要再调用任何工具（这一轮的工具调用不会执行），也不要再追问；"
    "依据已取得的结果，先用一两句回答用户的问题。没有找到记录时，说清查找范围；"
    "还有缺口时，给出具体的下一步。按用户要求的详略补充必要依据，工具过程留在运行记录里。"
    "summary、unknowns 和 unfinished 各写各自的信息，避免反复解释同一限制。"
)
# What ran out, in the person's words (11-16 assessment §2): a spent personal budget
# needs an administrator, a provider rate limit needs a short wait, and a spent run
# allowance only needs a follow-up. They used to share one sentence.
STOPPED = {
    "RUN_BUDGET_EXHAUSTED": "本次运行的 token 额度已用完，可以继续追问，从这里接着做",
    "PERSONAL_BUDGET_EXHAUSTED": (
        "你的个人模型预算（费用、调用次数或 token）已用完，请联系租户管理员调整预算后再继续"
    ),
    "MODEL_PROVIDER_RATE_LIMITED": "模型服务暂时限流，请稍等一两分钟再试",
    # P185: the gateway asked again and still got no usable reply.
    "MODEL_REPLY_UNAVAILABLE": (
        "模型服务连续几次中断或没有给出可用回复，可以稍后继续追问，从这里接着做"
    ),
    "MODEL_BUDGET_EXCEEDED": "本轮查找预算已用完，可以继续追问，让小Pai接着深入查",
}
# A run that learns nothing new for this many complete rounds in a row will not
# find more (11-20: 4 of 26 no-result questions ran all 12 turns into the budget).
# The next turn is then the last one, whatever the prompt version says.
STALL_ROUNDS = 3
FINAL_TURN_STALLED = (
    "连续几轮查找都没有得到新的结果（查无记录或读取失败），继续查找不会更好，这是本次运行的最后一轮。"
    "不要再调用任何工具（这一轮的工具调用不会执行），也不要再追问；"
    "先用一两句说清查过哪些范围、没有找到什么、哪些读取没有成功，再给出具体的下一步"
    "（例如换个说法、补充资料，或请有权限的人确认）。"
    "summary、unknowns 和 unfinished 各写各自的信息，避免反复解释同一限制。"
)
STALLED_STOP = "连续几轮查找都没有得到新的结果，已停止继续查找，保留已完成动作与已核对结果。"
# P180: follows the messages a person added while this run was working.
STEERED = (
    "用户在本次运行处理过程中补充了上面的消息，它是最新的人类消息。"
    "在原请求的基础上按它调整后续工作；原请求中没有被它改动的部分仍然有效。"
    "已经完成的动作不重复办理。"
)


def stalled_search(state):
    """The rounds just before this turn learned nothing new STALL_ROUNDS times in a row."""
    progress = state.get("retrieval_progress") or {}
    return (progress.get("turn") == state["turns"]
            and progress.get("idle_rounds", 0) >= STALL_ROUNDS)


# D597: the result of every call in a batch that exceeds the run's tool allowance.
TOOLS_SPENT = "本次运行的工具调用额度已用完，这一批调用都没有执行。"
# P122 (D477): appended when format repair ran out and the model's own summary is kept.
UNVERIFIED = "\n\n（系统说明：这份回答的格式没有通过核对，其中的内容和引用未经系统核对。）"


def kept_summary(output):
    """The model's own summary text when its final output failed only the structure check."""
    text = output.get("summary") if isinstance(output, dict) else None
    return text.strip() if isinstance(text, str) and text.strip() else None


def without_questions(output):
    """A question on the last turn can never be answered in this Run: list it as unfinished."""
    asked = [item["question"] for item in output.get("questions") or []
             if isinstance(item, dict) and isinstance(item.get("question"), str)]
    unfinished = output.get("unfinished")
    return {**output, "status": "partial", "questions": [],
            "unfinished": [*(unfinished if isinstance(unfinished, list) else []),
                           *(f"待你确认：{question}" for question in asked)]}



class RunBinding:
    """What one run's nodes share: ports, prompt identity and server-only helpers.

    Built once per run from the kernel. It carries no graph state; every value
    the model can influence travels in the checkpointed state instead.
    """

    def __init__(self, kernel, scope, *, preload=(), hooks, pipeline=None):
        self.kernel, self.scope, self.preload, self.hooks = kernel, scope, preload, hooks
        self.ports, self.registry = kernel.ports, kernel.registry
        self.catalog, self.budget = kernel.catalog, kernel.budget
        self.prompt, self.kernel_system = kernel.prompt, kernel.system
        self.pipeline = pipeline or build_default_pipeline(
            self.registry,
            hooks,
            ports=self.ports,
            catalog=self.catalog,
            final_turn_notice=FINAL_TURN,
            stalled_notice=FINAL_TURN_STALLED,
            steered_notice=STEERED,
        )
        caps = self.prompt.capabilities
        self.native = scope.isolation == "main" and caps.native_output
        self.grounded = self.native and caps.grounded_reply
        self.text_first = self.native and caps.text_first_reply
        self.facade_primitives = scope.isolation == "main" and caps.facade_primitives
        self.daily = scope.daily_reply and scope.isolation == "main"
        self.output_schema = (daily_reply.SCHEMA if self.daily
                              else kernel.output_schema(scope.isolation))
        self.evidence = self.prompt.evidence_type(self.catalog, scope.isolation)
        self.system, self.identity = kernel.system, kernel.prompt_identity
        if self.daily:
            self.system, self.identity = daily_reply.SYSTEM, daily_reply.IDENTITY
        elif self.evidence is not None:
            self.system, self.identity = self.prompt.evidence_prompt(self.evidence)

    def server_message(self, kind, source, body, *, legacy):
        # Typed JSON under message layout 2, the released text otherwise (D595).
        return typed(self.prompt.version, self.scope.isolation, kind, source, body,
                     legacy=legacy)

    def disclosed(self, loaded, bindings, previous_order=()):
        """Only the loaded skills' commands reach the model this turn.

        Derived per model call, never captured once: a mid-run skill.load
        widens it, and the server is the only author. Anything callable
        without a loaded skill stays disclosed (see .disclosure).
        With ``previous_order`` (P202), already-disclosed tools keep their
        exact prefix positions and new tools append at the tail.
        """
        operations = set()
        for binding in bindings:
            operations.update(loaded[binding["key"]].visible_operations(
                binding.get("tool_groups", ()),
            ))
        return json.loads(json.dumps(disclosure(
            self.registry, self.scope.isolation, operations, self.scope,
            previous_order=previous_order,
            facade_primitives=self.facade_primitives,
        )))

    def load_binding(self, skill):
        event_id = self.ports.emit(self.scope, {
            "type": "skill_loaded", "key": skill.key, "version": skill.version,
            "digest": skill.digest, "isolation": self.scope.isolation,
        })
        return SkillBinding(
            key=skill.key, version=skill.version, digest=skill.digest,
            load_event_id=event_id,
        ).model_dump(mode="json")

    @staticmethod
    def extraction_declarations(skill):
        return [item.model_dump(mode="json") for item in skill.row_schemas]

    def tool_allowance(self, bindings):
        """P188 (D745): the main loop allows what its loaded skills declare."""
        configured = getattr(self.catalog, "configuration", None)
        if self.scope.isolation != "main" or not callable(configured):
            return self.budget.tool_calls
        # Only the declaration is read here; restore_loaded checks loading itself.
        skills = [skill for raw in bindings
                  if (skill := configured(raw.get("key"))) is not None
                  and skill.digest == raw.get("digest")]
        return skill_tool_allowance(self.budget.tool_calls, skills)

    def restore_loaded(self, state):
        restored = {}
        for raw in state["loaded"]:
            try:
                binding = SkillBinding.model_validate(raw)
            except ValidationError:
                raise DomainError("VERSION_CONFLICT", "原技能检查点缺少固定版本。") from None
            skill = self.catalog.load(binding.key, self.scope, self.ports.enabled)
            if skill.version != binding.version or skill.digest != binding.digest:
                raise DomainError("VERSION_CONFLICT", "已加载技能内容或版本已变化。")
            if skill.key in restored:
                raise DomainError("VERSION_CONFLICT", "原技能检查点身份重复。")
            restored[skill.key] = skill
        return restored

    @staticmethod
    def partial(state, reason="运行预算已用完，保留已完成动作与已核对结果。"):
        return {
            "exhausted": True,
            "calls": [],
            "output": {
                "status": "partial",
                "summary": reason,
                "result": {"actions": state["tool_results"]},
                "questions": [],
                "unfinished": ["剩余目标尚未完成"],
            },
        }

    def registered(self, name):
        # A name the model made up is that call's own error, returned to the model
        # by ``call_tool`` in .nodes_tools; it never fails the rest of the batch (D479).
        try:
            return self.registry.get(name)
        except DomainError:
            return None


def prepare(run, state):
    (ports, catalog, scope, daily) = (
        run.ports, run.catalog, run.scope, run.daily,
    )
    ports.current(scope)
    loaded = {}
    skills = []
    for name in (() if daily else run.preload):
        skill = catalog.load(name, scope, ports.enabled)
        loaded[name] = run.load_binding(skill)
        skills.append(skill)
    project_context = getattr(ports, "skill_context", None)
    context = {} if daily else project_context(scope, state["goal"], bindings=tuple(
        SkillBinding.model_validate(binding) for binding in loaded.values()
    )) if callable(project_context) else {"context": ports.context(scope, state["goal"])}
    envelope = {"goal": state["goal"], **context}
    row_schemas = {skill.key: rows for skill in skills
                   if (rows := run.extraction_declarations(skill))}
    if row_schemas:
        envelope["row_schemas"] = row_schemas
    messages = [{"role": "user", "content": json.dumps(envelope, ensure_ascii=False)},
                *({"role": "user", "content": skill.content} for skill in skills)]
    prepared = run.pipeline.run_before_model(BeforeModelContext(
        phase="prepare", scope=scope, goal=state["goal"], state=state,
        loaded=loaded, messages=messages, server_message=run.server_message, daily=daily,
    ))
    messages = prepared.messages
    return {
        "run_id": str(scope.run_id),
        "messages": messages,
        "loaded": list(loaded.values()),
        "model_skills": [],
        "model_call_id": None,
        "tool_batch_id": str(uuid4()),
        "turns": 0,
        "tools_used": 0,
        "validation_failures": 0,
        "tool_results": [],
        "pending_resolutions": [],
        "consumed_input_refs": [],
        "exhausted": False,
        "output": {},
        "calls": [],
        "disclosed_order": [],
    }


def model(run, state):
    ports, registry, budget, scope, hooks = (
        run.ports, run.registry, run.budget, run.scope, run.hooks,
    )
    native, grounded, text_first, daily = run.native, run.grounded, run.text_first, run.daily
    output_schema, evidence, system, identity = (
        run.output_schema, run.evidence, run.system, run.identity,
    )
    ports.current(scope)
    loaded = run.restore_loaded(state)
    main = scope.isolation == "main"
    tools_out = state["tools_used"] >= run.tool_allowance(state["loaded"])
    if state["turns"] >= budget.model_turns or (tools_out and not main):
        return run.partial(state)
    # P122 (D477): the main graph's last turn is for answering. The model is told
    # so at the context tail; the tool definitions and the prefix do not change.
    # Calls it makes on this turn anyway are not run (user 2026-11-14): no turn
    # is left to use their results.
    spent = tools_out or state["turns"] == budget.model_turns - 1
    stalled = main and not spent and stalled_search(state)
    last = main and (spent or stalled)
    # P180: what the person added while the run was working joins the context
    # tail before this turn. The ids travel in the state, so a repeated attempt
    # reads the same messages; a run with no further turn leaves them unread.
    read_steers = getattr(hooks, "steers", None)
    steered = list(state.get("steered") or [])
    fresh = read_steers(scope, steered) if main and not daily and callable(
        read_steers) else []
    if (main and not daily and not fresh and not steered
            and not state["validation_failures"]
            and not state.get("pending_resolutions")):
        det = run.pipeline.run_before_finish(BeforeFinishContext(
            phase="deterministic", scope=scope, state=state, output={}, loaded=loaded,
        ))
        if det.deterministic_result is not None:
            return {"calls": [], "output": det.deterministic_result}
    ports.emit(scope, {"type": "model_started", "turn": state["turns"] + 1})
    messages = hooks.hydrate(scope, state["messages"])
    if fresh:
        steered = [*steered, *(item["id"] for item in fresh)]
        ports.emit(scope, {"type": "steer_applied",
                           "input_ids": [item["id"] for item in fresh]})
    turn_ctx = run.pipeline.run_before_model(BeforeModelContext(
        phase="turn", scope=scope, goal=state["goal"], state=state, loaded=loaded,
        messages=messages, server_message=run.server_message,
        steered_messages=fresh, prompt_version=run.prompt.version,
        is_last_turn=last, is_stalled=stalled, daily=daily,
    ))
    messages = turn_ctx.messages
    tools_for_call = (
        [] if daily else run.disclosed(
            loaded, state["loaded"], state.get("disclosed_order") or (),
        )
    )
    try:
        envelope = json.loads(state["messages"][0]["content"])
        work_state = envelope.get("context", {}).get("work_state", {})
        if work_state.get("context_incomplete"):
            from .context_budget import required_items

            missing = [item for item in required_items(
                run.kernel_system, tools_for_call, messages,
            ) if item["field"] in {
                "work_state.root_goal", "work_state.current_goal", "work_state.constraints",
                "work_state.exclusions", "work_state.focus_objects", "work_state.citations",
            }]
            stopped = run.partial(
                state, "context_incomplete：必需工作状态未完整载入，请核对本次携带后继续。"
            )
            stopped["output"].update(
                unfinished=[] if missing else work_state.get("missing", []),
                result={"context_incomplete": True, "missing": missing,
                        "actions": state["tool_results"]},
            )
            return stopped
        model_step = getattr(ports, "model_step", None)
        response = (model_step if callable(model_step) else ports.model)(
            scope,
            system=system,
            messages=[{"role": "user", "content": state["goal"]}] if daily else messages,
            tools=tools_for_call,
            output_schema=output_schema,
            loaded_skills=tuple(SkillBinding.model_validate(b) for b in state["loaded"]),
            prompt_identity=identity,
        )
        turn, admitted_messages = response if callable(model_step) else (
            response, messages,
        )
    except DomainError as error:
        if error.reason == "CONTEXT_INCOMPLETE":
            missing = error.detail.get("missing", [])
            stopped = run.partial(state, "context_incomplete：" + error.message)
            stopped["output"].update(
                unfinished=[],
                result={"context_incomplete": True, "missing": missing,
                        "context_budget": error.detail.get("context_budget", {}),
                        "recovery": error.recovery,
                        "actions": state["tool_results"]},
            )
            return stopped
        if error.reason == "CONVERSATION_HISTORY_REVOKED":
            return run.partial(
                state,
                "会话中引用的资料已无权读取或已撤回，本次处理已停止。请重新发起，小Pai会按当前权限重新整理。",
            )
        if error.code != "RATE_LIMITED" and error.reason != "MODEL_REPLY_UNAVAILABLE":
            raise
        stopped = run.partial(state, STOPPED.get(error.reason, error.message.rstrip("。"))
                          + "。已完成的动作和已核对的结果都已保留。")
        stopped["output"]["result"]["stopped_by"] = error.reason
        return stopped
    if not isinstance(turn, ModelTurn):
        raise DomainError("VALIDATION_FAILED", "模型未返回登记的结构。")
    if daily:
        if turn.calls or not turn.text.strip():
            raise DomainError("VALIDATION_FAILED", "日常问答未收到可显示的正文。")
        return {"calls": [], "turns": 1, "output": {
            "status": "completed", "summary": turn.text, "result": {},
        }, "model_call_id": str(turn.ledger_call_id) if turn.ledger_call_id else None}
    calls = [c.model_dump(mode="json") for c in turn.calls]
    if len({c.id for c in turn.calls}) != len(turn.calls):
        raise DomainError("VALIDATION_FAILED", "模型回复含重复协议调用身份。")
    assistant = {"role": "assistant", "content": turn.text}
    if turn.continuation is not None:
        assistant["provider_continuation"] = turn.continuation
    if calls and last:
        # The last turn, or the tool allowance is spent: these calls are not run.
        stopped = run.partial(state, STALLED_STOP) if stalled else run.partial(state)
        stopped["turns"] = state["turns"] + 1
        return stopped
    for key in loaded if calls else ():
        hook = registry.skill_hooks.get(key)
        question = (
            hook.intercept_tool_calls(scope, state["goal"], turn.calls, state)
            if hook
            else None
        )
        if question:
            # No tool from this turn has run. Keep the question in the dialogue;
            # replaying a native tool request here would leave it without a result.
            return {
                "messages": hooks.dehydrate(scope, [
                    *admitted_messages,
                    {"role": "assistant", "content": question.model_dump_json()},
                ]),
                **({"steered": steered} if fresh else {}),
                "calls": [], "turns": state["turns"] + 1,
                "output": {
                    "status": "needs_input", "summary": "", "result": {},
                    "questions": [question.model_dump(mode="json")], "unfinished": [],
                },
            }
    if calls:
        assistant["tool_calls"] = calls
    output = turn.structured or {}
    if evidence is not None and not calls:
        output = {"status": "completed", "summary": "", "result": output}
    if (native and scope.trigger == "conversation" and not calls
            and (text_first or not state["tools_used"]
                 or grounded and state.get("history_reads_only"))
            and turn.structured is None and turn.text.strip()):
        output = {"status": "completed", "summary": turn.text}
    if last and not calls and output.get("status") == "needs_input":
        output = without_questions(output)
    if (main and not calls and not output and turn.text.strip()
            and (stalled or state["turns"] + 1 >= budget.model_turns)):
        # D617: the model answered in the reply's text instead of the final-answer
        # form, and no turn is left to ask for it. The text goes to verify as a
        # result without the registered structure, which keeps it under P122:
        # the summary is kept and marked unverified. It used to be dropped.
        output = {"summary": turn.text}
    return {
        "messages": hooks.dehydrate(scope, [*admitted_messages, assistant]),
        "calls": calls,
        "output": output,
        "turns": state["turns"] + 1,
        "model_skills": list(state["loaded"]),
        "disclosed_order": [item["name"] for item in tools_for_call],
        "model_call_id": str(turn.ledger_call_id) if turn.ledger_call_id else None,
        "tool_batch_id": str(uuid4()),
        **({"steered": steered} if fresh else {}),
    }


def route(run, state):
    ports, scope, hooks = run.ports, run.scope, run.hooks
    if not state["calls"] and state["output"].get("status") == "needs_input":
        try:
            questions = AgentOutput.model_validate(state["output"]).questions
        except ValidationError:
            # Malformed questions follow the same bounded verification repair
            # as other model output, without persisting an invalid interruption.
            return {}
        ports.emit(
            scope,
            {
                "type": "needs_input",
                "questions": [q.model_dump(mode="json") for q in questions],
            },
        )
        answer = hooks.answer(scope, lambda: interrupt(
            {
                "run_id": str(scope.run_id),
                "questions": [q.model_dump(mode="json") for q in questions],
            }
        ))
        ports.current(scope)
        return {
            "answered_question": True,
            "messages": [
                *state["messages"],
                run.server_message(
                    "human_answers", "requester", {"answers": answer},
                    legacy=json.dumps({"answers": answer}, ensure_ascii=False),
                ),
            ],
            "output": {},
        }
    return {}


def verify(run, state):
    (ports, budget, scope, hooks, daily, evidence) = (
        run.ports, run.budget, run.scope, run.hooks, run.daily, run.evidence,
    )
    ports.current(scope)
    structural = False
    try:
        try:
            result = AgentOutput.model_validate(state["output"]).model_dump(mode="json")
            if evidence is not None and not state.get("exhausted"):
                result["result"] = evidence.model_validate(result["result"]).model_dump(
                    mode="json"
                )
        except ValidationError:
            structural = True  # Never reached reference verification.
            raise
        if state.get("exhausted") and result["result"].get("context_incomplete"):
            return {"output": result}
        if scope.isolation != "main":
            from pdos_next.agent.kernel.disclosure import incomplete_views

            pending = incomplete_views(hooks.unpack(scope, state["tool_results"]))
            if pending:
                raise DomainError(
                    "MISSING_REQUIRED_EVIDENCE", "隔离读取仍有未续读的结果片段。",
                    detail={"result_pages": pending},
                )
        actual = hooks.unpack(scope, state["tool_results"])
        verified = run.pipeline.run_before_finish(BeforeFinishContext(
            phase="verify", scope=scope, state=state, output=result, tool_results=actual,
        ))
        result = verified.output
        AgentOutput.model_validate(result)
        return {"output": result}
    except (ValueError, ValidationError, DomainError) as error:
        failures = state["validation_failures"] + 1
        main = scope.isolation == "main"
        spent = daily or main and state["turns"] >= budget.model_turns
        if failures > budget.validation_retries or state.get("exhausted") or spent:
            # P122 (D477): a result that only failed the structure check keeps the
            # model's own summary, marked as unverified. One that reference
            # verification rejected is still withheld.
            kept = kept_summary(state["output"]) if structural and main else None
            return {
                "output": {
                    "status": "partial",
                    "summary": kept + UNVERIFIED if kept else "结果未通过完整核对。",
                    "result": {"actions": state["tool_results"]},
                    "questions": [],
                    "unfinished": ["最终结构或引用尚未核对"],
                },
                "exhausted": True,
            }
        reported = (state["output"].get(REPORT_ISSUES)
                    if structural and isinstance(state["output"], dict) else None)
        issues = reported[:8] if isinstance(reported, list) and reported else [
            {"path": ".".join(str(part) for part in item["loc"])[:200],
             "type": item["type"]}
            for item in error.errors(include_input=False, include_url=False)[:8]
        ] if isinstance(error, ValidationError) else [
            {"type": error.code if isinstance(error, DomainError)
             else "result_verification_failed"}
        ]
        if isinstance(error, DomainError) and error.detail.get("result_pages"):
            issues.append({"result_pages": error.detail["result_pages"]})
        return {
            "output": {},
            "validation_failures": failures,
            "messages": [
                *state["messages"],
                {
                    "role": "user",
                    "content": "上一结果未通过结构或引用核对，请依据已验证台账修正；"
                    "不重复已办理动作。字段核对错误："
                    + json.dumps(issues, ensure_ascii=False)
                    + "。list_type 表示必须使用 JSON 数组，无项目时用 []。",
                },
            ],
        }


def finalize(run, state):
    ports, scope = run.ports, run.scope
    ports.current(scope)
    finished = run.pipeline.run_before_finish(BeforeFinishContext(
        phase="finalize", scope=scope, state=state, output=state["output"],
    ))
    ports.finish(scope, finished.output)
    ports.emit(scope, {"type": "finished", "status": state["output"]["status"]})
    return {}
