"""Walkthrough N5 / M8: a closed project's plan no longer occupies shared resources.

``planning_resource_windows`` counted the current plan of every other project in the
tenant, closed ones included, so a project closed weeks ago still showed up as a
resource conflict (and in team load) for active projects. Only active projects'
plans count now; confirmed actual occupancies are unchanged.
"""

from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1024"
down_revision = "s0_1023"
branch_labels = depends_on = None

SIGNATURE = "planning_resource_windows(uuid,uuid,uuid,text)"
BEFORE = "WHERE other.tenant_id=t AND other.id<>p AND d->>'kind'=resource_kind"
AFTER = (
    "WHERE other.tenant_id=t AND other.id<>p AND other.status='active'"
    " AND d->>'kind'=resource_kind"
)


def upgrade():
    _function(SIGNATURE, BEFORE, AFTER)


def downgrade():
    _function(SIGNATURE, AFTER, BEFORE)
