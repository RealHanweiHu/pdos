"""D790 (P219): Single declarative registry for isolated read-only subtask profiles.

Consolidates each profile's page reader, default model capability tier, budget,
result contract type, and host binding hook in one place, replacing the static
``PAGE_READERS`` dict and scattered ``*_registration.py`` wiring.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pdos_next.agent.kernel.graph import Budget

CapabilityTier = Literal["fast", "standard", "reasoning"]


@dataclass(frozen=True)
class SubtaskProfileSpec:
    """Declarative specification for one isolated read-only subtask profile."""

    name: str
    page_reader: str | None
    default_tier: CapabilityTier
    default_budget: Budget
    result_type: str
    extra_readers: frozenset[str] = frozenset()
    write_tools_allowed: bool = False
    binder: Callable[[Any], None] | None = None

    def __post_init__(self) -> None:
        if not self.name or self.name == "main":
            raise ValueError("Subtask profile name must be a non-empty isolation key != 'main'")
        if self.write_tools_allowed:
            raise ValueError("Isolated subtask profiles must remain strictly read-only")
        if self.default_tier not in {"fast", "standard", "reasoning"}:
            raise ValueError(f"Unknown default_tier for profile {self.name}: {self.default_tier}")


class SubtaskProfileRegistry:
    """Authoritative registry of isolated subtask profiles."""

    def __init__(self) -> None:
        self._specs: dict[str, SubtaskProfileSpec] = {}
        self._binders: list[tuple[str, Callable[[Any], None]]] = []

    def register(self, spec: SubtaskProfileSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"Duplicate subtask profile registration: {spec.name}")
        self._specs[spec.name] = spec
        if spec.binder is not None:
            self._binders.append((spec.name, spec.binder))

    def get(self, name: str) -> SubtaskProfileSpec:
        if name not in self._specs:
            raise KeyError(f"Unregistered subtask profile: {name}")
        return self._specs[name]

    def names(self) -> tuple[str, ...]:
        return tuple(self._specs)

    def page_readers(self) -> dict[str, str]:
        return {
            name: spec.page_reader
            for name, spec in self._specs.items()
            if spec.page_reader is not None
        }

    def isolations_for(self, tool: str) -> frozenset[str]:
        if tool == "result.read":
            return frozenset({"main", *self._specs})
        matched = {
            name
            for name, spec in self._specs.items()
            if spec.page_reader == tool or tool in spec.extra_readers
        }
        if matched:
            # Public source discovery (research.search) may also run in the parent.
            if any(tool in self._specs[name].extra_readers for name in matched):
                matched.add("main")
            return frozenset(matched)
        return frozenset({"main"})

    def register_all_bindings(self, registrar) -> None:
        seen_binders: set[int] = set()
        for _name, binder in self._binders:
            key = id(binder)
            if key in seen_binders:
                continue
            seen_binders.add(key)
            binder(registrar)


def _bind_isolation_profiles(registrar) -> None:
    from .isolation_registration import register_agent_bindings

    register_agent_bindings(registrar)


def _bind_research_profile(registrar) -> None:
    from .research_registration import register_agent_bindings

    register_agent_bindings(registrar)


def build_default_profile_registry() -> SubtaskProfileRegistry:
    registry = SubtaskProfileRegistry()
    registry.register(
        SubtaskProfileSpec(
            name="research",
            page_reader="research.read",
            extra_readers=frozenset({"research.search"}),
            default_tier="standard",
            default_budget=Budget(model_turns=8, tool_calls=16, validation_retries=2),
            result_type="research_result",
            binder=_bind_research_profile,
        )
    )
    registry.register(
        SubtaskProfileSpec(
            name="extract",
            page_reader="evidence.artifact.read",
            default_tier="standard",
            default_budget=Budget(model_turns=8, tool_calls=16, validation_retries=2),
            result_type="extracted_rows",
            binder=_bind_isolation_profiles,
        )
    )
    registry.register(
        SubtaskProfileSpec(
            name="mcp",
            page_reader="mcp.result.read",
            default_tier="fast",
            default_budget=Budget(model_turns=6, tool_calls=12, validation_retries=2),
            result_type="mcp_result",
            binder=_bind_isolation_profiles,
        )
    )
    registry.register(
        SubtaskProfileSpec(
            name="assistant_extract",
            page_reader="assistant.passage.read",
            default_tier="standard",
            default_budget=Budget(model_turns=8, tool_calls=16, validation_retries=2),
            result_type="assistant_extracted_evidence",
        )
    )
    registry.register(
        SubtaskProfileSpec(
            name="assistant_compare",
            page_reader="assistant.comparison.read",
            default_tier="standard",
            default_budget=Budget(model_turns=8, tool_calls=16, validation_retries=2),
            result_type="assistant_compared_evidence",
        )
    )
    registry.register(
        SubtaskProfileSpec(
            name="critic",
            page_reader=None,
            default_tier="reasoning",
            default_budget=Budget(model_turns=2, tool_calls=0, validation_retries=1),
            result_type="critic_findings",
        )
    )
    return registry


_DEFAULT_REGISTRY = build_default_profile_registry()


def default_profile_registry() -> SubtaskProfileRegistry:
    return _DEFAULT_REGISTRY
