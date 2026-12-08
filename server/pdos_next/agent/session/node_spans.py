"""One ``node_span`` run event per executed graph node attempt (W19, P259).

What it answers: which nodes a run went through, how long each took, how long the
attempt waited in the Temporal task queue before a worker picked it up, and how
long it waited for the per-run lease. The run trace (``run_trace.py``) joins these
with the model and tool call ledgers.

Only identifiers, durations and the registered error code are written. Recording is
best effort: a failure here is logged and never changes the node's own outcome.
The event is diagnostic, so the public event stream and process view skip it.
"""

import logging
import time
from contextlib import contextmanager
from datetime import UTC

from pdos_next.errors import DomainError

TYPE = "node_span"
logger = logging.getLogger(__name__)


def _attempt():
    """Attempt number and queue wait of the running Temporal Activity, if any."""
    try:
        from temporalio import activity

        info = activity.info()
    except Exception:  # Outside an Activity (tests, direct calls).
        return {"attempt": None, "queued_ms": None}
    queued = None
    scheduled, started = info.current_attempt_scheduled_time, info.started_time
    if scheduled is not None and started is not None:
        if scheduled.tzinfo is None:
            scheduled = scheduled.replace(tzinfo=UTC)
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        queued = max(0, round((started - scheduled).total_seconds() * 1000))
    return {"attempt": info.attempt, "queued_ms": queued}


class _Span:
    def __init__(self):
        self.started = time.perf_counter()
        self.lease_ms = None

    def leased(self):
        """Call once the run lease is held; the time until then is lease wait."""
        if self.lease_ms is None:
            self.lease_ms = round((time.perf_counter() - self.started) * 1000)


def _outcome(error):
    if error is None:
        return "completed", None
    if isinstance(error, DomainError):
        return "failed", error.code
    name = type(error).__name__
    if type(error).__module__.startswith("langgraph."):
        return "interrupted", None  # interrupt() is graph control flow, e.g. a question.
    if name == "AttemptSuperseded":
        return "superseded", None
    return "failed", name[:80]


@contextmanager
def node_span(store, scope, node, *, graph="main", work_call_id=None):
    span = _Span()
    error = None
    try:
        yield span
    except BaseException as exc:
        error = exc
        raise
    finally:
        outcome, code = _outcome(error)
        body = {
            "type": TYPE, "graph": graph, "node": node,
            "duration_ms": round((time.perf_counter() - span.started) * 1000),
            "lease_ms": span.lease_ms, "outcome": outcome, "error_code": code,
            **_attempt(),
        }
        if work_call_id is not None:
            body["work_call_id"] = str(work_call_id)
        try:
            store.emit(scope, body)
        except Exception as exc:  # Diagnostics never change the node's outcome.
            logger.warning("node_span not recorded for %s (%s)", node, type(exc).__name__)
