"""Verify the precise additional authorship members of a confirmed work receipt."""

# ruff: noqa: E501 -- exact installed SQL predicate replacements.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0927"
down_revision = "s0_0926"
branch_labels = depends_on = None

CHANGES = (
    ("OR r.result IS DISTINCT FROM expected_result", "OR r.result IS DISTINCT FROM (expected_result || CASE WHEN npi_candidate_receipt(t,r.id,(r.result->>'writer_id')::uuid) THEN jsonb_build_object('origin','ai_draft','adoption_id',r.result->>'adoption_id','writer_id',r.result->>'writer_id','confirmed_by',r.result->>'confirmed_by') ELSE '{}'::jsonb END)"),
    ("OR r.run_id IS NOT NULL OR r.agent_run_id IS NOT NULL THEN", "OR r.run_id IS NOT NULL OR (r.agent_run_id IS NOT NULL AND NOT npi_candidate_receipt(t,r.id,(r.result->>'writer_id')::uuid)) THEN"),
)
PLAN_BEFORE = "OR NOT public.npi_automatic_receipt(NEW.tenant_id,NEW.id,p.project_id,NEW.operation)"
PLAN_AFTER = "OR NOT (public.npi_automatic_receipt(NEW.tenant_id,NEW.id,p.project_id,NEW.operation) OR npi_candidate_receipt(NEW.tenant_id,NEW.id,(NEW.result->>'writer_id')::uuid))"


def upgrade():
    ordinary_owner()
    for before, after in CHANGES:
        _function("assert_work_management_members(uuid,uuid,text)", before, after)
    _function("assert_npi_automatic_plan()", PLAN_BEFORE, PLAN_AFTER)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM project_plan_adoptions)").scalar():
        raise RuntimeError("Preserve adopted work authorship before removing its receipt proof")
    ordinary_owner()
    _function("assert_npi_automatic_plan()", PLAN_AFTER, PLAN_BEFORE)
    for before, after in reversed(CHANGES):
        _function("assert_work_management_members(uuid,uuid,text)", after, before)
    op.execute("SET LOCAL ROLE NONE")
