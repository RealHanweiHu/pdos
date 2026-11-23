"""An isolation profile binds one sealed source to read and verification callbacks."""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from pdos_next.agent.kernel.bindings import ReadSource
from pdos_next.agent.kernel.graph import Budget
from pdos_next.agent.kernel.registry import ToolSpec
from pdos_next.agent.kernel.types import RunScope
from pdos_next.errors import DomainError

# Each profile admits its own page reader plus the shared continuation reader.
# Public source discovery may also run in the parent.
PAGE_READERS = {
    "research": "research.read",
    "extract": "evidence.artifact.read",
    "mcp": "mcp.result.read",
    "assistant_extract": "assistant.passage.read",
    "assistant_compare": "assistant.comparison.read",
}


def isolations(tool):
    if tool == "result.read":
        return frozenset({"main", *PAGE_READERS})
    if tool == "research.search":
        return frozenset({"main", "research"})
    for kind, reader in PAGE_READERS.items():
        if reader == tool:
            return frozenset({kind})
    return frozenset({"main"})


_driver = ContextVar("isolated_profile_driver", default=None)


class ProfilePaused(BaseException):
    """The current Activity produced a Temporal continuation, not a tool result."""


@contextmanager
def drive_profiles(driver):
    token = _driver.set(driver)
    try:
        yield
    finally:
        _driver.reset(token)


def visit_all(work):
    try:
        return work()
    except ProfilePaused:
        return None


def bind_claim(spec, call_id):
    driver = _driver.get()
    if spec.subtask and driver is not None:
        driver.bind_claim(call_id)


def before_external_read(request_digest):
    driver = _driver.get()
    if driver is not None:
        driver.external_read(request_digest)


def source_read_time(observed_at: str) -> str:
    """Keep the first database observation time for one claimed subtask read."""
    driver = _driver.get()
    return driver.source_read_time(observed_at) if driver is not None else observed_at


def before_settlement(spec, result):
    driver = _driver.get()
    if spec.subtask and driver is not None:
        driver.settlement(result)


def before_merge():
    driver = _driver.get()
    if driver:
        driver.references()
        if driver.paused:
            raise ProfilePaused()


@dataclass(frozen=True)
class IsolationProfile:
    scope: RunScope
    host: ReadOnlySubtaskHost
    budget: Budget
    goal: str
    execution_key: dict

    def run(self):
        driver = _driver.get()
        if driver is None:
            raise DomainError("FORBIDDEN_SCOPE", "隔离图须由登记的 Temporal 子工作流驱动。")
        return driver.visit(self)


class ReadOnlySubtaskHost(ABC):
    """Each source supplies its page reader and row verifier under the same read-only host."""

    @abstractmethod
    def read_page(
        self,
        scope: RunScope,
        spec: ToolSpec,
        arguments: dict,
        intent_key: str,
        *,
        source: ReadSource | None = None,
    ) -> dict: ...

    @abstractmethod
    def verify(self, scope: RunScope, output: dict, results: list[dict]) -> dict: ...

    def __init__(self, host, event):
        self.host = host
        self.event = event

    def current(self, scope):
        self.host.current(scope)

    def enabled(self, *_):
        return False

    qualified = enabled

    def prepare(self, *args, **kwargs):
        raise DomainError("FORBIDDEN_SCOPE", "隔离子任务只拥有已登记的读取能力。")

    write = prepare
    receipt = prepare

    def emit(self, scope, event):
        return self.host.emit(
            scope,
            {
                **self.event,
                "event_type": event.get("type"),
                **{key: event[key] for key in ("tool", "status", "code") if key in event},
            },
        )

    def tool_message(self, scope, spec, value):
        view = getattr(self.host, "tool_message", None)
        return view(scope, spec, value) if view else value

    def finish(self, scope, output):
        self.current(scope)

    def model(self, scope, **kwargs):
        self.current(scope)
        if hasattr(self.host, "gateway"):
            return self.host.gateway.turn(
                scope, emit=lambda event: self.emit(scope, event), **kwargs
            )
        return self.host.model(scope, **kwargs)

    def read(self, scope, spec, arguments, intent_key, *, source=None):
        self.current(scope)
        if scope.isolation == "main" or scope.isolation not in isolations(spec.name):
            raise DomainError("FORBIDDEN_SCOPE", "工具不在该隔离任务的只读工具清单中。")
        if spec.name == "result.read":
            return self.host.read_result(
                scope, spec, arguments, intent_key, source=source, original_reader=self.read
            )
        return self.read_page(scope, spec, arguments, intent_key, source=source)
