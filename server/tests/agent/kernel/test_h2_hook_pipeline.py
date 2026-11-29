"""D782 (P219): Tests for the ordered three-stage kernel hook pipeline and port splits."""

from uuid import uuid4

import pytest

from pdos_next.agent.kernel.graph import (
    AgentKernel,
    EventPorts,
    HandlerSpec,
    HookPipeline,
    HostPorts,
    ReadPorts,
    WritePorts,
)
from pdos_next.agent.kernel.pipeline import (
    AroundToolContext,
    BeforeFinishContext,
    BeforeModelContext,
    build_default_pipeline,
)
from pdos_next.agent.kernel.registry import ToolRegistry, ToolSpec
from pdos_next.agent.kernel.types import ModelTurn, RunScope, ToolCall


def test_handler_spec_enforces_stage_location():
    spec = HandlerSpec("pure_notice", "before_model", 10, "workflow", lambda ctx: ctx)
    assert spec.location == "workflow"
    with pytest.raises(ValueError, match="must run in 'workflow'"):
        HandlerSpec("bad_before", "before_model", 10, "activity", lambda ctx: ctx)
    with pytest.raises(ValueError, match="must run in 'activity'"):
        HandlerSpec("bad_tool", "around_tool", 10, "workflow", lambda ctx, nxt: nxt(ctx))
    with pytest.raises(ValueError, match="must run in 'activity'"):
        HandlerSpec("bad_finish", "before_finish", 10, "workflow", lambda ctx: ctx)


def test_pipeline_orders_and_wraps_around_tool_onion():
    trace = []

    def wrap_outer(ctx, nxt):
        trace.append("outer:in")
        res = nxt(ctx)
        trace.append("outer:out")
        return {**res, "outer": True}

    def wrap_inner(ctx, nxt):
        trace.append("inner:in")
        res = nxt(ctx)
        trace.append("inner:out")
        return {**res, "inner": True}

    pipeline = HookPipeline(
        [
            HandlerSpec("inner", "around_tool", 20, "activity", wrap_inner),
            HandlerSpec("outer", "around_tool", 10, "activity", wrap_outer),
        ]
    )
    assert [s.name for s in pipeline.specs("around_tool")] == ["outer", "inner"]

    ctx = AroundToolContext(
        scope=None, spec=None, call=None, index=0, intent="k", state={},
        loaded={}, model_skills={}, sources=[],
    )
    out = pipeline.run_around_tool(ctx, lambda _c: (trace.append("invoke"), {"ok": True})[1])
    assert trace == ["outer:in", "inner:in", "invoke", "inner:out", "outer:out"]
    assert out == {"ok": True, "inner": True, "outer": True}


def test_pipeline_rejects_duplicate_names_and_runs_before_model_and_finish_in_order():
    order = []
    pipeline = HookPipeline(
        [
            HandlerSpec("b", "before_model", 20, "workflow", lambda c: (order.append("b"), c)[1]),
            HandlerSpec("a", "before_model", 10, "workflow", lambda c: (order.append("a"), c)[1]),
            HandlerSpec(
                "f2", "before_finish", 20, "activity", lambda c: (order.append("f2"), c)[1]
            ),
            HandlerSpec(
                "f1", "before_finish", 5, "activity", lambda c: (order.append("f1"), c)[1]
            ),
        ]
    )
    with pytest.raises(ValueError, match="Duplicate pipeline handler"):
        pipeline.register(HandlerSpec("a", "before_model", 30, "workflow", lambda c: c))

    bm = BeforeModelContext(
        phase="turn", scope=None, goal="g", state={}, loaded={}, messages=[],
        server_message=lambda *a, **kw: {},
    )
    pipeline.run_before_model(bm)
    bf = BeforeFinishContext(phase="verify", scope=None, state={}, output={})
    pipeline.run_before_finish(bf)
    assert order == ["a", "b", "f1", "f2"]


def test_host_ports_protocol_splits_retained():
    # D782: HostPorts remains the combined protocol over ReadPorts / WritePorts / EventPorts.
    assert ReadPorts in HostPorts.__mro__
    assert WritePorts in HostPorts.__mro__
    assert EventPorts in HostPorts.__mro__


def test_registry_extra_pipeline_handler_runs_inside_kernel_nodes():
    seen = []

    def audit_tool(ctx, nxt):
        seen.append(("around", ctx.spec.name))
        return nxt(ctx)

    def note_before_model(ctx):
        if ctx.phase == "turn":
            seen.append(("before_model", ctx.goal))
        return ctx

    def note_before_finish(ctx):
        seen.append(("before_finish", ctx.phase))
        return ctx

    read_spec = ToolSpec(
        "demo.read", "read", {"type": "object"}, {"type": "object"}, "read", "READ",
        exposure="always",
    )
    registry = ToolRegistry(
        [read_spec],
        pipeline_handlers=(
            HandlerSpec("custom_before", "before_model", 50, "workflow", note_before_model),
            HandlerSpec("custom_around", "around_tool", 15, "activity", audit_tool),
            HandlerSpec("custom_finish", "before_finish", 25, "activity", note_before_finish),
        ),
    )

    class StubPorts:
        def __init__(self):
            self.turn = 0
            self.events = []

        def current(self, scope):
            return None

        def context(self, scope, goal):
            return {}

        def enabled(self, scope, skill):
            return True

        def qualified(self, scope, skill, op):
            return False

        def model(self, scope, **kwargs):
            self.turn += 1
            if self.turn == 1:
                return ModelTurn(
                    text="",
                    calls=[ToolCall(id="c1", name="demo.read", arguments={})],
                )
            return ModelTurn(
                text="ok",
                structured={"status": "completed", "summary": "done", "result": {}},
            )

        def read(self, scope, spec, arguments, intent_key, *, source=None):
            return {"items": [1]}

        def verify(self, scope, result, tool_results):
            return result

        def emit(self, scope, event):
            self.events.append(event)
            return uuid4()

        def finish(self, scope, result):
            return None

    class StubHooks:
        def hydrate(self, scope, messages):
            return messages

        def dehydrate(self, scope, messages):
            return messages

        def pack(self, scope, entry):
            return entry

        def unpack(self, scope, entries):
            return entries

        def final(self, scope, output):
            return output

    scope = RunScope(
        tenant_id=uuid4(), requester_id=uuid4(), writer_id=uuid4(),
        run_id=uuid4(), session_id=uuid4(), category_id=None, trigger="conversation",
    )
    kernel = AgentKernel(StubPorts(), registry)
    nodes = kernel.nodes(scope, hooks=StubHooks())
    state = {"goal": "check pipeline"}
    state.update(nodes["prepare_context"](state))
    state.update(nodes["model"](state))
    state.update(nodes["tools"](state))
    state.update(nodes["model"](state))
    state.update(nodes["verify"](state))
    nodes["finalize"](state)

    assert ("before_model", "check pipeline") in seen
    assert ("around", "demo.read") in seen
    assert ("before_finish", "verify") in seen
    assert ("before_finish", "finalize") in seen

    default = build_default_pipeline(registry, StubHooks())
    assert [s.name for s in default.specs("before_model")] == [
        "skill_prepare_messages", "steer_notices", "final_turn_notice", "custom_before",
    ]
