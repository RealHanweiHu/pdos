"""D782 (P219): Ordered three-stage runtime hook pipeline for the 小Pai kernel.

Consolidates runtime hooks and skill hooks into three explicit insertion points:
- ``before_model``: pure computation only (safe for Workflow determinism).
- ``around_tool``: Activity-side middleware wrapping tool execution, dry-run checks,
  telemetry, and result packaging.
- ``before_finish``: Activity-side completion checks, deterministic finish, and final
  output unpacking.

``HostPorts`` remain untouched as the domain boundary; this module holds zero domain
imports, table names, or skill names.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

Stage = Literal["before_model", "around_tool", "before_finish"]
Location = Literal["workflow", "activity"]

STAGE_LOCATION: dict[Stage, Location] = {
    "before_model": "workflow",
    "around_tool": "activity",
    "before_finish": "activity",
}


@dataclass(frozen=True)
class HandlerSpec:
    """Declarative handler entry in the ordered kernel hook pipeline."""

    name: str
    stage: Stage
    order: int
    location: Location
    handler: Callable[..., Any]

    def __post_init__(self) -> None:
        expected = STAGE_LOCATION.get(self.stage)
        if expected is None:
            raise ValueError(f"Unknown pipeline stage: {self.stage!r}")
        if self.location != expected:
            raise ValueError(
                f"Stage {self.stage!r} must run in {expected!r}, got {self.location!r}"
            )
        if not self.name or not self.name.strip():
            raise ValueError("Handler name must be non-empty")


@dataclass
class BeforeModelContext:
    """Pure context transformed by ``before_model`` handlers before a model turn."""

    phase: Literal["prepare", "turn"]
    scope: Any
    goal: str
    state: dict
    loaded: dict
    messages: list[dict]
    server_message: Callable[..., dict]
    steered_messages: list[dict] = field(default_factory=list)
    # The run's prompt version, for version-bound message types (D740 ④).
    prompt_version: str | None = None
    is_last_turn: bool = False
    is_stalled: bool = False
    daily: bool = False
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass
class AroundToolContext:
    """Activity-side context passed through ``around_tool`` handlers."""

    scope: Any
    spec: Any
    call: Any
    index: int
    intent: str
    state: dict
    loaded: dict
    model_skills: dict
    sources: list[Any]
    forced_candidate: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class BeforeFinishContext:
    """Activity-side context passed through ``before_finish`` handlers."""

    phase: Literal["deterministic", "verify", "finalize"]
    scope: Any
    state: dict
    output: dict
    tool_results: list[dict] = field(default_factory=list)
    loaded: dict = field(default_factory=dict)
    deterministic_result: dict | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class HookPipeline:
    """Ordered three-stage runtime hook pipeline (before_model / around_tool / before_finish)."""

    def __init__(self, handlers: Iterable[HandlerSpec] = ()) -> None:
        self._stages: dict[Stage, list[HandlerSpec]] = {
            "before_model": [],
            "around_tool": [],
            "before_finish": [],
        }
        for spec in handlers:
            self.register(spec)

    def register(self, spec: HandlerSpec) -> "HookPipeline":
        bucket = self._stages[spec.stage]
        if any(existing.name == spec.name for existing in bucket):
            raise ValueError(f"Duplicate pipeline handler {spec.name!r} in stage {spec.stage!r}")
        bucket.append(spec)
        bucket.sort(key=lambda item: (item.order, item.name))
        return self

    def specs(self, stage: Stage | None = None) -> tuple[HandlerSpec, ...]:
        if stage is not None:
            return tuple(self._stages[stage])
        return (
            *self._stages["before_model"],
            *self._stages["around_tool"],
            *self._stages["before_finish"],
        )

    def run_before_model(self, ctx: BeforeModelContext) -> BeforeModelContext:
        current = ctx
        for spec in self._stages["before_model"]:
            updated = spec.handler(current)
            if updated is not None:
                current = updated
        return current

    def run_around_tool(
        self,
        ctx: AroundToolContext,
        invoke: Callable[[AroundToolContext], Any],
    ) -> Any:
        chain: Callable[[AroundToolContext], Any] = invoke
        for spec in reversed(self._stages["around_tool"]):
            nxt = chain
            handler = spec.handler

            def wrapped(c: AroundToolContext, _h=handler, _n=nxt) -> Any:
                return _h(c, _n)

            chain = wrapped
        return chain(ctx)

    def run_before_finish(self, ctx: BeforeFinishContext) -> BeforeFinishContext:
        current = ctx
        for spec in self._stages["before_finish"]:
            updated = spec.handler(current)
            if updated is not None:
                current = updated
        return current


def build_default_pipeline(
    registry,
    hooks,
    *,
    ports=None,
    catalog=None,
    final_turn_notice: str = "",
    stalled_notice: str = "",
    steered_notice: str = "",
) -> HookPipeline:
    """Assemble the canonical ordered pipeline from registry skill hooks, host ports, and hooks."""
    from .bindings import DeferredRead

    def _skill_prepare_messages(ctx: BeforeModelContext) -> BeforeModelContext:
        if ctx.phase != "prepare":
            return ctx
        for key in ctx.loaded:
            hook = registry.skill_hooks.get(key)
            if hook:
                for instruction in hook.on_prepare_messages(ctx.scope, ctx.goal):
                    ctx.messages.append(
                        ctx.server_message(
                            "server_instruction",
                            "runtime_state",
                            {"instruction": instruction},
                            legacy=instruction,
                        )
                    )
        return ctx

    def _steer_notices(ctx: BeforeModelContext) -> BeforeModelContext:
        if ctx.phase != "turn" or not ctx.steered_messages or ctx.daily:
            return ctx
        from .prompts import capabilities

        own_type = capabilities(ctx.prompt_version).during_run_message
        ctx.messages = [
            *ctx.messages,
            *(
                ctx.server_message(
                    "during_run_message",
                    "requester",
                    {"message": item["text"]},
                    legacy="用户在处理过程中补充：" + item["text"],
                )
                if own_type
                else ctx.server_message(
                    "human_answers",
                    "requester",
                    {"during_run": True, "answers": {"message": item["text"]}},
                    legacy="用户在处理过程中补充：" + item["text"],
                )
                for item in ctx.steered_messages
            ),
            ctx.server_message(
                "server_instruction",
                "runtime_state",
                {"instruction": steered_notice},
                legacy=steered_notice,
            ),
        ]
        return ctx

    def _final_turn_notice(ctx: BeforeModelContext) -> BeforeModelContext:
        if ctx.phase != "turn" or not ctx.is_last_turn or ctx.daily:
            return ctx
        final = stalled_notice if ctx.is_stalled else final_turn_notice
        ctx.messages = [
            *ctx.messages,
            ctx.server_message(
                "server_instruction",
                "runtime_state",
                {"instruction": final},
                legacy=final,
            ),
        ]
        return ctx

    def _tool_telemetry(ctx: AroundToolContext, invoke: Callable[[AroundToolContext], Any]) -> Any:
        facade_kind = None
        if getattr(ctx.spec, "facade_only", False) and isinstance(ctx.call.arguments, dict):
            raw_kind = ctx.call.arguments.get("kind")
            if (
                isinstance(raw_kind, str)
                and 1 <= len(raw_kind) <= 40
                and all(ch.isascii() and (ch.islower() or ch.isdigit() or ch == "_")
                        for ch in raw_kind)
            ):
                facade_kind = raw_kind
        extra = {"facade_kind": facade_kind} if facade_kind else {}
        if ports is not None:
            ports.emit(
                ctx.scope,
                {"type": "tool_started", "tool": ctx.spec.name, "call_id": ctx.call.id, **extra},
            )
        result = invoke(ctx)
        if ports is not None:
            ports.current(ctx.scope)
            if not isinstance(result, DeferredRead):
                ports.emit(
                    ctx.scope,
                    {
                        "type": "tool_finished",
                        "tool": ctx.spec.name,
                        "call_id": ctx.call.id,
                        **extra,
                    },
                )
        return result

    def _deterministic_finish(ctx: BeforeFinishContext) -> BeforeFinishContext:
        if ctx.phase != "deterministic":
            return ctx
        finish_fn = getattr(catalog, "deterministic_finish", None)
        if callable(finish_fn):
            ctx.deterministic_result = finish_fn(
                ctx.loaded,
                ctx.state["turns"],
                ctx.state["goal"],
                hooks.unpack(ctx.scope, ctx.state["tool_results"]),
                ctx.scope,
            )
        return ctx

    def _host_verify(ctx: BeforeFinishContext) -> BeforeFinishContext:
        if ctx.phase != "verify":
            return ctx
        if ports is not None:
            ctx.output = ports.verify(ctx.scope, ctx.output, ctx.tool_results)
        if ctx.scope.isolation == "main":
            from .read_failures import attach as attach_read_failures

            ctx.output = attach_read_failures(ctx.output, ctx.tool_results)
        return ctx

    def _final_unpack(ctx: BeforeFinishContext) -> BeforeFinishContext:
        if ctx.phase != "finalize":
            return ctx
        ctx.output = hooks.final(ctx.scope, ctx.output)
        return ctx

    pipeline = HookPipeline(
        (
            HandlerSpec(
                "skill_prepare_messages", "before_model", 10, "workflow", _skill_prepare_messages
            ),
            HandlerSpec("steer_notices", "before_model", 20, "workflow", _steer_notices),
            HandlerSpec("final_turn_notice", "before_model", 30, "workflow", _final_turn_notice),
            HandlerSpec("tool_telemetry", "around_tool", 30, "activity", _tool_telemetry),
            HandlerSpec(
                "deterministic_finish", "before_finish", 10, "activity", _deterministic_finish
            ),
            HandlerSpec("host_verify", "before_finish", 30, "activity", _host_verify),
            HandlerSpec("final_unpack", "before_finish", 40, "activity", _final_unpack),
        )
    )
    for extra in getattr(registry, "pipeline_handlers", ()):
        pipeline.register(extra)
    return pipeline
