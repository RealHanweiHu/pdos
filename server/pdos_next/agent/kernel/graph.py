"""The sole 小Pai graph. Domain and provider ports remain server bound on every node.

This module holds the host ports, the checkpointed state and the kernel. The node
bodies live in .nodes_turn (context, model, questions, verification) and
.nodes_tools (tool batches, isolated subtasks, confirmations); ``nodes`` binds
them to one run.
"""

from dataclasses import dataclass
from functools import partial
from typing import Protocol, TypedDict
from uuid import UUID

from pdos_next.errors import DomainError

from . import nodes_tools, nodes_turn
from .bindings import (
    DeferredRead,
    PendingResolution,
    ReadSource,
    VerifiedResolution,
    WriteSource,
)
from .nodes_turn import (
    FINAL_TURN,
    FINAL_TURN_STALLED,
    SKILL_TOOL_CEILING,
    STALL_ROUNDS,
    STALLED_STOP,
    STEERED,
    STOPPED,
    TOOLS_SPENT,
    UNVERIFIED,
    RunBinding,
    kept_summary,
    skill_tool_allowance,
    stalled_search,
    without_questions,
)
from .pipeline import HandlerSpec, HookPipeline
from .prompts import PromptCatalog, history_contract
from .registry import ToolRegistry
from .skills import SkillCatalog
from .types import ModelTurn, RunScope, WireAgentOutput, reply_channels

# Names other modules and tests import from here.
__all__ = [
    "FINAL_TURN", "FINAL_TURN_STALLED", "SKILL_TOOL_CEILING", "STALL_ROUNDS", "STALLED_STOP",
    "STEERED", "STOPPED", "TOOLS_SPENT", "UNVERIFIED", "AgentKernel", "Budget", "EventPorts",
    "GraphState", "HandlerSpec", "HookPipeline", "HostPorts", "ReadPorts", "VerifiedResolution",
    "WritePorts", "kept_summary", "skill_tool_allowance", "stalled_search", "without_questions",
]


class ReadPorts(Protocol):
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


class WritePorts(Protocol):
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


class EventPorts(Protocol):
    def verify(self, scope: RunScope, result: dict, tool_results: list[dict]) -> dict: ...
    def emit(self, scope: RunScope, event: dict) -> UUID: ...
    def finish(self, scope: RunScope, result: dict) -> None: ...


class HostPorts(ReadPorts, WritePorts, EventPorts, Protocol):
    """Combined server-bound port contract (D782: retained intact over Read/Write/Event)."""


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

    def nodes(self, scope: RunScope, *, preload=(), hooks, pipeline=None):
        """The node bodies bound to one run, by graph node name."""
        run = RunBinding(self, scope, preload=preload, hooks=hooks, pipeline=pipeline)
        return {
            "prepare_context": partial(nodes_turn.prepare, run),
            "model": partial(nodes_turn.model, run),
            "route": partial(nodes_turn.route, run),
            "tools": partial(nodes_tools.tools, run),
            "collect_subtasks": partial(nodes_tools.collect_subtasks, run),
            "await_resolution": partial(nodes_tools.await_resolution, run),
            "verify": partial(nodes_turn.verify, run),
            "finalize": partial(nodes_turn.finalize, run),
        }
