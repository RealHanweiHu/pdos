"""D788 (P219): Unified WorkingState merging S5 work_state, server_progress, and plan_steps.

One pure deterministic source of truth drives both:
- the bounded ``server_progress`` tail message injected into the model context;
- the safe, content-free ``working_state`` projection surfaced to the frontend process tree.

Zero business names or domain imports; every step status is derived from observed tool
executions and pending server resolutions rather than model prose.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from .context_budget import estimate_tokens

StepStatus = Literal["pending", "in_progress", "done", "failed"]
MAX_PLAN_STEPS = 12
TAIL_TOKEN_LIMIT = 300
SAFE_STEP_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}\Z")


def _encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _prefix(text: Any, limit: int) -> str:
    """Exact prefix, never a paraphrase; original stays at context_ref."""
    if not isinstance(text, str):
        return ""
    while estimate_tokens(_encoded(text)) > limit:
        text = text[: max(0, len(text) - max(1, len(text) // 8))]
    return text


@dataclass(frozen=True)
class PlanStep:
    step_id: str
    tool: str
    status: StepStatus
    turn: int

    def to_public(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "tool": self.tool,
            "status": self.status,
            "turn": self.turn,
        }


@dataclass(frozen=True)
class WorkingState:
    """Single source of truth for S5 carried state + runtime progress + execution plan steps."""

    version: int
    work_state_revision: int | None
    context_ref: str | None
    goal: str
    turn: int
    tools_used: int
    remaining_budget: dict[str, int | None]
    carried_unfinished: tuple[str, ...] = ()
    zero_gain_rounds: int = 0
    plan_steps: tuple[PlanStep, ...] = field(default_factory=tuple)

    def to_tail_message(self) -> dict[str, Any]:
        """Serialize to the bounded <=300 token ``server_progress`` tail message."""
        quotes = [_prefix(item, 20) for item in self.carried_unfinished[:2]]
        body: dict[str, Any] = {
            "type": "server_progress",
            "source": "runtime_state",
            "data_only": True,
            "working_state_version": self.version,
            "context_ref": self.context_ref,
            "turn": self.turn,
            "remaining_goal_quote": _prefix(self.goal, 45),
            "goal_quote_truncated": _prefix(self.goal, 45) != self.goal,
            "carried_unfinished_quotes": quotes,
            "carried_unfinished_count": len(self.carried_unfinished),
            "unfinished": "本轮结果尚待最终结构与依据核对",
            "remaining_budget": dict(self.remaining_budget),
        }
        if self.plan_steps:
            body["plan_steps"] = [
                {"tool": s.tool, "status": s.status}
                for s in self.plan_steps[-6:]
            ]
        if self.zero_gain_rounds >= 2:
            body["retrieval_hint"] = (
                f"连续 {self.zero_gain_rounds} 轮检索没有新增来源。"
                "若当前范围未找到记录，请说明查找范围并收尾。"
            )
        while estimate_tokens(_encoded(body)) > TAIL_TOKEN_LIMIT and body.get("plan_steps"):
            body["plan_steps"].pop(0)
            if not body["plan_steps"]:
                body.pop("plan_steps", None)
        while (
            estimate_tokens(_encoded(body)) > TAIL_TOKEN_LIMIT
            and body["carried_unfinished_quotes"]
        ):
            body["carried_unfinished_quotes"].pop()
        if estimate_tokens(_encoded(body)) > TAIL_TOKEN_LIMIT:
            body["remaining_goal_quote"] = _prefix(self.goal, 10)
            body["goal_quote_truncated"] = body["remaining_goal_quote"] != self.goal
        return {"role": "user", "content": _encoded(body)}

    def to_process_projection(self) -> dict[str, Any]:
        """Content-free projection persisted in run events and rendered in the process tree."""
        return {
            "version": self.version,
            "work_state_revision": self.work_state_revision,
            "turn": self.turn,
            "tools_used": self.tools_used,
            "carried_unfinished_count": len(self.carried_unfinished),
            "remaining_budget": dict(self.remaining_budget),
            "plan_steps": [step.to_public() for step in self.plan_steps[-MAX_PLAN_STEPS:]],
        }


def derive_plan_steps(
    tool_results: list[dict],
    pending_resolutions: list[dict],
    *,
    turn: int,
) -> tuple[PlanStep, ...]:
    """Derive deterministic execution steps from observed tool results and pending waits."""
    steps: list[PlanStep] = []
    for idx, entry in enumerate(tool_results[-MAX_PLAN_STEPS:], start=1):
        tool = entry.get("tool")
        if not isinstance(tool, str) or not SAFE_STEP_ID.fullmatch(tool):
            continue
        val = entry.get("value")
        failed = isinstance(val, dict) and "error" in val
        status: StepStatus = "failed" if failed else "done"
        steps.append(PlanStep(step_id=f"step-{idx}", tool=tool, status=status, turn=turn))
    for idx, item in enumerate(pending_resolutions, start=1):
        tool = item.get("tool")
        if not isinstance(tool, str) or not SAFE_STEP_ID.fullmatch(tool):
            continue
        steps.append(PlanStep(step_id=f"wait-{idx}", tool=tool, status="pending", turn=turn))
    return tuple(steps[-MAX_PLAN_STEPS:])


def build_working_state(
    *,
    messages: list[dict],
    goal: str,
    turn: int,
    tools_used: int,
    model_limit: int,
    tool_limit: int,
    token_remaining: int | None = None,
    zero_gain_rounds: int = 0,
    tool_results: list[dict] = (),
    pending_resolutions: list[dict] = (),
) -> WorkingState:
    """Build the unified WorkingState from S5 envelope work_state + live runtime state."""
    try:
        envelope = json.loads(messages[0]["content"])
    except (IndexError, KeyError, TypeError, ValueError):
        envelope = {}
    work = envelope.get("context", {}).get("work_state", {})
    if not isinstance(work, dict):
        work = {}
    question = work.get("current_goal") or envelope.get("goal") or goal
    if not isinstance(question, str):
        question = goal
    raw_unfinished = work.get("unfinished", [])
    unfinished = tuple(
        item for item in (raw_unfinished if isinstance(raw_unfinished, list) else [])
        if isinstance(item, str)
    )
    rev = work.get("revision")
    revision = rev if type(rev) is int and rev >= 0 else None
    ctx_ref = envelope.get("context_ref")
    steps = derive_plan_steps(list(tool_results), list(pending_resolutions), turn=turn)
    return WorkingState(
        version=1,
        work_state_revision=revision,
        context_ref=ctx_ref if isinstance(ctx_ref, str) else None,
        goal=question,
        turn=turn,
        tools_used=tools_used,
        remaining_budget={
            "model_turns": max(0, model_limit - turn),
            "tool_calls": max(0, tool_limit - tools_used),
            "tokens": token_remaining,
        },
        carried_unfinished=unfinished,
        zero_gain_rounds=zero_gain_rounds,
        plan_steps=steps,
    )
