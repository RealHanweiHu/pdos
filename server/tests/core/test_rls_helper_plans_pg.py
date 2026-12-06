"""Row-policy helpers keep a generic plan (s0_0975, D829 performance).

CREATE OR REPLACE FUNCTION resets a function's settings. A migration that redefines one of
these helpers must restore `plan_cache_mode = force_generic_plan`, or every row-policy read
goes back to planning the helper's query per call (~3 ms instead of 0.05 ms).
"""

import importlib

from sqlalchemy import text

FUNCTIONS = importlib.import_module(
    "migrations.versions.s0_0975_rls_helper_generic_plans"
).FUNCTIONS


def test_row_policy_helpers_use_a_generic_plan(engines):
    admin, _app, _auth = engines
    with admin.connect() as connection:
        settings = {
            signature: connection.scalar(
                text("SELECT proconfig FROM pg_proc WHERE oid = to_regprocedure(:s)"),
                {"s": "public." + signature},
            )
            for signature in FUNCTIONS
        }
    missing = [
        signature
        for signature, config in settings.items()
        if "plan_cache_mode=force_generic_plan" not in (config or [])
    ]
    assert not missing, f"redefined without plan_cache_mode: {missing}"


def test_row_policies_work_out_category_access_once_per_query(engines):
    """D833 (s0_0977): a policy that calls category_access(...) runs it for every row it
    filters. Write category_access_in(tenant, category, (SELECT category_access_scope([w])))
    instead; the scope is then computed once per query."""
    admin, _app, _auth = engines
    with admin.connect() as connection:
        per_row = connection.execute(text(r"""
            SELECT c.relname || '.' || p.polname
            FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
            WHERE coalesce(pg_get_expr(p.polqual, p.polrelid), '')
               || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '')
               ~ '(^|[^\w.])(public\.)?category_access\('
            ORDER BY 1
        """)).scalars().all()
        scope = connection.scalar(text(
            "SELECT proconfig FROM pg_proc"
            " WHERE oid = to_regprocedure('public.category_access_scope(boolean)')"
        ))
    assert not per_row, f"policies calling category_access per row: {per_row}"
    assert "plan_cache_mode=force_generic_plan" in (scope or [])
