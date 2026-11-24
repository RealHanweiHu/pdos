"""A person may add a message to their own Run while it is still working (P180).

``agent_run_inputs`` so far took an ordinary input only while the Run waited for an
answer. A mid-run message is a second kind of committed human input: ``type`` is
``steer``, the body is the text alone, and the Run must be queued or running. The model
node reads it from this table at the start of its next turn; nothing is signalled. Every
other rule of the guard (current Human, own Run and Session, append-only rows, the
adoption proof) is unchanged, and an ordinary answer can no longer carry the ``steer``
type or key prefix.
"""

# ruff: noqa: E501 -- The applied SQL literal stays byte-identical.

from alembic import op

from migrations.schema_s0_0747 import SCHEMA_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0945"
down_revision = "s0_0944"
branch_labels = depends_on = None

PREVIOUS = next(
    sql for sql in SCHEMA_SQL if "FUNCTION public.kernel_input_insert_guard()" in sql
).replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
ANCHOR = " ELSE\n  IF NEW.answers->>'type'='category_adopted' OR "
STEER = """ ELSIF NEW.answers->>'type'='steer' THEN
  IF run.state NOT IN ('queued','running') OR NEW.idempotency_key NOT LIKE 'steer:%'
   OR (NEW.answers-ARRAY['type','text'])<>'{}'::jsonb
   OR jsonb_typeof(NEW.answers->'text') IS DISTINCT FROM 'string'
   OR NOT (length(btrim(NEW.answers->>'text')) BETWEEN 1 AND 8000) THEN
   RAISE EXCEPTION 'A mid-run message requires a working Run and its text alone' USING ERRCODE='23514'; END IF;
"""
assert PREVIOUS.count(ANCHOR) == 1
CURRENT = PREVIOUS.replace(
    ANCHOR, STEER + ANCHOR + "NEW.idempotency_key LIKE 'steer:%' OR ",
)


def upgrade():
    ordinary_owner()
    op.execute(CURRENT)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("LOCK TABLE agent_run_inputs IN ACCESS EXCLUSIVE MODE")
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM agent_run_inputs WHERE answers->>'type'='steer')"
        )
        .scalar_one()
    ):
        raise RuntimeError("Mid-run messages exist; preserve them instead of downgrading")
    op.execute(PREVIOUS)
    op.execute("SET LOCAL ROLE NONE")
