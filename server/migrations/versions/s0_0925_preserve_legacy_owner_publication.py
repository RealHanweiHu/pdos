"""Preserve the existing administrative import while adding signed sealed publication."""

from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0910_definition_freeze import NEW_PUBLICATION, OLD_PUBLICATION

revision = "s0_0925"
down_revision = "s0_0924"
branch_labels = depends_on = None


def upgrade():
    # 0910 replaced the old administrative unsealed-snapshot import as well as
    # adding the new sealed G0 transition. Preserve that existing owner-only
    # caller. The application role cannot assume this role, and its controlled
    # publication function still requires the complete named signoff atom.
    _function(
        "protect_fixed_definition()",
        NEW_PUBLICATION,
        OLD_PUBLICATION + "\n" + NEW_PUBLICATION,
    )


def downgrade():
    _function(
        "protect_fixed_definition()",
        OLD_PUBLICATION + "\n" + NEW_PUBLICATION,
        NEW_PUBLICATION,
    )
