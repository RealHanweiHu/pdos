"""Carry fixed plan outcome coverage and responsible roles through a named merge."""

# ruff: noqa: E501 -- Exact installed SQL substitutions preserve prior guards.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0909"
down_revision = "s0_0908"
branch_labels = depends_on = None

OLD_MAPPING = "mapped.key=w.source_basis #>> '{npi_plan_task,key}'"
NEW_MAPPING = """(mapped.key=w.source_basis #>> '{npi_plan_task,key}'
          OR EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(w.source_basis->'merge_sources','[]'::jsonb)) proof
            WHERE mapped.key=proof #>> '{source_basis,npi_plan_task,key}'))"""
ANCHOR = (
    "  FOR required_key IN SELECT value->>'key' FROM jsonb_array_elements(source.body->'outcomes')"
)
ROLE_GUARD = """  IF source.source_basis ? 'npi_plan_task' AND NOT EXISTS(
    SELECT 1 FROM project_tasks source_task JOIN project_tasks target_task
      ON target_task.tenant_id=source_task.tenant_id AND target_task.project_id=source_task.project_id
    WHERE source_task.tenant_id=t AND source_task.project_id=v.project_id
      AND source_task.id::text=source.source_basis #>> '{npi_plan_task,task,id}'
      AND target_task.id::text=v.source_basis #>> '{npi_plan_task,task,id}'
      AND source_task.forecast->>'role'=target_task.forecast->>'role')
  THEN RAISE EXCEPTION 'Merge preserves the fixed plan responsible role' USING ERRCODE='23514'; END IF;
"""


def upgrade():
    ordinary_owner()
    _function("assert_work_revision(uuid,uuid)", OLD_MAPPING, NEW_MAPPING)
    _function("assert_named_work_merge(uuid,uuid)", ANCHOR, ROLE_GUARD + ANCHOR)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql("""
        SELECT EXISTS(SELECT 1 FROM work_task_versions
          WHERE jsonb_array_length(coalesce(source_basis->'merge_sources','[]'::jsonb))>0
          AND source_basis ? 'npi_plan_task')
    """)
        .scalar()
    ):
        raise RuntimeError("Restore a pre-merge backup before removing merged plan coverage")
    ordinary_owner()
    _function("assert_named_work_merge(uuid,uuid)", ROLE_GUARD + ANCHOR, ANCHOR)
    _function("assert_work_revision(uuid,uuid)", NEW_MAPPING, OLD_MAPPING)
    op.execute("SET LOCAL ROLE NONE")
