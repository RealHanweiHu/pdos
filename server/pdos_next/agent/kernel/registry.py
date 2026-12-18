"""Stable tool definitions generated from the single domain command registry."""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from pdos_next.errors import DomainError

from .tool_failures import classify
from .types import BOUND_SCOPE_SELECTORS, RunScope, Tier

Exposure = Literal["always", "skill_gated", "human_only"]
EXPOSURES = frozenset({"always", "skill_gated", "human_only"})

SCOPE_KEYS = frozenset(
    {
        "tenant_id",
        "actor_id",
        "writer_id",
        "requester_id",
        "run_id",
        "agent_run_id",
        "agent_call_id",
        "confirmation_token",
        "prepared_event_id",
        "approval_token",
        "execution_binding",
        "selected_skill",
        "model_call_id",
        "ledger_call_id",
        "cancel_epoch",
        "authorization",
        "data_categories",
        "customer_identities",
        "explicit_external_write",
        "qualified",
        "privacy",
        "private_context",
        "tier",
        "validation_budget_id",
        "cost_required",
        "rate_card",
        "pricing",
        "limit_micro_usd",
        "input_token_limit",
        "output_token_limit",
        "call_limit",
        "text_tokens_per_utf8_byte",
        "text_framing_tokens",
        "text_billing_source",
        "output_cap_covers_all_billing",
        "covers_all_fees",
    }
)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    output_schema: dict
    kind: str
    tier: Tier
    operation_key: str | None = None
    taint: str = "trusted"
    parallel_safe: bool = False
    budget_weight: int = 1
    handler: Callable | None = field(default=None, repr=False, compare=False)
    version: str = "1"
    max_result_tokens: int = 4_000
    # Run scope fields that must be bound for this tool to work at all (P76 item 4a).
    # A run without them neither sees the tool nor may call it.
    scope_requires: tuple[str, ...] = ()
    # 小Pai only prepares material for this T1 command; the person handles it on the page
    # (P44 item 2). T2 preparation is told by its tier, so this marks T1 ones only.
    prepare_only: bool = False
    # P202: None inherits ``kind == "write"``; True also gates specialist read/compute tools.
    skill_gated: bool | None = None
    # D780 (P218/P219): explicit three-state exposure separating Domain Command Catalog
    # (including ``human_only`` commands kept for HTTP/contracts/replay) from Agent Action Space.
    exposure: Exposure | None = None
    # D792 (P219): Layer-0 facade rollout without deleting underlying read specs before A/B.
    facade_only: bool = False
    superseded_by_facade: bool = False
    scope_definition: Callable[[RunScope | None], dict] | None = field(
        default=None, repr=False, compare=False
    )
    # Position in the first-turn list of a facade-primitive run; ties sort by name.
    # Models lean towards tools listed earlier, so the host ranks what should be
    # considered first. Tools a skill adds later still append after these (P202).
    rank: int = 100
    # P208: argument keys whose presence always routes a T0 tool to human confirmation.
    candidate_argument_keys: frozenset[str] = frozenset()

    isolations: frozenset[str] = frozenset({"main"})
    subtask: bool = False
    prepare_requires_source: bool = False
    fallback_to_prepare_on_confirmation: bool = False
    resolution_kind: str | None = None
    server_only_fields: frozenset[str] = frozenset()
    target_fields: frozenset[str] = frozenset()
    allowed_scope_echo_fields: frozenset[str] = frozenset()
    allow_null_scope_echo: bool = False
    private_context_allowed: bool = True

    def __post_init__(self):
        resolved: Exposure
        if self.exposure is None:
            gated = self.kind == "write" if self.skill_gated is None else self.skill_gated
            resolved = "skill_gated" if gated else "always"
        else:
            if self.exposure not in EXPOSURES:
                raise ValueError(f"Unknown tool exposure: {self.exposure}")
            resolved = self.exposure
        if resolved == "human_only" and self.skill_gated is False:
            raise ValueError("A human_only command cannot be marked always-disclosed")
        if resolved == "always" and self.skill_gated is True:
            raise ValueError("An always-disclosed tool cannot also require a loaded skill")
        if resolved == "human_only" and self.isolations != frozenset({"main"}):
            raise ValueError("A human_only command cannot be exposed to isolated subtasks")
        object.__setattr__(self, "exposure", resolved)
        if self.isolations - {"main"} and self.tier != "READ":
            raise ValueError("Only read tools can be disclosed to isolated tasks")
        if self.subtask and self.tier != "READ":
            raise ValueError("Only reads may dispatch an isolated subtask")
        if self.resolution_kind and self.tier != "T1":
            raise ValueError("Only T1 preparations may await human resolution")
        if self.target_fields - {"run_id"} or self.target_fields and self.tier != "T1":
            raise ValueError("Only a human-confirmed target run may be selected")
        if self.allowed_scope_echo_fields - RunScope.__dataclass_fields__.keys():
            raise ValueError("A scope selector must name a server-bound field")
        if self.allowed_scope_echo_fields and self.tier != "READ":
            raise ValueError("Only reads may narrow scope selectors")
        if type(self.max_result_tokens) is not int or self.max_result_tokens < 512:
            raise ValueError("Tool result limit must fit a continuation envelope")
        if self.prepare_only and self.tier != "T1":
            raise ValueError("Only a T1 command is marked prepare-only; T2 says so by its tier")

    def definition(self, scope=None):
        if self.scope_definition is not None:
            return self.scope_definition(scope)
        return {"name": self.name, "description": self.description, "parameters": self.input_schema}

    def available_in(self, scope) -> bool:
        """Whether the run's bound scope satisfies this tool's scope requirement."""
        return scope is None or all(
            getattr(scope, key, None) is not None for key in self.scope_requires
        )

    @property
    def requires_loaded_skill(self):
        """Whether calling this needs a loaded, enabled skill that allows the operation.

        The one source of truth for both ``ToolRegistry.authorize`` and the
        per-call disclosure derivation, so what 小Pai may see cannot drift from
        what it may call. Every write needs one by default, T2 preparation
        included (P76 item 4b, replacing P37 item 2); specialist read/compute
        tools may opt in via ``skill_gated=True`` (P202). ``human_only`` commands
        are never disclosed and always refused by ``authorize`` (D780).
        """
        return self.exposure != "always"

    @property
    def prepares_only(self):
        """Whether 小Pai only prepares this and a person always carries it out."""
        return self.tier == "T2-prepare-only" or self.prepare_only



