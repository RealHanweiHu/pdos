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
