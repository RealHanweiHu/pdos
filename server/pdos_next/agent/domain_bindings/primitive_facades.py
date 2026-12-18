"""D792 (P219): Always-on primitive facades delegating per-kind to registered read specs.

``workspace.inspect`` and ``workspace.search`` shrink the Layer-0 tool surface to <=10
primitives while preserving every underlying tool's ``scope_requires``, ``max_result_tokens``,
``taint``, ``allowed_scope_echo_fields``, ``read_restores``, and ``conversation_acl`` closure.
Underlying read tools remain registered in ToolRegistry until P195 A/B passes.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from pdos_next.agent.enterprise_search.schemas import SOURCE_TYPES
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
    "analysis_cpk_compute": "analysis.cpk.compute",
    "analysis_tolerance_stackup": "analysis.tolerance.stackup",
    "analysis_what_if_simulate": "analysis.what_if.simulate",
    # Project-bound reads (scope_requires = ("category_id", "product_id", "project_id"))
    "project_status": "project.status.read",
    "project_tooling_progress": "project.tooling_progress.read",
    "project_changes": "project.changes.read",
    "project_cost": "project.cost.read",
    "project_team": "project.team.read",
    "work_plan": "work.plan.read",
    "work_specification": "work.specification.read",
    "work_task": "work.task.read",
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
        description="按类别传递的筛选、分页或对象参数（勿传 category_id/tenant_id）",
    )


class SearchFacadeInput(StrictModel):
    kind: str = Field(
        min_length=1,
        max_length=32,
        description="检索源：enterprise(企业资料)/evidence(证据)/memory(历史记忆)/web(公开网页)",
    )
    query: str = Field(min_length=1, max_length=1000, description="检索词")
    limit: int | None = Field(default=None, ge=1, le=50, description="可选返回条数上限（整数）")
    source_types: list[str] | None = Field(
        default=None, description="可选来源类型筛选（仅 enterprise 检索使用）",
    )
    cursor: str | None = Field(default=None, max_length=512, description="可选分页游标")
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="可选其他检索参数（勿传 category_id/tenant_id）",
    )


# D792 v2: Concise per-kind params hint matching each target StrictModel so the model
# never guesses invalid keys (pagination uses cursor/page_size, stated once in description).
INSPECT_PARAM_HINTS: dict[str, str] = {
    "my_work": "{queue?:projects|weekly|readiness|tasks|receive|verify|decide|external,"
               "project_query?,project_id?}",
    "categories": "{name_query?,status?}",
    "conversation_history": "{before?,page_size?}",
    "assistant_citations": "{reference_id?}",
    "assistant_materials": "{artifact_ids?}",
    "category": "{}",
    "category_knowledge": "{kind?,region?}",
    "category_parameters": "{parameter_ids?}",
    "category_competitors": "{brand?,nature?}",
    "proposal": "{proposal_id?}",
    "proposal_items": "{proposal_id?,kinds?,question_status?}",
    "product_baseline": "{product_id?,areas?}",
    "platform": "{platform_id?,product_id?,name_query?}",
    "analysis_bom_compare": "{left_artifact_id,right_artifact_id}",
    "analysis_readings_stats": "{artifact_id?}",
    "analysis_cpk_compute": "{artifact_id?}",
    "analysis_tolerance_stackup": "{artifact_id?}",
    "analysis_what_if_simulate": "{artifact_id?}",
    "project_status": "{}（只问阶段、健康度、延期、概念成本差额、未关问题或逾期任务时，仅调此项）",
    "project_team": "{}",
    "project_tooling_progress": "{}（开模进度、修模次数、到样日与在途）",
    "project_changes": "{status?}",
    "project_cost": "{}",
    "work_plan": "{plan_id?,task_key?}",
    "work_specification": "{}",
    "work_task": "{task_id?,state?}",
    "work_external_wait": "{wait_id?,state?,blocking?}",
    "supply_commitment": "{build_id?}",
    "build": "{build_id?}",
    "build_lot": "{build_id?,lot_id?}",
    "build_sample": "{build_id?,sample_id?}",
    "test_run": "{build_id?,test_run_id?}",
    "quality_issue": "{issue_id?}",
}

_PAGE_SIZE_INSPECT_KINDS: frozenset[str] = frozenset(
    {
        "my_work",
        "conversation_history",
        "assistant_citations",
        "category_knowledge",
        "category_parameters",
        "category_competitors",
        "platform",
        "work_plan",
        "work_task",
        "work_external_wait",
        "build",
        "build_lot",
        "build_sample",
        "test_run",
        "quality_issue",
    }
)


def facade_hint_for(tool_name: str) -> str | None:
    """Return a concise facade call pattern for a superseded read/search tool name."""
    for kind, target in INSPECT_KINDS.items():
        if target == tool_name:
            return f"workspace.inspect(kind='{kind}')"
    for kind, target in SEARCH_KINDS.items():
        if target == tool_name:
            return f"workspace.search(kind='{kind}')"
    return None


def _kind_context_available(kind: str, scope) -> bool:
    """Hide ID-bound or artifact-bound kinds when the bound RunScope lacks those objects."""
    if scope is None:
        return True
    if kind in {
        "analysis_bom_compare",
        "analysis_readings_stats",
        "analysis_cpk_compute",
        "analysis_tolerance_stackup",
        "analysis_what_if_simulate",
        "assistant_materials",
    }:
        return bool(getattr(scope, "artifact_ids", ()))
    if kind in {"proposal", "proposal_items"}:
        return getattr(scope, "proposal_id", None) is not None
    if kind == "product_baseline":
        return (
            getattr(scope, "product_id", None) is not None
            or getattr(scope, "proposal_id", None) is not None
        )
    return True


def available_kinds(registry, facade_name: str, scope=None) -> tuple[str, ...]:
    """Return only the facade kinds whose underlying target spec is available in ``scope``."""
    mapping = FACADE_TARGETS[facade_name]
    return tuple(
        kind
        for kind, target_name in mapping.items()
        if registry.get(target_name).available_in(scope)
        and (facade_name != "workspace.inspect" or _kind_context_available(kind, scope))
    )


def _inspect_definition(registry, scope=None) -> dict:
    kinds = list(available_kinds(registry, "workspace.inspect", scope))
    single_artifact = [k for k in kinds if INSPECT_PARAM_HINTS.get(k) == "{artifact_id?}"]
    other_hints = [
        f"{k}:{INSPECT_PARAM_HINTS[k]}"
        for k in kinds
        if INSPECT_PARAM_HINTS.get(k, "{}") not in {"{}", "{artifact_id?}"}
    ]
    if single_artifact:
        other_hints.append(f"{'/'.join(single_artifact)}:{{artifact_id?}}")
    hints = "; ".join(other_hints)
    return {
        "name": "workspace.inspect",
        "description": (
            "只读查看对象/历史或执行原件沙箱计算(analysis_*:CPK/读数/公差/BOM/敏感性；"
            "分页加cursor/page_size)。越权或未命中禁枚举试探。"
            f"params：{hints}"
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind"],
            "properties": {
                "kind": {"type": "string", "enum": kinds},
                "params": {"type": "object", "description": "查询参数（无则 {}）"},
            },
        },
    }


def _search_definition(registry, scope=None) -> dict:
    kinds = list(available_kinds(registry, "workspace.search", scope))
    return {
        "name": "workspace.search",
        "description": (
            "检索 enterprise(企业资料)/evidence(证据)/memory(记忆)/web(公开网页)。"
            "通用问答或越权绝不调用。"
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind", "query"],
            "properties": {
                "kind": {"type": "string", "enum": kinds},
                "query": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                "source_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(SOURCE_TYPES)},
                    "description": "仅 enterprise",
                },
                "cursor": {"type": "string"},
                "params": {"type": "object"},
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
        parallel_safe=True,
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
        parallel_safe=True,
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
        if (
            kind in _PAGE_SIZE_INSPECT_KINDS
            and "limit" in inner
            and "page_size" not in inner
            and type(inner["limit"]) is int
        ):
            inner["page_size"] = inner.pop("limit")
        elif kind == "supply_commitment" and "limit" in inner and type(inner["limit"]) is int:
            inner.pop("limit")
        if (
            kind in {"work_task", "work_external_wait"}
            and "status" in inner
            and "state" not in inner
        ):
            inner["state"] = inner.pop("status")
        if kind == "categories" and "query" in inner and "name_query" not in inner:
            inner["name_query"] = inner.pop("query")
    else:
        parsed = tool_arguments(SearchFacadeInput, arguments)
        kind = parsed.kind
        inner = dict(parsed.params)
        if "query" in inner and inner["query"] != parsed.query:
            raise DomainError("VALIDATION_FAILED", "params.query 与顶层 query 冲突。")
        inner["query"] = parsed.query
        raw_limit = parsed.limit
        if raw_limit is None and "limit" in inner and type(inner["limit"]) is int:
            raw_limit = inner.pop("limit")
        elif raw_limit is not None and "limit" in inner and inner["limit"] != raw_limit:
            raise DomainError("VALIDATION_FAILED", "params.limit 与顶层 limit 冲突。")
        else:
            inner.pop("limit", None)
        if raw_limit is not None:
            if kind == "enterprise":
                inner["limit"] = min(raw_limit, 20)
            elif kind == "memory":
                inner.setdefault("page_size", min(raw_limit, 10))
            elif kind == "web":
                inner.setdefault("max_results", min(raw_limit, 20))
            # kind == "evidence" scans the bounded run read_sources; no limit field exists.
        if parsed.source_types is not None:
            if "source_types" in inner and inner["source_types"] != parsed.source_types:
                raise DomainError(
                    "VALIDATION_FAILED", "params.source_types 与顶层 source_types 冲突。"
                )
            if kind != "enterprise":
                raise DomainError("VALIDATION_FAILED", "source_types 仅用于 enterprise 检索。")
            inner["source_types"] = parsed.source_types
        if parsed.cursor is not None:
            if "cursor" in inner and inner["cursor"] != parsed.cursor:
                raise DomainError("VALIDATION_FAILED", "params.cursor 与顶层 cursor 冲突。")
            if kind == "memory" and parsed.cursor.isdigit():
                inner.setdefault("offset", int(parsed.cursor))
            elif kind != "evidence":
                raise DomainError("VALIDATION_FAILED", f"{kind} 检索不支持 cursor 分页。")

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
