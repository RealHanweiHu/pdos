"""Activity-side shell for LangGraph nodes run by the Temporal LangGraph plugin (P100).

The plugin runs a plain function node on a thread with no event loop, where
``activity.heartbeat`` cannot be called. This shell is the async node the plugin sees:
it heartbeats on the loop, runs the existing synchronous node body on a thread with the
caller's context, tells that thread to stop when Temporal gives the attempt up, and maps
errors so that only failures known to have sent nothing are retried.

State and context that reach a node are identifiers and run data. Engines, gateways and
credentials stay in the worker-level dependencies below and never enter either.
"""

import asyncio
import logging
import re
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from threading import Event

from pdos_agent_runtime.graph import registered_graph_context
from sqlalchemy.exc import OperationalError
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor

from pdos_next.agent.kernel.run_lease import AttemptSuperseded
from pdos_next.errors import DomainError

HEARTBEAT_SECONDS = 10
_dependencies = {}
_lane_executor: ContextVar[ThreadPoolExecutor | None] = ContextVar("lane_executor", default=None)


class LaneExecutor(Interceptor):
    """Bind async plugin nodes to the same pool as this Worker's sync Activities."""

    def __init__(self, executor: ThreadPoolExecutor):
        self.executor = executor

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _LaneInbound(next, self.executor)


class _LaneInbound(ActivityInboundInterceptor):
    def __init__(self, next: ActivityInboundInterceptor, executor: ThreadPoolExecutor):
        super().__init__(next)
        self.executor = executor

    async def execute_activity(self, input: ExecuteActivityInput):
        token = _lane_executor.set(self.executor)
        try:
            return await self.next.execute_activity(input)
        finally:
            _lane_executor.reset(token)


def lane_executor() -> ThreadPoolExecutor | None:
    return _lane_executor.get()


def failure_detail(error: DomainError):
    """What a closed run may record of a node's refusal: its registered reason and the
    server's own message. Both are written for people; neither holds secrets.

    D718: a failed model call also keeps the provider's code and the local cause (both
    short identifiers), so an "unknown outcome" can be told apart after the fact.
    """
    detail = {"reason": error.reason, "message": error.message[:200]}
    for key in ("provider_reason", "provider_cause"):
        value = (error.detail or {}).get(key)
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value):
            detail[key] = value
    return detail


def configure_graph_dependencies(**values):
    """Worker start-up only: live objects the node bodies rebuild their ports from."""
    _dependencies.update(values)


def dependency(name):
    try:
        return _dependencies[name]
    except KeyError:
        raise DomainError("SOURCE_UNAVAILABLE", "执行图依赖未在本 worker 配置。") from None


def _guarded(body, state, context, stop):
    try:
        with registered_graph_context("xiaopai"):
            return body(state, context, stop)
    except AttemptSuperseded:
        # The attempt stopped at a safe point because its run lease was lost (D358); after a
        # Temporal cancellation the node has already raised. Nothing was claimed past that
        # point, so the next attempt takes the run over.
        raise ApplicationError("小Pai attempt superseded", type="ATTEMPT_SUPERSEDED") from None
    except DomainError as error:
        # The run's ledgers decide what happened; Temporal must not repeat the node.
        # The registered reason and the server's own message travel with it, so the
        # closed run can say why (11-19: a failed run showed only its id and time).
        raise ApplicationError(
            "执行节点未通过服务器核对。", failure_detail(error),
            type=error.code, non_retryable=True,
        ) from None
    except OperationalError:
        # The business database was unreachable. Node bodies claim their ledger row
        # before any outbound call, so a repeat replays or stops there (P100 §5.2).
        # A driver exception can contain SQL parameters or connection credentials.
        raise ApplicationError("数据库暂不可用。", type="DATABASE_UNAVAILABLE") from None
    except Exception as error:
        if type(error).__module__.startswith("langgraph."):
            raise  # interrupt() and graph control flow belong to the plugin
        # Frames and exception type are diagnostic; values stay private.
        logging.getLogger(__name__).error(
            "Unexpected %s in graph node %s: %s", type(error).__name__, body.__qualname__,
            "".join(traceback.format_tb(error.__traceback__)),
        )
        raise ApplicationError(
            "执行未完成，已提交结果保留，请核对运行记录。",
            type="INTERNAL_ERROR", non_retryable=True,
        ) from None


def activity_node(body):
    """Wrap ``body(state, context, stop)`` as the node function given to ``add_node``.

    ``stop`` is set once Temporal cancels or times out this attempt; a long body checks
    it at its safe points. The wrapper keeps the body's module and qualified name, which
    the plugin uses as the node's identity in its continue-as-new cache.
    """

    async def node(state, runtime):
        stop = Event()
        context = copy_context()
        loop = asyncio.get_running_loop()

        async def beat():
            while True:
                await asyncio.sleep(HEARTBEAT_SECONDS)
                activity.heartbeat()

        beating = asyncio.create_task(beat())
        work = loop.run_in_executor(
            lane_executor(),
            lambda: context.run(_guarded, body, state, dict(runtime.context or {}), stop),
        )
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            # The thread cannot be interrupted; let it reach a safe point before the
            # next attempt may start (the per-run lease covers a slow stop, D243).
            stop.set()
            await asyncio.wait([work], timeout=HEARTBEAT_SECONDS)
            raise
        finally:
            beating.cancel()

    node.__module__, node.__qualname__, node.__name__ = (
        body.__module__, body.__qualname__, body.__name__,
    )
    return node
