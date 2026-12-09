import os
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Select, create_engine, event, func, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session


def _semantic_custom_plan(cursor, statement, parameters, context):
    query = context.invoked_statement
    if (
        isinstance(query, Select)
        and query.get_execution_options().get("pdos_semantic_custom_plan") is True
        and context.execution_options.get("pdos_semantic_custom_plan") is True
    ):
        # Preserve current RLS/authority estimates for these server-marked reads.
        # Return True only after executing once; driver errors propagate unchanged.
        cursor.execute(statement, parameters, prepare=False)
        return True
    return None


def _cached_generic_plan(cursor, statement, parameters, context):
    """D902: plan a marked statement once per connection and reuse that plan.

    For a large statement over many row-security policies, planning costs several times the
    execution (the attention multi-queue read: 210-600 ms to plan, 60-160 ms to run), and
    under ``plan_cache_mode = auto`` PostgreSQL keeps choosing a fresh custom plan, so
    preparing it alone saved nothing (12-06). Row security is evaluated at run time from
    the session settings, so a generic plan returns the same rows. The mode is set for this
    one statement and restored before anything else runs in the transaction.
    """
    if context.execution_options.get("pdos_cached_generic_plan") is not True:
        return None
    connection = cursor.connection
    previous = connection.execute(
        "SELECT current_setting('plan_cache_mode'), "
        "set_config('plan_cache_mode', 'force_generic_plan', true)"
    ).fetchone()[0]
    try:
        cursor.execute(statement, parameters, prepare=True)
    finally:
        connection.execute("SELECT set_config('plan_cache_mode', %s, true)", (previous,))
    return True


def engine_for(url: str, *, pool_size: int | None = None, max_overflow: int | None = None):
    if not url.startswith("postgresql+psycopg://"):
        raise RuntimeError("Explicit PostgreSQL psycopg URL required; no environment fallback")
    resolved_pool_size = max(
        2,
        pool_size if pool_size is not None else int(os.environ.get("PDOS_DB_POOL_SIZE", "12")),
    )
    resolved_overflow = max(
        4,
        max_overflow
        if max_overflow is not None
        else int(os.environ.get("PDOS_DB_MAX_OVERFLOW", "18")),
    )
    pool_recycle = max(60, int(os.environ.get("PDOS_DB_POOL_RECYCLE", "1800")))
    # D902: wait at most this long for a free connection, then fail as "busy" (503, see
    # core/public_api.py) instead of SQLAlchemy's 30 s default that ends in a 500. Under
    # concurrent boards reads every request queued here, the light ones included.
    pool_timeout = max(1.0, float(os.environ.get("PDOS_DB_POOL_TIMEOUT", "5")))
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=resolved_pool_size,
        max_overflow=resolved_overflow,
        pool_recycle=pool_recycle,
        pool_timeout=pool_timeout,
        hide_parameters=True,
    )
    event.listen(engine, "do_execute", _semantic_custom_plan)
    event.listen(engine, "do_execute", _cached_generic_plan)
    event.listen(engine, "connect", _oltp_session)
    return engine


def _oltp_session(connection, _record):
    """Short RLS reads only: the planner's cost estimate for row-security subplans is far
    above jit_above_cost, so JIT compiled every such query for seconds to save
    milliseconds (D796: 3.0 s with JIT, 0.76 s without, same plan). Session-level, so it
    holds whatever the server default is."""
    previous = connection.autocommit
    connection.autocommit = True
    try:
        connection.execute("SET jit = off")
    finally:
        connection.autocommit = previous


def configured_engines():
    auth_pool_size = int(os.environ.get("PDOS_AUTH_DB_POOL_SIZE", "6"))
    auth_max_overflow = int(os.environ.get("PDOS_AUTH_DB_MAX_OVERFLOW", "10"))
    return (
        engine_for(os.environ["DATABASE_URL"]),
        engine_for(
            os.environ["AUTH_DATABASE_URL"],
            pool_size=auth_pool_size,
            max_overflow=auth_max_overflow,
        ),
    )


@contextmanager
def tenant_session(
    engine,
    tenant_id: UUID,
    *,
    actor_id=None,
    requester_id=None,
    category_id=None,
    read_snapshot=False,
    repeatable_read=False,
):
    with Session(engine) as session, session.begin():
        if read_snapshot or repeatable_read:
            session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        if read_snapshot:
            session.execute(text("SET TRANSACTION READ ONLY"))
        session.info["read_snapshot"] = read_snapshot
        session.execute(
            text(
                "SELECT set_config('pdos.tenant_id', :tenant, true), "
                "set_config('pdos.actor_id', :actor, true), "
                "set_config('pdos.requester_id', :requester, true), "
                "set_config('pdos.category_id', :category, true)"
            ),
            {
                "tenant": str(tenant_id),
                "actor": str(actor_id) if actor_id else "",
                "requester": str(requester_id or actor_id) if (requester_id or actor_id) else "",
                "category": str(category_id) if category_id else "",
            },
        )
        session.info["scope"] = (tenant_id, actor_id, requester_id or actor_id, category_id)
        yield session


def require_context(session, ctx):
    """A domain caller cannot borrow another actor's transaction or read proof."""
    from pdos_next.errors import DomainError

    scope = getattr(session, "info", {}).get("scope")
    if scope and (
        scope[:3] != (ctx.tenant_id, ctx.actor_id, ctx.requester_id)
        or (scope[3] is not None and scope[3] != ctx.category_id)
    ):
        raise DomainError("FORBIDDEN_SCOPE", "请求身份与事务范围不符。", 403)


def category_for_product(product_id):
    """Persisted model category resolved under the current RLS scope."""
    return func.category_for_product(product_id)


def category_transaction(engine, ctx, action):
    """Retry only PostgreSQL transaction aborts, each with a fresh scope and proof."""
    for attempt in range(3):
        try:
            with tenant_session(
                engine,
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=ctx.category_id,
            ) as s:
                return action(s)
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) not in {"40001", "40P01"} or attempt == 2:
                raise
