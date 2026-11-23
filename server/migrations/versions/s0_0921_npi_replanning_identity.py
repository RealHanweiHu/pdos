"""A fresh checked plan can replace cancelled work, preserving original identities."""

# ruff: noqa: E501 -- complete SQL consistency predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = 's0_0921'
down_revision = 's0_0920'
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute('DROP INDEX public.npi_work_task_key_once')
    op.execute("CREATE UNIQUE INDEX npi_work_task_key_once ON public.work_task_versions(tenant_id,project_id,(source_basis #>> '{npi_plan_task,plan_id}'),(source_basis #>> '{npi_plan_task,key}')) WHERE revision=1 AND source_basis ? 'npi_plan_task'")
    op.execute(r"""
CREATE FUNCTION public.require_npi_work_identity() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF NEW.revision<>1 OR NOT NEW.source_basis ? 'npi_plan_task' THEN RETURN NULL; END IF;
 IF EXISTS(SELECT 1 FROM work_task_currents c JOIN work_task_versions w ON w.tenant_id=c.tenant_id AND w.id=c.version_id
  WHERE w.tenant_id=NEW.tenant_id AND w.project_id=NEW.project_id AND w.task_id<>NEW.task_id AND w.state<>'cancelled'
   AND (w.source_basis #>> '{npi_plan_task,key}'=NEW.source_basis #>> '{npi_plan_task,key}' OR EXISTS(
    SELECT 1 FROM jsonb_array_elements(coalesce(w.source_basis->'merge_sources','[]'::jsonb)) proof
     WHERE proof #>> '{source_basis,npi_plan_task,key}'=NEW.source_basis #>> '{npi_plan_task,key}')))
 THEN RAISE EXCEPTION 'Checked work already has an active execution identity' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.require_npi_work_identity() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_work_identity AFTER INSERT ON public.work_task_versions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_npi_work_identity();
""")
    op.execute('SET LOCAL ROLE NONE')


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM work_task_versions WHERE revision=1 AND source_basis ? 'npi_plan_task' GROUP BY tenant_id,project_id,(source_basis #>> '{npi_plan_task,key}') HAVING count(*)>1)").scalar():
        raise RuntimeError('Restore a pre-replanning backup before removing retained replacement identities')
    ordinary_owner()
    op.execute('DROP TRIGGER npi_work_identity ON public.work_task_versions')
    op.execute('DROP FUNCTION public.require_npi_work_identity()')
    op.execute('DROP INDEX public.npi_work_task_key_once')
    op.execute("CREATE UNIQUE INDEX npi_work_task_key_once ON public.work_task_versions(tenant_id,project_id,(source_basis #>> '{npi_plan_task,key}')) WHERE revision=1 AND source_basis ? 'npi_plan_task'")
    op.execute('SET LOCAL ROLE NONE')
