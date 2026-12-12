"""D50 offline selection, applied to collected nodes (including fixture dependencies)."""

import ast
import inspect
import re
import textwrap
from functools import cache
from uuid import UUID

import pytest

DB_FIXTURES = {"engines", "private_engines", "browser_seed_authorization"}
LOCAL_TEMPORAL = (
    "tests/workflows/test_xiaopai_upgrade.py::"
    "test_old_wait_resumes_on_new_worker_and_both_histories_replay"
)


def pytest_make_parametrize_id(config, val, argname):
    # xdist compares node IDs from separate processes. UUIDs and generated Office
    # ZIP headers can differ at collection time; pytest numbers duplicate IDs.
    if isinstance(val, UUID) or (
        isinstance(val, str)
        and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", val, re.I)
    ):
        return f"{argname}-uuid"
    if isinstance(val, bytes) and val.startswith(b"PK\x03\x04"):
        return f"{argname}-zip"
    return None


@cache
def dynamic_dependencies(function):
    if "getfixturevalue" not in getattr(getattr(function, "__code__", None), "co_names", ()):
        return ()
    source = ast.parse(textwrap.dedent(inspect.getsource(function)))
    return tuple(
        n.args[0].value
        for n in ast.walk(source)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "getfixturevalue"
        and n.args
        and isinstance(n.args[0], ast.Constant)
        and isinstance(n.args[0].value, str)
    )


def needs_service(item):
    if item.nodeid == LOCAL_TEMPORAL:
        return True
    # These skipif marks guard real local services, even when an opt-in is set.
    for mark in item.iter_markers("skipif"):
        reason = str(mark.kwargs.get("reason", "")).lower()
        if any(
            word in reason for word in ("temporal", "guarded pg", "postgresql", "pg16", "pdos_test")
        ):
            return True
    names = [*item.fixturenames, *dynamic_dependencies(item.obj)]
    seen = set()
    while names:
        name = names.pop()
        if name in DB_FIXTURES:
            return True
        if name in seen:
            continue
        seen.add(name)
        defs = item._fixtureinfo.name2fixturedefs.get(name)
        if defs is None:
            defs = item.session._fixturemanager.getfixturedefs(name, item)
        if defs:
            names.extend(defs[-1].argnames)
            names.extend(dynamic_dependencies(defs[-1].func))
    return False


def pytest_collection_modifyitems(config, items):
    kept, removed = [], []
    for item in items:
        (removed if needs_service(item) else kept).append(item)
    items[:] = kept
    config.hook.pytest_deselected(items=removed)


def pytest_sessionstart(session):
    # D50 also forbade live PostgreSQL connections in its pure-logic shard.
    import psycopg

    def offline(*args, **kwargs):
        pytest.fail("Offline test attempted a PostgreSQL connection")

    psycopg.connect = offline
