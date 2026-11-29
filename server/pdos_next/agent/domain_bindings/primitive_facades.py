"""D792 (P219): Always-on primitive facades delegating per-kind to registered read specs.

``workspace.inspect`` and ``workspace.search`` shrink the Layer-0 tool surface to <=10
primitives while preserving every underlying tool's ``scope_requires``, ``max_result_tokens``,
``taint``, ``allowed_scope_echo_fields``, ``read_restores``, and ``conversation_acl`` closure.
Underlying read tools remain registered in ToolRegistry until P195 A/B passes.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from pdos_next.agent.kernel.registry import ToolSpec
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

# Concise model-facing kind -> registered read tool name.
INSPECT_KINDS: dict[str, str] = {
    # Personal / global reads (scope_requires = ())
    "my_work": "my_work.read",
    "categories": "category.list",
    "conversation_history": "conversation.history",
    "assistant_citations": "assistant.citations.read",
    "assistant_materials": "assistant.materials.read",
    # Category-bound reads (scope_requires = ("category_id",))
    "category": "category.read",
    "category_knowledge": "category.knowledge.list",
    "category_parameters": "category.parameters.list",
    "category_competitors": "category.competitors.list",
    "proposal": "proposal.read",
    "proposal_items": "proposal.items.read",
    "product_baseline": "product.baseline.read",
    "platform": "platform.read",
    "analysis_bom_compare": "analysis.bom.compare",
    "analysis_readings_stats": "analysis.readings.stats",
    # Project-bound reads (scope_requires = ("category_id", "product_id", "project_id"))
    "project_team": "project.team.read",
    "work_plan": "work.plan.read",
    "work_specification": "work.specification.read",
    "work_task": "work.task.read",
    "work_commitment": "work.commitment.read",
    "work_external_wait": "work.external_wait.read",
    "supply_commitment": "supply.commitment.read",
    "build": "build.read",
    "build_lot": "build.lot.read",
    "build_sample": "build.sample.read",
    "test_run": "test.run.read",
    "quality_issue": "quality.issue.read",
}

SEARCH_KINDS: dict[str, str] = {
    "evidence": "evidence.search",
    "memory": "memory.search",
    "enterprise": "assistant.search",
    "web": "research.search",
}

FACADE_TARGETS: dict[str, dict[str, str]] = {
    "workspace.inspect": INSPECT_KINDS,
    "workspace.search": SEARCH_KINDS,
}

FACADE_SUPERSEDED: frozenset[str] = frozenset(INSPECT_KINDS.values()) | frozenset(
    SEARCH_KINDS.values()
)


class InspectFacadeInput(StrictModel):
    kind: str = Field(min_length=1, max_length=64, description="要查看的对象或视图类别")
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="按类别传递的筛选、分页或对象参数（如 id/cursor/limit/before/view）",
    )


class SearchFacadeInput(StrictModel):
    kind: str = Field(
        min_length=1,
        max_length=32,
        description="检索源：enterprise(企业资料)/evidence(证据)/memory(历史记忆)/web(公开网页)",
    )
    query: str = Field(min_length=1, max_length=1000, description="检索词")
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="可选检索参数（如 source_types/limit/cursor/region）",
    )


def available_kinds(registry, facade_name: str, scope=None) -> tuple[str, ...]:
    """Return only the facade kinds whose underlying target spec is available in ``scope``."""
    mapping = FACADE_TARGETS[facade_name]
    return tuple(
        kind
        for kind, target_name in mapping.items()
        if registry.get(target_name).available_in(scope)
    )


def _inspect_definition(registry, scope=None) -> dict:
    kinds = list(available_kinds(registry, "workspace.inspect", scope))
    return {
        "name": "workspace.inspect",
        "description": (
            "按类别只读查看当前权限范围内的工作区对象、列表、历史或只读分析。"
            "kind 仅包含本次运行可读的类别；具体筛选/分页参数放 params。"
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind"],
            "properties": {
                "kind": {"type": "string", "enum": kinds, "description": "要读取的对象类别"},
                "params": {
                    "type": "object",
                    "description": "对应类别的查询/分页/定位参数",
                },
            },
        },
    }


def _search_definition(registry, scope=None) -> dict:
    kinds = list(available_kinds(registry, "workspace.search", scope))
    return {
        "name": "workspace.search",
        "description": (
            "按来源检索企业资料(enterprise)、已登记证据(evidence)、"
            "历史记忆(memory)或公开网页线索(web)。"
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind", "query"],
            "properties": {
                "kind": {"type": "string", "enum": kinds, "description": "检索来源类别"},
                "query": {"type": "string", "minLength": 1, "description": "检索词"},
                "params": {
                    "type": "object",
                    "description": "可选过滤或分页参数（如 source_types/limit/cursor）",
                },
            },
        },
    }


def facade_specs(registry) -> tuple[ToolSpec, ToolSpec]:
    """Build the two Layer-0 facade ToolSpecs backed by the already-registered read specs."""
    inspect_spec = ToolSpec(
        "workspace.inspect",
        _inspect_definition(registry)["description"],
        _inspect_definition(registry)["parameters"],
        {"type": "object"},
        "read",
        "READ",
        taint="external",
        parallel_safe=False,
        exposure="always",
        facade_only=True,
        scope_definition=lambda scope, reg=registry: _inspect_definition(reg, scope),
    )
    search_spec = ToolSpec(
        "workspace.search",
        _search_definition(registry)["description"],
        _search_definition(registry)["parameters"],
        {"type": "object"},
        "read",
        "READ",
        taint="external",
        parallel_safe=False,
        exposure="always",
        facade_only=True,
        scope_definition=lambda scope, reg=registry: _search_definition(reg, scope),
    )
    return inspect_spec, search_spec


def unwrap_facade_request(name: str, arguments: Mapping) -> tuple[str, dict]:
    """Resolve a D792 facade request to ``(target_tool_name, inner_args)``.

    Non-facade calls are returned unchanged. Raises ``DomainError`` on invalid
    facade arguments or unknown ``kind``.
    """
    if name not in FACADE_TARGETS:
        return name, dict(arguments)
    if name == "workspace.inspect":
        parsed = tool_arguments(InspectFacadeInput, arguments)
        kind = parsed.kind
        inner = dict(parsed.params)
    else:
        parsed = tool_arguments(SearchFacadeInput, arguments)
        kind = parsed.kind
        inner = dict(parsed.params)
        if "query" in inner and inner["query"] != parsed.query:
            raise DomainError("VALIDATION_FAILED", "params.query 与顶层 query 冲突。")
        inner["query"] = parsed.query

    target_name = FACADE_TARGETS[name].get(kind)
    if target_name is None:
        raise DomainError(
            "VALIDATION_FAILED",
            f"{name} 不支持类别 {kind}。",
            detail={"reason_key": "unknown_facade_kind", "kind": kind},
        )
    return target_name, inner


def canonical_tool_name(name: str, arguments: Mapping) -> str:
    """Best-effort canonical tool name for in-memory tracking (never raises)."""
    if name not in FACADE_TARGETS or not isinstance(arguments, Mapping):
        return name
    kind = arguments.get("kind")
    if isinstance(kind, str):
        target = FACADE_TARGETS[name].get(kind)
        if target is not None:
            return target
    return name


def facade_tools_for(targets) -> frozenset[str]:
    """Return facade tool names capable of dispatching to any tool in ``targets``."""
    wanted = set(targets)
    return frozenset(
        facade_name
        for facade_name, mapping in FACADE_TARGETS.items()
        if wanted.intersection(mapping.values())
    )


def resolve_call_target(session, call) -> tuple[str, dict | None]:
    """Resolve a persisted ``AgentToolCall`` to its canonical ``(tool_name, inner_args)``.

    For non-facade calls, returns ``(call.tool, None)``. For D792 facade calls,
    verifies the sealed model response at ``binding.response_index`` and unwraps
    the facade arguments to ``(target_tool_name, inner_args)``.
    """
    if call.tool not in FACADE_TARGETS:
        return call.tool, None
    from uuid import UUID

    from pdos_next.agent.session.models import AgentToolCall
    from pdos_next.core.service import digest

    binding = call.execution_binding or {}
    model_id = binding.get("model_call_id")
    index = binding.get("response_index")
    if model_id is None or type(index) is not int:
        raise DomainError("FORBIDDEN_SCOPE", "门面读取缺少真实模型调用绑定。")
    model = session.get(AgentToolCall, UUID(str(model_id)))
    calls = model.result.get("calls") if model and isinstance(model.result, dict) else None
    if not isinstance(calls, list) or not 0 <= index < len(calls):
        raise DomainError("FORBIDDEN_SCOPE", "门面读取的模型位置无效。")
    request = calls[index]
    if (
        not isinstance(request, dict)
        or request.get("name") != call.tool
        or not isinstance(request.get("arguments"), dict)
        or call.input_digest != digest([call.tool, request["arguments"]])
    ):
        raise DomainError("FORBIDDEN_SCOPE", "门面读取参数与模型原调用不一致。")
    return unwrap_facade_request(call.tool, request["arguments"])


def resolve_facade_call(
    registry,
    scope,
    facade_name: str,
    arguments: Mapping,
    *,
    loaded=None,
    enabled=None,
) -> tuple[ToolSpec, dict]:
    """Validate facade input and authorize the underlying read spec with full boundaries."""
    if facade_name not in FACADE_TARGETS:
        raise DomainError("FORBIDDEN_SCOPE", "未登记的门面原语。")
    target_name, inner = unwrap_facade_request(facade_name, arguments)
    target_spec = registry.authorize(
        scope,
        target_name,
        inner,
        loaded or {},
        enabled or (lambda *_: True),
    )
    return target_spec, inner
