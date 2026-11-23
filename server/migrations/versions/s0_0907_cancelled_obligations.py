"""Cancellation releases open work obligations while retaining their original facts."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0907"
down_revision = "s0_0906"
branch_labels = depends_on = None

HANDOVER = "x.state<>'completed'"
HANDOVER_RELEASED = "x.state NOT IN ('completed','cancelled')"
REVIEW = "OR task.body->>'assignee_id' IS DISTINCT FROM v.promisor_id::text"
REVIEW_RELEASED = "OR task.state='cancelled'\n  " + REVIEW


def upgrade():
    ordinary_owner()
    _function("project_handover_items_of(uuid,uuid,uuid)", HANDOVER, HANDOVER_RELEASED)
    _function("assert_work_commitment_review(uuid,uuid)", REVIEW, REVIEW_RELEASED)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql(
        "SELECT EXISTS(SELECT 1 FROM work_task_currents WHERE state='cancelled')"
    ).scalar():
        raise RuntimeError("Cancelled obligations exist, restore the prior backup before downgrade")
    ordinary_owner()
    _function("assert_work_commitment_review(uuid,uuid)", REVIEW_RELEASED, REVIEW)
    _function("project_handover_items_of(uuid,uuid,uuid)", HANDOVER_RELEASED, HANDOVER)
    op.execute("SET LOCAL ROLE NONE")
