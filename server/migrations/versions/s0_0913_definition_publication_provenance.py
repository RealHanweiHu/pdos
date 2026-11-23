"""Preserve original G0 provenance while publishing only its unchanged fixed content."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0910_definition_freeze import NEW_PUBLICATION

revision = "s0_0913"
down_revision = "s0_0912"
branch_labels = depends_on = None

ANCHOR = " payload=to_jsonb(NEW);"
PUBLICATION = (
    "\n IF TG_TABLE_NAME='definition_revisions' AND TG_OP='UPDATE' THEN\n"
    + NEW_PUBLICATION.replace(
        "THEN RETURN NEW;",
        "THEN PERFORM assert_definition_signoff(NEW.tenant_id,NEW.id); RETURN NULL;",
    )
    + "\n END IF;"
)


def upgrade():
    ordinary_owner()
    _function("m3_derivation_scope_atom()", ANCHOR, ANCHOR + PUBLICATION)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM definition_signoffs "
            "WHERE operation='product.definition.publish')"
        )
        .scalar()
    ):
        raise RuntimeError(
            "Restore a pre-publication backup before removing publication provenance"
        )
    ordinary_owner()
    _function("m3_derivation_scope_atom()", ANCHOR + PUBLICATION, ANCHOR)
    op.execute("SET LOCAL ROLE NONE")
