"""Independent native reads on the same exported Human read-only snapshot."""

from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache
from queue import Empty, SimpleQueue
from re import fullmatch

from sqlalchemy import create_engine, literal_column, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

# Keep shared application pool slots available for the requesting transactions.
# A bounded executor limits both concurrent database work and extra connections.
_WORKERS = 6
_EXECUTOR = ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="enterprise-read")


@lru_cache(maxsize=4)
def _pool(url):
    return create_engine(
        url,
        isolation_level="REPEATABLE READ",
        pool_size=_WORKERS,
        max_overflow=0,
        hide_parameters=True,
        pool_pre_ping=True,
    )


_ORDINARY_RR = """current_user = 'pdos_next_app' AND current_user = session_user
      AND current_setting('transaction_read_only') = 'on'
      AND current_setting('transaction_isolation') = 'repeatable read'
      AND current_setting('row_security') = 'on' AND pg_my_temp_schema() = 0
      AND current_setting('search_path') = '"$user", public'
      AND coalesce(current_setting('pdos.handover_lane',true),'') = ''
      AND coalesce(current_setting('pdos.dingtalk_application',true),'') = ''
      AND coalesce(current_setting('pdos.discussion_agent_retract',true),'') = ''
      AND coalesce(current_setting('pdos.discussion_agent_settle',true),'') = ''"""

# These settings can change the native textual representation or hash of a fact.
_FORMAT = """ARRAY[current_setting('TimeZone'),current_setting('DateStyle'),
    current_setting('IntervalStyle'),current_setting('extra_float_digits'),
    current_setting('bytea_output'), current_setting('lc_time')]"""
_SCOPE = """ARRAY[current_setting('pdos.tenant_id',true), current_setting('pdos.actor_id',true),
    current_setting('pdos.requester_id',true),current_setting('pdos.category_id',true)]"""


def native_context():
    return literal_column(
        f"CASE WHEN {_ORDINARY_RR} THEN to_jsonb({_SCOPE} || {_FORMAT}) END",
        type_=JSONB,
    )


_EXPORT = text(f"""
    SELECT pg_export_snapshot(), transaction_timestamp(), {_SCOPE}, {_FORMAT}
    WHERE {_ORDINARY_RR} AND NOT EXISTS (
        SELECT 1 FROM grants WHERE tenant_id = current_setting('pdos.tenant_id')::uuid
          AND expires_at BETWEEN transaction_timestamp() AND statement_timestamp()
    )""")
_BIND = text(f"""
    SELECT set_config('jit','off',true),set_config('pdos.tenant_id',:tenant,true),
           set_config('pdos.actor_id',:actor,true),
           set_config('pdos.requester_id',:requester,true),
           set_config('pdos.category_id',:category,true)
    WHERE {_ORDINARY_RR} AND {_FORMAT} = CAST(:formats AS text[])
""")


def collect(session, keys, read):
    """Return materialized groups before the exporting transaction can finish."""
    scope = session.info.get("scope")

    def serial():
        return [read(session, key, None) for key in keys]

    if (
        len(keys) < 5
        or not session.info.get("read_snapshot")
        or not scope
        or scope[1] != scope[2]
        or not isinstance(session.get_bind(), Engine)
    ):
        return serial()
    exported = session.execute(_EXPORT).one_or_none()
    if exported is None or tuple(exported[2]) != tuple(str(v) if v else "" for v in scope):
        return serial()
    identity, as_of, (tenant, actor, requester, category), formats = exported
    if not fullmatch(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+", identity):
        raise RuntimeError("Invalid PostgreSQL snapshot identifier")
    pool = _pool(session.get_bind().url)

    pending = SimpleQueue()

    def run(key):
        with pool.begin() as conn:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            # PostgreSQL's SET TRANSACTION SNAPSHOT grammar takes a string literal.
            conn.exec_driver_sql(f"SET TRANSACTION SNAPSHOT '{identity}'")
            bound = conn.execute(
                _BIND,
                {
                    "tenant": tenant,
                    "actor": actor,
                    "requester": requester,
                    "category": category,
                    "formats": formats,
                },
            ).one_or_none()
            if bound is None:
                return None
            rows = [read(conn, key, as_of)]
            while True:
                try:
                    key = pending.get_nowait()
                except Empty:
                    return rows
                rows.append(read(conn, key, as_of))

    # Review due dates use transaction_timestamp(), so knowledge always stays
    # on the exporting connection. The graph contains only registered business edges.
    has_knowledge = "knowledge" in keys
    worker_keys = [key for key in keys if key != "knowledge"]
    for key in worker_keys[_WORKERS:]:
        pending.put(key)
    futures = [_EXECUTOR.submit(run, key) for key in worker_keys[:_WORKERS]]
    try:
        result = [read(session, "knowledge", None)] if has_knowledge else []
        batches = [f.result() for f in futures]
        if all(batch is not None for batch in batches):
            return result + [row for batch in batches for row in batch]
    except OperationalError:
        # A read replica, constrained pool, or router may reject snapshot import.
        # Reissue these side-effect-free reads on the caller's authorized connection.
        pass
    finally:
        for future in futures:
            future.cancel()
        wait(futures)
    return serial()
