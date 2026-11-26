"""Index the approval lookup used by project and product RLS."""

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0950"
down_revision = "s0_0949"
branch_labels = None
depends_on = None


def upgrade():
    ordinary_owner()
    op.create_index(
        "search_g0_approved_reviewer",
        "proposal_decisions",
        ["tenant_id", "category_id", "decided_by"],
        postgresql_where=text("outcome='approved'"),
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.drop_index("search_g0_approved_reviewer", table_name="proposal_decisions")
    op.execute("SET LOCAL ROLE NONE")
