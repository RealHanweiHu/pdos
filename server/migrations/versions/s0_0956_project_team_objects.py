"""Project members read their project's G0 model and definition and its task basis (P229)."""

from alembic import op

from migrations.schema_s0_0956 import DOWN_SQL, NEW_KIND_ROWS, UP_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0956"
down_revision = "s0_0955"
branch_labels = depends_on = None


def execute(statements):
    for statement in statements:
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})


def upgrade():
    ordinary_owner()
    execute(UP_SQL)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    if op.get_bind().exec_driver_sql(NEW_KIND_ROWS).scalar():
        raise RuntimeError("Task basis shared with project members exists; preserve it first")
    execute(DOWN_SQL)
    op.execute("SET LOCAL ROLE NONE")
