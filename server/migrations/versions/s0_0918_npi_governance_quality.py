"""Admit qualified stage setup and count human changes by stable work identity."""

# ruff: noqa: E501 -- complete SQL predicates.
from alembic import op

from migrations.schema_s0_0874 import FACTS
from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = 's0_0918'
down_revision = 's0_0917'
branch_labels = depends_on = None

OLD = 'AND h.subject_id=r.subject_id AND h.created_at>r.created_at AND h.id<>r.id'
NEW = 'AND (h.subject_id=r.subject_id OR public.npi_manual_change(r.tenant_id,r.id,h.id)) AND h.created_at>r.created_at AND h.id<>r.id'


def upgrade():
    ordinary_owner()
    op.execute("""CREATE POLICY npi_automatic_stage_setup ON public.project_governance_events FOR INSERT TO pdos_next_app WITH CHECK(
 tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
 AND operation IN ('work.stage.adopt','work.stage.milestone.bind') AND confirmation_id IS NULL
 AND actor_id=public.scope_actor() AND public.category_access(tenant_id,category_id,true)
 AND EXISTS(SELECT 1 FROM principals a WHERE a.tenant_id=project_governance_events.tenant_id AND a.id=public.scope_actor() AND a.active AND a.kind='agent')
 AND EXISTS(SELECT 1 FROM projects p WHERE p.tenant_id=project_governance_events.tenant_id AND p.id=project_governance_events.project_id
  AND p.category_id=project_governance_events.category_id AND p.product_id=project_governance_events.product_id
  AND p.owner_id=project_governance_events.owner_id AND p.owner_id=public.scope_requester() AND p.visibility=project_governance_events.visibility))""")
    op.execute(r"""
CREATE FUNCTION public.npi_manual_change(t uuid, before_receipt uuid, after_receipt uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT EXISTS(
  SELECT 1 FROM action_receipts r JOIN action_receipts h ON h.tenant_id=r.tenant_id
  WHERE r.tenant_id=t AND r.id=before_receipt AND h.id=after_receipt
  AND r.category_id=h.category_id AND r.product_id=h.product_id AND r.subject_type=h.subject_type
  AND (
   (r.subject_type='work_task' AND h.operation IN ('work.task.revise','work.task.assign') AND EXISTS(
    SELECT 1 FROM work_task_versions a JOIN work_task_versions b
     ON b.tenant_id=a.tenant_id AND b.project_id=a.project_id AND b.task_id=a.task_id
    WHERE a.tenant_id=t AND a.id=r.subject_id AND b.id=h.subject_id AND b.revision>a.revision))
   OR (r.subject_type='plan_revision' AND h.operation='work.plan.apply' AND EXISTS(
    SELECT 1 FROM plan_revisions a JOIN plan_revisions b
     ON b.tenant_id=a.tenant_id AND b.project_id=a.project_id
    WHERE a.tenant_id=t AND a.id=r.subject_id AND b.id=h.subject_id AND b.revision>a.revision))
   OR (r.subject_type='project_governance' AND h.operation='work.stage.milestone.bind' AND EXISTS(
    SELECT 1 FROM project_governance_events a JOIN project_governance_events b
     ON b.tenant_id=a.tenant_id AND b.project_id=a.project_id
    WHERE a.tenant_id=t AND a.id=r.subject_id AND b.id=h.subject_id AND b.revision>a.revision
     AND a.body->'bindings' IS DISTINCT FROM b.body->'bindings'))
  )
 );
$$;
REVOKE ALL ON FUNCTION public.npi_manual_change(uuid,uuid,uuid) FROM PUBLIC;
""")
    _function(FACTS, OLD, NEW)
    op.execute('SET LOCAL ROLE NONE')


def downgrade():
    ordinary_owner()
    _function(FACTS, NEW, OLD)
    op.execute('DROP FUNCTION public.npi_manual_change(uuid,uuid,uuid)')
    op.execute('DROP POLICY npi_automatic_stage_setup ON public.project_governance_events')
    op.execute('SET LOCAL ROLE NONE')
