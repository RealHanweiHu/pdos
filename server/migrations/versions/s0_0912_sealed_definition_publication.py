"""Allow only the exact named publication transition of a sealed G0 snapshot."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0910_definition_freeze import NEW_PUBLICATION

revision = "s0_0912"
down_revision = "s0_0911"
branch_labels = depends_on = None

OLD_SEAL = "  IF OLD.sealed THEN RAISE EXCEPTION 'M3 G0 definition sealed'; END IF;"
NEW_SEAL = " IF TG_OP='UPDATE' THEN\n" + NEW_PUBLICATION + "\n END IF;\n" + OLD_SEAL


def upgrade():
    ordinary_owner()
    _function("m3_sealed_definition_guard()", OLD_SEAL, NEW_SEAL)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql(
        "SELECT EXISTS(SELECT 1 FROM definition_signoffs "
        "WHERE operation='product.definition.publish')"
    ).scalar():
        raise RuntimeError("Restore a pre-publication backup before removing sealed publication")
    ordinary_owner()
    _function("m3_sealed_definition_guard()", NEW_SEAL, OLD_SEAL)
    op.execute("SET LOCAL ROLE NONE")
