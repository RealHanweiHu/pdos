"""Per-request correlation and timing for the API process (W19, P259).

- ``X-Request-ID``: taken from the caller when well formed (the Web BFF sends one per
  browser request), otherwise generated; echoed on the response and written into the
  ``accepted`` event of a 小Pai run started by that request, so a page action, its API
  call and the run's trace share one identifier.
- ``Server-Timing``: ``app`` (time until response headers) and ``db`` (time and number
  of SQL statements this request ran), readable in the browser's network panel.
- Slow requests (``PDOS_SLOW_REQUEST_MS``, default 1000) log one structured line with
  the route template, status, times, request id and the slowest SQL statement's text
  (bound parameters, so no values); no path parameters, user or tenant.
"""

import contextvars
import json
import logging
import os
import re
import time
from uuid import uuid4

HEADER = "x-request-id"
_VALID = re.compile(r"[A-Za-z0-9._:-]{8,64}\Z")
_CURRENT: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "pdos_request_context", default=None,
)
logger = logging.getLogger("pdos_next.requests")


def current_request_id() -> str | None:
    state = _CURRENT.get()
    return state["id"] if state else None


def slow_threshold_ms(environ=os.environ) -> int:
    raw = environ.get("PDOS_SLOW_REQUEST_MS", "1000")
    return int(raw) if raw.isdigit() else 1000


def _before(conn, cursor, statement, parameters, context, executemany):
    conn.info.setdefault("pdos_query_started", []).append(time.perf_counter())


def _after(conn, cursor, statement, parameters, context, executemany):
    started = conn.info.get("pdos_query_started")
    if not started:
        return
    elapsed = time.perf_counter() - started.pop()
    state = _CURRENT.get()
    if state is not None:
        state["db_s"] += elapsed
        state["db_n"] += 1
        if elapsed > state["slowest_s"]:
            # Statement text is code: values travel as bound parameters, never inline.
            state["slowest_s"], state["slowest_sql"] = elapsed, statement


_installed = False


def install_query_timing():
    """Count SQL time per request on every engine of this process (idempotent)."""
    global _installed
    if _installed:
        return
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    event.listen(Engine, "before_cursor_execute", _before)
    event.listen(Engine, "after_cursor_execute", _after)
    _installed = True


def begin(headers) -> tuple[dict, contextvars.Token]:
    incoming = next((v.decode("latin-1") for k, v in headers if k == b"x-request-id"), "")
    state = {"id": incoming if _VALID.fullmatch(incoming) else uuid4().hex,
             "db_s": 0.0, "db_n": 0, "slowest_s": 0.0, "slowest_sql": None}
    return state, _CURRENT.set(state)


def end(token):
    _CURRENT.reset(token)


def response_headers(state, elapsed_s):
    timing = (f"app;dur={elapsed_s * 1000:.1f}, "
              f'db;dur={state["db_s"] * 1000:.1f};desc="{state["db_n"]} queries"')
    return [(HEADER.encode(), state["id"].encode()), (b"server-timing", timing.encode())]


def log_if_slow(scope, state, status, elapsed_s):
    if elapsed_s * 1000 < slow_threshold_ms():
        return
    route = scope.get("route")
    logger.warning("slow_request %s", json.dumps({
        "request_id": state["id"], "method": scope.get("method"),
        "route": getattr(route, "path", None) or "unmatched",
        "status": status, "ms": round(elapsed_s * 1000),
        "db_ms": round(state["db_s"] * 1000), "db_queries": state["db_n"],
        "slowest_sql_ms": round(state["slowest_s"] * 1000),
        "slowest_sql": " ".join((state["slowest_sql"] or "").split())[:200] or None,
    }, ensure_ascii=False))
