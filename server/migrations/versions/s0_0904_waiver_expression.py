"""Repair the installed waiver JSON expression without changing its guards."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0904"
down_revision = "s0_0903"
branch_labels = depends_on = None

PREVIOUS = "(outcome.value-'stage')=(waiver->'outcome'-'stage')"
CORRECT = "(outcome.value-'stage')=((waiver->'outcome')-'stage')"


def upgrade():
    ordinary_owner()
    connection = op.get_bind()
    definition = connection.exec_driver_sql(
        "SELECT pg_get_functiondef('require_named_outcome_waiver()'::regprocedure)"
    ).scalar_one()
    if definition.count(PREVIOUS) == 1:
        connection.exec_driver_sql(definition.replace(PREVIOUS, CORRECT, 1))
    elif definition.count(CORRECT) != 1:
        raise RuntimeError("Unexpected named waiver guard")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    # s0_0901's corrected definition owns the same expression on fresh installs.
    pass
