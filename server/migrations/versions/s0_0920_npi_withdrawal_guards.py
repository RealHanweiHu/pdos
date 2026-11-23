"""Check withdrawal consumers and retain every instantiated stage predecessor."""

# ruff: noqa: E501 -- complete SQL predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0919_npi_run_withdrawal import SQL

revision = 's0_0920'
down_revision = 's0_0919'
branch_labels = depends_on = None

BLOCK = SQL.split(" IF NEW.body->>'withdraw_plan_id' IS NOT NULL THEN\n",1)[1].split(' RETURN NULL;',1)[0]
ALIASED = BLOCK.replace(' v ', ' x ').replace('v.', 'x.')
BASELINE = "OR EXISTS(SELECT 1 FROM project_governance_events e WHERE e.tenant_id=NEW.tenant_id AND e.project_id=p.id AND e.operation='work.baseline.approve')"
CONSUMERS = "OR EXISTS(SELECT 1 FROM work_forecast_refreshes f WHERE f.tenant_id=NEW.tenant_id AND f.project_id=p.id AND f.plan_id::text=NEW.body->>'withdraw_plan_id')"
ANCHOR = "THEN RAISE EXCEPTION 'Task revision would uncover an active plan outcome' USING ERRCODE='23514'; END IF;"
TASK_CONSUMERS = """
  IF EXISTS(SELECT 1 FROM discussion_threads d WHERE d.tenant_id=NEW.tenant_id AND d.project_id=p.id AND d.subject_type='work_task' AND d.subject_id=v.task_id)
   OR EXISTS(SELECT 1 FROM work_commitment_versions w WHERE w.tenant_id=NEW.tenant_id AND w.task_id=v.task_id)
   OR EXISTS(SELECT 1 FROM project_status_updates u WHERE u.tenant_id=NEW.tenant_id AND u.project_id=p.id AND u.command #> '{envelope,payload,task_refs}' @> jsonb_build_array(jsonb_build_object('id',v.task_id)))
   OR EXISTS(SELECT 1 FROM project_governance_events e WHERE e.tenant_id=NEW.tenant_id AND e.project_id=p.id AND e.review->'follow_ups' @> jsonb_build_array(jsonb_build_object('task',jsonb_build_object('id',v.task_id))))
  THEN RAISE EXCEPTION 'Human task consumers prevent generated task withdrawal' USING ERRCODE='23514'; END IF;
"""
DEPENDENCIES = r"""
CREATE FUNCTION public.assert_work_dependency_chain(t uuid, project uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE p projects;
BEGIN
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=project;
 IF p.framework_id IS NOT NULL AND EXISTS(
  SELECT 1 FROM project_tasks planned WHERE planned.tenant_id=t AND planned.project_id=p.id AND planned.plan_id=p.current_plan_id
   AND EXISTS(SELECT 1 FROM work_task_versions born WHERE born.tenant_id=t AND born.project_id=p.id AND born.revision=1
    AND born.source_basis #>> '{npi_plan_task,plan_id}'=p.current_plan_id::text AND born.source_basis #>> '{npi_plan_task,key}'=planned.key)
   AND NOT EXISTS(SELECT 1 FROM work_task_currents c JOIN work_task_versions w ON w.tenant_id=c.tenant_id AND w.id=c.version_id
    WHERE w.tenant_id=t AND w.project_id=p.id AND w.state<>'cancelled'
     AND (w.source_basis #>> '{npi_plan_task,key}'=planned.key OR EXISTS(
      SELECT 1 FROM jsonb_array_elements(coalesce(w.source_basis->'merge_sources','[]'::jsonb)) proof
       WHERE proof #>> '{source_basis,npi_plan_task,key}'=planned.key)))
 ) THEN RAISE EXCEPTION 'Task maintenance cannot remove a checked stage predecessor' USING ERRCODE='23514'; END IF;
END $$;
REVOKE ALL ON FUNCTION public.assert_work_dependency_chain(uuid,uuid) FROM PUBLIC;
"""


def upgrade():
    ordinary_owner()
    _function('assert_planning_withdrawal()', BLOCK, ALIASED.replace(BASELINE, BASELINE+'\n   '+CONSUMERS))
    _function('assert_planning_withdrawal()', 'original.agent_run_id<>run.id', 'original.agent_run_id IS DISTINCT FROM run.id')
    _function('assert_planning_withdrawal()', ' END LOOP;\n FOR item IN SELECT value FROM jsonb_array_elements', TASK_CONSUMERS+' END LOOP;\n FOR item IN SELECT value FROM jsonb_array_elements')
    op.execute(DEPENDENCIES)
    _function('assert_work_revision(uuid,uuid)', ANCHOR, ANCHOR+'\n PERFORM public.assert_work_dependency_chain(t,p.id);')
    op.execute('SET LOCAL ROLE NONE')


def downgrade():
    ordinary_owner()
    _function('assert_work_revision(uuid,uuid)', ANCHOR+'\n PERFORM public.assert_work_dependency_chain(t,p.id);', ANCHOR)
    op.execute('DROP FUNCTION public.assert_work_dependency_chain(uuid,uuid)')
    _function('assert_planning_withdrawal()', TASK_CONSUMERS+' END LOOP;\n FOR item IN SELECT value FROM jsonb_array_elements', ' END LOOP;\n FOR item IN SELECT value FROM jsonb_array_elements')
    _function('assert_planning_withdrawal()', 'original.agent_run_id IS DISTINCT FROM run.id', 'original.agent_run_id<>run.id')
    _function('assert_planning_withdrawal()', ALIASED.replace(BASELINE, BASELINE+'\n   '+CONSUMERS), BLOCK)
    op.execute('SET LOCAL ROLE NONE')
