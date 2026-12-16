"""The `storage_schema.py` copies of database functions are not the live functions (D890).

Migrations install and change functions from their own frozen text (`migrations/schema_s0_*`,
then each later migration). The `storage_schema.py` modules keep a second copy for tests and
helpers, and later migrations have moved some live functions on without touching the copy.
Editing a copy therefore changes nothing in a database (D883 did this for a knowledge guard).

This test pins the gap: every function a copy defines either equals the live one in a database
migrated to head, or is listed in SUPERSEDED with the digest of the copy as it stands. Editing a
copy without a migration changes that digest and fails here; a copy that catches up must leave
the list. A text assertion on a listed copy says nothing about the live function: assert on
`pg_proc` instead.
"""

import hashlib
import importlib
import inspect
import re
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
CREATE = re.compile(
    r"CREATE (?:OR REPLACE )?FUNCTION\s+(?:public\.)?\"?(\w+)\"?\s*\(.*?\)\s*RETURNS.*?AS\s+"
    r"(\$\w*\$)(.*?)\2",
    re.S | re.I,
)

# module -> function -> digest of the copy; the live function was moved on by a later migration
# (by text replacement on the installed definition, so the copy was never touched). 2026-12-08,
# database at s0_0982.
AUTOMATIONS = "pdos_next.domain.automations.storage_schema"
WORK = "pdos_next.domain.projects.work.storage_schema"
WAIT = "pdos_next.domain.projects.external_wait.storage_schema"
SUPPLY = "pdos_next.domain.manufacturing.supply_commitments.storage_schema"
RELEASE = "pdos_next.domain.manufacturing.release.storage_schema"
SUPERSEDED = {
    # D982 (s0_1025, s0_1027): whole-run undo may delete the pointer. The copies come from the
    # shared Current-guard template the other ledgers still use, so they stay as they were.
    SUPPLY: {"protect_supply_commitment_current": "65dfd1a56bafe6d0"},
    RELEASE: {"protect_release_current": "64bc25258cb4e757"},
    # Automatic triggers (schedule, domain event, relative milestone) and their service grant.
    AUTOMATIONS: {
        "assert_automation_version": "13c47cb2311d9ec9",
        "assert_automation_occurrence": "7cf6793d33f4642e",
        "require_automation_current": "15f7314c2a01c7f3",
    },
    WAIT: {"assert_external_wait": "172f6dbf79187acb"},  # s0_0974 waits on a task
    WORK: {
        "assert_work_task": "f393fed113440e60",  # s0_0972, s0_0976, s0_0979 (schedule)
        "assert_work_management_members": "1d74c2ce25656be4",  # NPI automatic work, s0_0917+
        "assert_work_management_write": "5996bf8a73e9f69f",
        "protect_work_confirmation": "b72f3a9890f92921",
        "require_work_confirmation": "7ff0cc138bab37f3",
        "protect_work_receipt": "52839eba65dd488a",
        "protect_work_member": "99291d712026cbb0",
        "require_work_member": "159df7a5cafb2668",
        # s0_0987/s0_0988 (P251 D821, P270): any active project member may post the update.
        "assert_project_status_update": "4c7a86edfb7eb590",
    },
}


def _normal(body):
    return re.sub(r"\s+", " ", body).strip()


def _digest(body):
    return hashlib.sha256(_normal(body).encode()).hexdigest()[:16]


def _sql_texts(module):
    """Every SQL text the module publishes without arguments (constants and zero-arg builders)."""
    for name, value in vars(module).items():
        if name.startswith("_"):
            continue
        values = value if isinstance(value, (tuple, list)) else (value,)
        if inspect.isfunction(value) and value.__module__ == module.__name__:
            parameters = inspect.signature(value).parameters.values()
            if any(p.default is p.empty for p in parameters):
                continue
            produced = value()
            values = produced if isinstance(produced, (tuple, list)) else (produced,)
        yield from (item for item in values if isinstance(item, str))


def copies():
    found = {}
    for path in sorted((ROOT / "pdos_next").rglob("storage_schema.py")):
        name = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        module = importlib.import_module(name)
        for sql in _sql_texts(module):
            for function, _tag, body in CREATE.findall(sql):
                found.setdefault(name, {}).setdefault(function, set()).add(_normal(body))
    return found


def test_storage_schema_copies_match_the_live_functions_or_are_listed(engines):
    admin, _app, _auth = engines
    with admin.connect() as connection:
        live = {}
        for name, source in connection.execute(
            text(
                "SELECT p.proname, p.prosrc FROM pg_proc p JOIN pg_namespace n "
                "ON n.oid = p.pronamespace WHERE n.nspname = 'public'"
            )
        ):
            live.setdefault(name, set()).add(_normal(source))
    defined, differing = copies(), {}
    for module, functions in defined.items():
        for function, bodies in functions.items():
            apart = sorted(body for body in bodies if body not in live.get(function, ()))
            if apart:
                differing[f"{module}.{function}"] = _digest("\n".join(apart))
    listed = {
        f"{module}.{function}": digest
        for module, functions in SUPERSEDED.items()
        for function, digest in functions.items()
    }
    unlisted = {name: d for name, d in differing.items() if listed.get(name) != d}
    assert not unlisted, (
        "A storage_schema copy differs from the live function and is not listed (or was edited "
        "since it was listed). Change the database with a migration; the copy is not the live "
        f"function: {unlisted}"
    )
    caught_up = sorted(set(listed) - set(differing))
    assert not caught_up, f"Listed copies now match or are gone; drop them: {caught_up}"