class ToolRegistry:
    def __init__(
        self, specs=(), *, skill_hooks=None, resolution_verifiers=None, catalog_factory=None,
        error_classifier=classify, check_result=lambda name, value: value, search_sources=None,
        canonical_tool: Callable[[str, Mapping], str] | None = None,
        pipeline_handlers=(),
    ):
        self.error_classifier = error_classifier
        self.catalog_factory = catalog_factory
        self.check_result = check_result
        self.search_sources = search_sources
        self._canonical_tool = canonical_tool
        self.skill_hooks = dict(skill_hooks or {})
        self.resolution_verifiers = dict(resolution_verifiers or {})
        self.pipeline_handlers = tuple(pipeline_handlers or ())
        self._specs = {}
        for spec in specs:
            self.add(spec)

    def canonical_name(self, name: str, arguments: Mapping) -> str:
        """Canonical registered tool name for a call (delegates facade unwrapping to host)."""
        if self._canonical_tool is None:
            return name
        return self._canonical_tool(name, arguments)

    def add(self, spec: ToolSpec):
        if spec.name in self._specs:
            raise ValueError("Duplicate registered tool")
        if spec.prepares_only and spec.operation_key is not None:
            raise ValueError("Preparation cannot bind an executing domain operation")
        self._specs[spec.name] = spec

    def get(self, name):
        spec = self._specs.get(name)
        if spec is None:
            raise DomainError(
                "FORBIDDEN_SCOPE", "工具未登记。", detail={"reason_key": "tool_not_registered"}
            )
        return spec

    def specs(self, *, include_human_only: bool = True) -> tuple[ToolSpec, ...]:
        """Registered tool specs in deterministic order."""
        return tuple(
            self._specs[n]
            for n in sorted(self._specs)
            if include_human_only or self._specs[n].exposure != "human_only"
        )

    def definitions(
        self,
        isolation="main",
        *,
        include_human_only: bool = False,
        scope=None,
        facade_primitives: bool | None = None,
    ):
        # A child has a physically separate read-only list, not a model-visible write switch.
        # D780: human_only commands remain in the Domain Command Catalog (get/replay) but
        # never enter Agent disclosure.
        # D792: when facade_primitives is False (or omitted), facade_only primitives stay
        # hidden so legacy prompts keep their exact disclosure digest.
        use_facades = bool(facade_primitives)
        # Legacy prompts keep plain name order, and with it their recorded digests.
        ordered = sorted(
            self._specs, key=lambda n: (self._specs[n].rank if use_facades else 0, n)
        )
        return [
            self._specs[n].definition(scope)
            for n in ordered
            if isolation in self._specs[n].isolations
            and (include_human_only or self._specs[n].exposure != "human_only")
            and (use_facades or not self._specs[n].facade_only)
            and (not use_facades or not self._specs[n].superseded_by_facade)
        ]

    @property
    def version(self):
        body = [
            {
                **s.definition(), "tier": s.tier, "version": s.version,
                "max_result_tokens": s.max_result_tokens,
                **({"output_schema": s.output_schema} if s.output_schema != {"type": "object"}
                   else {}),
            }
            for _, s in sorted(self._specs.items())
        ]
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    def authorize(self, scope: RunScope, name: str, arguments: Mapping, loaded, enabled):
        spec = self.get(name)
        if spec.exposure == "human_only":
            raise DomainError(
                "FORBIDDEN_SCOPE",
                "此操作仅限人工办理，不开放给小Pai。",
                detail={"reason_key": "human_only_command"},
            )
        if not spec.available_in(scope):
            raise DomainError(
                "FORBIDDEN_SCOPE", "当前运行缺少此工具所需的范围。",
                detail={"reason_key": "tool_scope_required"},
            )
        authority = ((SCOPE_KEYS - spec.target_fields) | spec.server_only_fields).intersection(
            arguments if isinstance(arguments, Mapping) else ()
        )
        if not isinstance(arguments, Mapping) or authority:
            raise DomainError("FORBIDDEN_SCOPE", "模型参数不能声明运行权限或身份。")
        for key in arguments.keys() & (BOUND_SCOPE_SELECTORS | spec.allowed_scope_echo_fields):
            bound = getattr(scope, key)
            if key in spec.allowed_scope_echo_fields and (
                bound is None or (spec.allow_null_scope_echo and arguments[key] is None)
            ):
                continue
            if str(arguments[key]) != str(bound):
                raise DomainError("FORBIDDEN_SCOPE", "工具对象与服务器绑定范围不同。")
        if scope.isolation not in spec.isolations and scope.isolation == "main":
            raise DomainError(
                "FORBIDDEN_SCOPE",
                "原文只能在隔离子任务读取。",
                detail={"reason_key": "isolated_subtask_only"},
            )
        if scope.isolation != "main":
            allowed = {d["name"] for d in self.definitions(scope.isolation)}
            if name not in allowed or spec.tier != "READ":
                raise DomainError("FORBIDDEN_SCOPE", "隔离子任务只拥有登记的读取工具。")
        if spec.requires_loaded_skill:
            skills = [
                skill
                for skill in loaded.values()
                if name in skill.operations and enabled(scope, skill)
            ]
            if not skills:
                if spec.kind == "write":
                    raise DomainError(
                        "FORBIDDEN_SCOPE", "写工具需要已加载并已启用的技能包。",
                        detail={"reason_key": "write_skill_required"},
                    )
                raise DomainError(
                    "FORBIDDEN_SCOPE", "此工具需要已加载并已启用的技能包。",
                    detail={"reason_key": "skill_required"},
                )
        if scope.private_context and not spec.private_context_allowed:
            raise DomainError(
                "FORBIDDEN_SCOPE",
                "当前私有上下文的受众范围不允许此工具。",
                detail={"reason_key": "private_context_run"},
            )
        return spec
