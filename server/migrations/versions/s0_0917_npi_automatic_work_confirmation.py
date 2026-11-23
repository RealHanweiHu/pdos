"""Retain the common work receipt atom for limited qualified automatic actions."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0917"
down_revision = "s0_0916"
branch_labels = depends_on = None

BEFORE = "IF v.operation NOT IN ('work.task.create','work.external_wait.record') THEN"
AFTER = (
    "IF v.operation NOT IN ('work.task.create','work.external_wait.record') "
    "AND NOT public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation) THEN"
)


def upgrade():
    ordinary_owner()
    _function("assert_work_management_members(uuid,uuid,text)", BEFORE, AFTER)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function("assert_work_management_members(uuid,uuid,text)", AFTER, BEFORE)
    op.execute("SET LOCAL ROLE NONE")
