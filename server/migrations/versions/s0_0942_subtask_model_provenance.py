"""Verify isolated reads against their own immutable model ledger identity."""

from alembic import op

from migrations.schema_s0_0830 import REPAIRED_GUARD as PREVIOUS
from migrations.versions.s0_0778_native_pilot import ordinary_owner, require_functions

revision = "s0_0942"
down_revision = "s0_0941"
branch_labels = None
depends_on = None

GUARD = PREVIOUS.replace(
    " expected jsonb; request jsonb;", " model_facts jsonb; expected jsonb; request jsonb;"
).replace(
    " IF m.id IS NULL OR m.id=NEW.id",
    """ IF r.versions->'subtask_routing'='1'::jsonb
    AND isolation IN ('extract','assistant_extract','assistant_compare') THEN
  model_facts=r.versions->'subtask_models'->isolation;
 ELSE
  model_facts=r.versions;
 END IF;
 IF m.id IS NULL OR m.id=NEW.id""",
).replace("r.versions->'model_version'", "model_facts->'model_version'").replace(
    "r.versions->'model_route_digest'", "model_facts->'model_route_digest'"
)


def install(previous, updated):
    ordinary_owner()
    connection = op.get_bind()
    require_functions(connection, {"kernel_read_guard()": previous})
    connection.exec_driver_sql(updated, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    install(PREVIOUS, GUARD)


def downgrade():
    install(GUARD, PREVIOUS)
