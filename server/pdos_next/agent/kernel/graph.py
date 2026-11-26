"""The sole 小Pai graph. Domain and provider ports remain server bound on every node."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from typing import Protocol, TypedDict
from uuid import UUID, uuid4

from langgraph.types import interrupt
from pydantic import ValidationError

from pdos_next.errors import DomainError

from . import daily_reply
from .bindings import (
    DeferredRead,
    PendingResolution,
    ReadSource,
    SkillBinding,
    VerifiedResolution,
    WriteSource,
    execution_key,
)
from .disclosure import disclosure
from .prompts import PromptCatalog, history_contract
from .registry import ToolRegistry
from .skills import SkillCatalog, SkillLoadInput
from .tool_arguments import tool_arguments
from .tool_failures import annotate as annotate_failure
from .types import (
    UNPARSED_ARGUMENTS,
    AgentOutput,
    ModelTurn,
    RunScope,
    ToolCall,
    WireAgentOutput,
    reply_channels,
)
from .wire_layout import typed


class HostPorts(Protocol):
    def current(self, scope: RunScope) -> None: ...
    def context(self, scope: RunScope, goal: str) -> dict: ...
    def enabled(self, scope: RunScope, skill) -> bool: ...
    def qualified(self, scope: RunScope, skill, operation: str) -> bool: ...
    def model(
        self, scope: RunScope, *, system, messages, tools, output_schema, loaded_skills=(),
        prompt_identity=None,
    ) -> ModelTurn: ...
    def read(
        self, scope: RunScope, spec, arguments: dict, intent_key: str,
        *, source: ReadSource | None = None,
    ) -> dict: ...
    def prepare_subtask(self, scope: RunScope, spec, arguments: dict, intent: str,
                        *, source: ReadSource) -> DeferredRead | dict: ...
    def collect_subtask(self, scope: RunScope, work: dict) -> dict: ...
    def prepare(
        self, scope: RunScope, spec, arguments: dict, intent_key: str,
        *, source: WriteSource | None = None,
    ) -> dict: ...
    def write(
        self, scope: RunScope, spec, arguments: dict, intent_key: str, *, source: WriteSource
    ) -> dict: ...
    def receipt(self, scope: RunScope, result: dict) -> dict: ...
    def recover(
        self, scope: RunScope, spec, arguments: dict, intent_key: str, *, source: WriteSource
    ) -> dict | None: ...
    def verify(self, scope: RunScope, result: dict, tool_results: list[dict]) -> dict: ...
    def emit(self, scope: RunScope, event: dict) -> UUID: ...
    def finish(self, scope: RunScope, result: dict) -> None: ...


class GraphState(TypedDict, total=False):
    run_id: str
    goal: str
    messages: list[dict]
    loaded: list[dict]
    model_skills: list[dict]
    model_call_id: str | None
    tool_batch_id: str
    calls: list[dict]
    output: dict
    tools_used: int
    turns: int
    validation_failures: int
    tool_results: list[dict]
    exhausted: bool
    pending_subtasks: list[dict]
    batch_answers: dict
    pending_resolutions: list[PendingResolution]
    consumed_input_refs: list[str]
    retrieval_progress: dict
    history_reads_only: bool
    answered_question: bool
    # P180: ids of the mid-run messages already in ``messages``.
    steered: list[str]
    # P202: append-only disclosed tool name order across turns of this run.
    disclosed_order: list[str]


@dataclass(frozen=True)
class Budget:
    model_turns: int = 12
    tool_calls: int = 40
    validation_retries: int = 2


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


class AgentKernel:
    def __init__(self, ports, registry: ToolRegistry, catalog=None, budget=None, prompt=None):
        self.ports, self.registry = ports, registry
        self.prompt = prompt or PromptCatalog().active
        if catalog is None and registry.catalog_factory is not None:
            catalog = registry.catalog_factory(prompt_version=self.prompt.version)
        if catalog is None:
            catalog = getattr(ports, "catalog", None)
        self.catalog = catalog if catalog is not None else SkillCatalog(
            prompt_version=self.prompt.version
        )
        bound_version = getattr(self.catalog, "prompt_version", self.prompt.version)
        if history_contract(bound_version) != history_contract(self.prompt.version):
            raise DomainError(
                "VERSION_CONFLICT", "技能上下文合同与当前提示词不一致，请重新加载运行配置。"
            )
        self.budget = budget or Budget()
        self.system, self.prompt_identity = self.prompt.compose(self.catalog.index)

    def output_schema(self, isolation):
        evidence = self.prompt.evidence_type(self.catalog, isolation)
        if evidence is not None:
            return evidence.model_json_schema()
        if isolation == "main" and self.prompt.capabilities.native_output:
            return reply_channels(self.catalog.answer_type, version=self.prompt.version)
        return WireAgentOutput.model_json_schema()

    def nodes(self, scope: RunScope, *, preload=(), hooks):
        """The node bodies bound to one run, by graph node name."""
        ports, registry, catalog, budget = self.ports, self.registry, self.catalog, self.budget

        caps = self.prompt.capabilities
        native = scope.isolation == "main" and caps.native_output
        grounded = native and caps.grounded_reply
        text_first = native and caps.text_first_reply
        daily = scope.daily_reply and scope.isolation == "main"
        output_schema = daily_reply.SCHEMA if daily else self.output_schema(scope.isolation)

        evidence = self.prompt.evidence_type(catalog, scope.isolation)
        system, identity = self.system, self.prompt_identity
        if daily:
            system, identity = daily_reply.SYSTEM, daily_reply.IDENTITY
        elif evidence is not None:
            system, identity = self.prompt.evidence_prompt(evidence)

        def server_message(kind, source, body, *, legacy):
            # Typed JSON under message layout 2, the released text otherwise (D595).
            return typed(self.prompt.version, scope.isolation, kind, source, body,
                         legacy=legacy)

        def disclosed(loaded, bindings, previous_order=()):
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
                registry, scope.isolation, operations, scope, previous_order=previous_order,
            )))

        def load_binding(skill):
            event_id = ports.emit(scope, {
                "type": "skill_loaded", "key": skill.key, "version": skill.version,
                "digest": skill.digest, "isolation": scope.isolation,
            })
            return SkillBinding(
                key=skill.key, version=skill.version, digest=skill.digest,
                load_event_id=event_id,
            ).model_dump(mode="json")

        def extraction_declarations(skill):
            return [item.model_dump(mode="json") for item in skill.row_schemas]

        def tool_allowance(bindings):
            """P188 (D745): the main loop allows what its loaded skills declare."""
            configured = getattr(catalog, "configuration", None)
            if scope.isolation != "main" or not callable(configured):
                return budget.tool_calls
            # Only the declaration is read here; restore_loaded checks loading itself.
            skills = [skill for raw in bindings
                      if (skill := configured(raw.get("key"))) is not None
                      and skill.digest == raw.get("digest")]
            return skill_tool_allowance(budget.tool_calls, skills)

        def restore_loaded(state):
            restored = {}
            for raw in state["loaded"]:
                try:
                    binding = SkillBinding.model_validate(raw)
                except ValidationError:
                    raise DomainError("VERSION_CONFLICT", "原技能检查点缺少固定版本。") from None
                skill = catalog.load(binding.key, scope, ports.enabled)
                if skill.version != binding.version or skill.digest != binding.digest:
                    raise DomainError("VERSION_CONFLICT", "已加载技能内容或版本已变化。")
                if skill.key in restored:
                    raise DomainError("VERSION_CONFLICT", "原技能检查点身份重复。")
                restored[skill.key] = skill
            return restored

        def prepare(state):
            ports.current(scope)
            loaded = {}
            skills = []
            for name in (() if daily else preload):
                skill = catalog.load(name, scope, ports.enabled)
                loaded[name] = load_binding(skill)
                skills.append(skill)
            project_context = getattr(ports, "skill_context", None)
            context = {} if daily else project_context(scope, state["goal"], bindings=tuple(
                SkillBinding.model_validate(binding) for binding in loaded.values()
            )) if callable(project_context) else {"context": ports.context(scope, state["goal"])}
            envelope = {"goal": state["goal"], **context}
            row_schemas = {skill.key: rows for skill in skills
                           if (rows := extraction_declarations(skill))}
            if row_schemas:
                envelope["row_schemas"] = row_schemas
            messages = [{"role": "user", "content": json.dumps(envelope, ensure_ascii=False)},
                        *({"role": "user", "content": skill.content} for skill in skills)]
            for key in loaded:
                hook = registry.skill_hooks.get(key)
                if hook:
                    for instruction in hook.on_prepare_messages(scope, state["goal"]):
                        messages.append(server_message(
                            "server_instruction", "runtime_state", {"instruction": instruction},
                            legacy=instruction,
                        ))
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

        def model(state):
            ports.current(scope)
            loaded = restore_loaded(state)
            main = scope.isolation == "main"
            tools_out = state["tools_used"] >= tool_allowance(state["loaded"])
            if state["turns"] >= budget.model_turns or (tools_out and not main):
                return partial(state)
            # P122 (D477): the main graph's last turn is for answering. The model is told
            # so at the context tail; the tool definitions and the prefix do not change.
            # Calls it makes on this turn anyway are not run (user 2026-11-14): no turn
            # is left to use their results.
            spent = tools_out or state["turns"] == budget.model_turns - 1
            stalled = main and not spent and stalled_search(state)
            last = main and (spent or stalled)
            ports.emit(scope, {"type": "model_started", "turn": state["turns"] + 1})
            messages = hooks.hydrate(scope, state["messages"])
            # P180: what the person added while the run was working joins the context
            # tail before this turn. The ids travel in the state, so a repeated attempt
            # reads the same messages; a run with no further turn leaves them unread.
            read_steers = getattr(hooks, "steers", None)
            steered = list(state.get("steered") or [])
            fresh = read_steers(scope, steered) if main and not daily and callable(
                read_steers) else []
            if fresh:
                steered = [*steered, *(item["id"] for item in fresh)]
                ports.emit(scope, {"type": "steer_applied",
                                   "input_ids": [item["id"] for item in fresh]})
                messages = [
                    *messages,
                    *(server_message(
                        "human_answers", "requester",
                        {"during_run": True, "answers": {"message": item["text"]}},
                        legacy="用户在处理过程中补充：" + item["text"],
                    ) for item in fresh),
                    server_message("server_instruction", "runtime_state",
                                   {"instruction": STEERED}, legacy=STEERED),
                ]
            if last and not daily:
                final = FINAL_TURN_STALLED if stalled else FINAL_TURN
                messages = [*messages, server_message(
                    "server_instruction", "runtime_state", {"instruction": final},
                    legacy=final,
                )]
            tools_for_call = (
                [] if daily else disclosed(
                    loaded, state["loaded"], state.get("disclosed_order") or (),
                )
            )
            try:
                envelope = json.loads(state["messages"][0]["content"])
                work_state = envelope.get("context", {}).get("work_state", {})
                if work_state.get("context_incomplete"):
                    from .context_budget import required_items

                    missing = [item for item in required_items(
                        self.system, tools_for_call, messages,
                    ) if item["field"] in {
                        "work_state.root_goal", "work_state.current_goal", "work_state.constraints",
                        "work_state.exclusions", "work_state.focus_objects", "work_state.citations",
                    }]
                    stopped = partial(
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
                    stopped = partial(state, "context_incomplete：" + error.message)
                    stopped["output"].update(
                        unfinished=[],
                        result={"context_incomplete": True, "missing": missing,
                                "context_budget": error.detail.get("context_budget", {}),
                                "recovery": error.recovery,
                                "actions": state["tool_results"]},
                    )
                    return stopped
                if error.reason == "CONVERSATION_HISTORY_REVOKED":
                    return partial(
                        state,
                        "会话中引用的资料已无权读取或已撤回，本次处理已停止。请重新发起，小Pai会按当前权限重新整理。",
                    )
                if error.code != "RATE_LIMITED" and error.reason != "MODEL_REPLY_UNAVAILABLE":
                    raise
                stopped = partial(state, STOPPED.get(error.reason, error.message.rstrip("。"))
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
                stopped = partial(state, STALLED_STOP) if stalled else partial(state)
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

        def route(state):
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
                        server_message(
                            "human_answers", "requester", {"answers": answer},
                            legacy=json.dumps({"answers": answer}, ensure_ascii=False),
                        ),
                    ],
                    "output": {},
                }
            return {}

        def registered(name):
            # A name the model made up is that call's own error, returned to the model
            # by ``call_tool`` below; it never fails the rest of the batch (D479).
            try:
                return registry.get(name)
            except DomainError:
                return None

        def tools(state):
            ports.current(scope)
            loaded = None
            bindings = {b["key"]: b for b in state["loaded"]}
            model_skills = {b["key"]: b for b in state["model_skills"]}
            calls = [ToolCall.model_validate(c) for c in state["calls"]]
            # The skills loaded when the model made these calls set their allowance.
            allowance = tool_allowance(state["model_skills"])
            if len(calls) + state["tools_used"] > allowance:
                # D597: none of this batch runs, and each call is told so. A tool call
                # left without a result keeps the model guessing which calls ran, and
                # some OpenAI-compatible providers refuse such a request.
                refused = json.dumps(annotate_failure({"error": DomainError(
                    "MODEL_BUDGET_EXCEEDED", TOOLS_SPENT,
                    detail={"reason_key": "tool_allowance_spent"},
                ).payload()}, None, []), ensure_ascii=False)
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
                recover = getattr(ports, "recover", None)
                if registered.tier == "T0" and state["model_call_id"] and callable(recover):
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
                    loaded = restore_loaded(state)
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
                        bindings[skill.key] = load_binding(skill)
                    result = {"skill": skill.key, "version": skill.version,
                              "content": skill.content}
                    if rows := extraction_declarations(skill):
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
                ports.emit(scope, {"type": "tool_started", "tool": spec.name, "call_id": call.id})
                if spec.kind != "write":
                    if state["model_call_id"]:
                        read = ports.prepare_subtask if spec.subtask else ports.read
                        result = read(
                            scope, spec, call.arguments, intent,
                            source=ReadSource(
                                model_call_id=UUID(state["model_call_id"]), response_index=index,
                            ),
                        )
                    else:
                        # Pure graph harnesses may have no persistent model row.
                        # BoundHost refuses this path; it never creates trusted reads.
                        result = ports.read(scope, spec, call.arguments, intent)
                elif spec.tier in {"T1", "T2-prepare-only"}:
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
                        result = ports.prepare(scope, spec, call.arguments, intent, source=source)
                    else:
                        result = ports.prepare(scope, spec, call.arguments, intent)
                else:
                    skill = next(
                        (
                            s
                            for s in sources if ports.qualified(scope, s, spec.name)
                        ),
                        None,
                    )
                    if skill is None:
                        result = ports.prepare(scope, spec, call.arguments, intent)
                    else:
                        if not state["model_call_id"]:
                            raise DomainError("SOURCE_UNAVAILABLE", "T0 缺少实际模型调用账本。")
                        source = WriteSource(
                            skill=SkillBinding.model_validate(model_skills[skill.key]),
                            model_call_id=UUID(state["model_call_id"]), response_index=index,
                        )
                        try:
                            result = ports.write(scope, spec, call.arguments, intent, source=source)
                        except DomainError as error:
                            if (error.code != "CONFIRMATION_REQUIRED"
                                or not spec.fallback_to_prepare_on_confirmation
                                or error.detail.get("allow_prepare_fallback") is not True):
                                raise
                            result = ports.prepare(scope, spec, call.arguments, intent)
                        else:
                            result = ports.receipt(scope, result)
                ports.current(scope)
                if not isinstance(result, DeferredRead):
                    ports.emit(
                        scope, {"type": "tool_finished", "tool": spec.name, "call_id": call.id}
                    )
                return result

            # Authorization always happens in each worker before its fresh query.
            parallel, serial = [], []
            for index, call in enumerate(calls):
                spec = registered(call.name)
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
                        spec = registered(call.name)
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
            return finish_batch(state, calls, answers, bindings, registered)

        def collect_subtasks(state):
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
            return {**finish_batch(state, calls, answers, bindings, registered),
                    "pending_subtasks": [], "batch_answers": {}}

        def finish_batch(state, calls, answers, bindings, registered):
            # Each failure says what to do next, and stops a repeated one (D246).
            history = list(state["tool_results"])
            for call in calls:
                answers[call.id] = annotate_failure(
                    answers[call.id], call.name, history, classifier=registry.error_classifier
                )
                history.append({"tool": call.name, "value": answers[call.id]})
            pending = list(state.get("pending_resolutions", []))
            for call in calls:
                value = answers[call.id]
                spec = registered(call.name)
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
            specs = {call.id: registered(call.name) for call in calls}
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
            from .context_runtime import idle_progress, progress_message, retrieval_progress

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
            progress = progress_message(
                messages=messages, goal=state["goal"], turn=state["turns"],
                tools_used=state["tools_used"] + len(calls),
                model_limit=budget.model_turns, tool_limit=tool_allowance(state["model_skills"]),
                zero_gain_rounds=retrieval.get("zero_gain_rounds", 0) if native else 0,
                token_remaining=tokens(scope) if state["turns"] >= 4 and callable(tokens) else None,
            )
            if progress:
                messages.append(progress)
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
                messages.append(server_message("server_instruction", "runtime_state",
                                               {"instruction": instruction}, legacy=instruction))
            elif text_first and any(
                isinstance(answers[c.id], dict) and "error" in answers[c.id] for c in calls
            ):
                instruction = "读取失败的查询没有返回命中数，回答时请如实说明未查到的范围。"
                messages.append(server_message("server_instruction", "runtime_state",
                                               {"instruction": instruction}, legacy=instruction))
            return {
                "messages": messages,
                "loaded": list(bindings.values()),
                "calls": [],
                "tool_results": [
                    *state["tool_results"],
                    *[
                        hooks.pack(scope, {
                            "tool": c.name,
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

        def await_resolution(state):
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
                "messages": [*state["messages"], server_message(
                    trusted.kind, "server", envelope,
                    legacy=json.dumps(envelope, ensure_ascii=False),
                )],
                "tool_results": [*state["tool_results"], {
                    "tool": selected["tool"], "tier": "T1", "taint": "trusted",
                    "value": {"state": verifier.result_state, **envelope},
                }],
            }

        def verify(state):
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
                result = ports.verify(scope, result, actual)
                if scope.isolation == "main":
                    from .read_failures import attach as attach_read_failures

                    # D479: a read whose source never answered cannot back "completed".
                    result = attach_read_failures(result, actual)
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
                issues = [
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

        def finalize(state):
            ports.current(scope)
            ports.finish(scope, hooks.final(scope, state["output"]))
            ports.emit(scope, {"type": "finished", "status": state["output"]["status"]})
            return {}

        return {
            "prepare_context": prepare,
            "model": model,
            "route": route,
            "tools": tools,
            "collect_subtasks": collect_subtasks,
            "await_resolution": await_resolution,
            "verify": verify,
            "finalize": finalize,
        }
