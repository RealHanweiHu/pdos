"""A later reassignment releases the original promise's outstanding obligation."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0933"
down_revision = "s0_0932"
branch_labels = depends_on = None

BEFORE = "OR task.state='cancelled'"
AFTER = BEFORE + """
  OR EXISTS(SELECT 1 FROM work_task_versions changed
    WHERE changed.tenant_id=t AND changed.project_id=v.project_id
      AND changed.task_id=v.task_id AND changed.action='assign'
      AND changed.revision>promise.task_revision)"""
HANDOVER = "AND (r.state IS NULL OR r.state<>'fulfilled')"
RELEASED_HANDOVER = HANDOVER + """
   AND NOT EXISTS(SELECT 1 FROM work_task_versions changed
     JOIN work_commitment_versions promise ON promise.tenant_id=c.tenant_id
       AND promise.id=c.version_id
     WHERE changed.tenant_id=t AND changed.project_id=project
       AND changed.task_id=c.task_id AND changed.action='assign'
       AND changed.revision>promise.task_revision)"""


def upgrade():
    ordinary_owner()
    _function("assert_work_commitment_review(uuid,uuid)", BEFORE, AFTER)
    _function("project_handover_items_of(uuid,uuid,uuid)", HANDOVER, RELEASED_HANDOVER)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function("assert_work_commitment_review(uuid,uuid)", AFTER, BEFORE)
    _function("project_handover_items_of(uuid,uuid,uuid)", RELEASED_HANDOVER, HANDOVER)
    op.execute("SET LOCAL ROLE NONE")
