"""Match the tracking table's category foreign key to the common scoped ORM schema."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0965"
down_revision = "s0_0964"
branch_labels = depends_on = None

CONSTRAINT = "fk_project_tracking_entries_category"


def upgrade():
    ordinary_owner()
    op.create_foreign_key(
        CONSTRAINT, "project_tracking_entries", "categories",
        ["tenant_id", "category_id"], ["tenant_id", "id"],
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.drop_constraint(CONSTRAINT, "project_tracking_entries", type_="foreignkey")
    op.execute("SET LOCAL ROLE NONE")
