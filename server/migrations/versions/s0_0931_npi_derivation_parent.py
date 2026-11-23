"""Bound derivation proof recursion and index the exact root receipt lookup."""

# ruff: noqa: E501 -- exact installed SQL proof anchors.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0931"
down_revision = "s0_0930"
branch_labels = depends_on = None

ANCHOR = "IF v.id IS NULL OR retained.id IS NULL THEN RETURN false; END IF;"
BOUNDED = ANCHOR + "\n IF v.command #>> '{envelope,payload,action}' IS DISTINCT FROM 'cancel' OR retained.command #>> '{envelope,payload,action}' IS DISTINCT FROM 'merge' THEN RETURN false; END IF;"


def upgrade():
    ordinary_owner()
    _function("npi_derived_receipt(uuid,uuid,uuid,text)", ANCHOR, BOUNDED)
    op.create_index("ix_work_derivation_parent", "project_work_derivations",
                    ["tenant_id", "parent_receipt_id"])
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.drop_index("ix_work_derivation_parent", table_name="project_work_derivations")
    _function("npi_derived_receipt(uuid,uuid,uuid,text)", BOUNDED, ANCHOR)
    op.execute("SET LOCAL ROLE NONE")
