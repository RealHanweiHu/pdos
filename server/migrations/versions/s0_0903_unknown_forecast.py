"""Preserve unknown forecasts when an applied plan still has an earlier estimate."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0900_work_time_projection import CURRENT_FORECAST, ORIGINAL_FORECAST

revision = "s0_0903"
down_revision = "s0_0902"
branch_labels = depends_on = None


def _replace(before, after):
    ordinary_owner()
    connection = op.get_bind()
    definition = connection.exec_driver_sql(
        "SELECT pg_get_functiondef('work_execution_times(uuid,uuid)'::regprocedure)"
    ).scalar_one()
    if definition.count(before) != 1:
        raise RuntimeError("Unexpected execution-time projection")
    connection.exec_driver_sql(definition.replace(before, after, 1))
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    _replace(ORIGINAL_FORECAST, CURRENT_FORECAST)


def downgrade():
    _replace(CURRENT_FORECAST, ORIGINAL_FORECAST)
