"""Retain task splitting as an explicit cancellation into checked current work."""

# ruff: noqa: E501 -- complete SQL transition and coverage predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0929"
down_revision = "s0_0928"
branch_labels = depends_on = None

SQL = r"""
CREATE FUNCTION assert_work_split(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v work_task_versions; prior work_task_versions; child work_task_versions; birth work_task_versions;
 p projects; ref jsonb; declaration jsonb; key text; covered text[]='{}';
BEGIN
 SELECT * INTO STRICT v FROM work_task_versions WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=t AND id=v.previous_id;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=v.project_id;
 declaration=v.command #> '{envelope,payload}';
 IF jsonb_typeof(declaration->'split_into') IS DISTINCT FROM 'array'
  OR jsonb_array_length(declaration->'split_into') NOT BETWEEN 2 AND 20
  OR (SELECT count(DISTINCT value->>'id') FROM jsonb_array_elements(declaration->'split_into'))<>jsonb_array_length(declaration->'split_into')
  OR p.current_plan_id IS NULL OR p.framework_id IS NULL OR v.state<>'cancelled'
 THEN RAISE EXCEPTION 'Split needs distinct actual checked replacement work' USING ERRCODE='23514'; END IF;
 FOR ref IN SELECT value FROM jsonb_array_elements(declaration->'split_into') LOOP
  SELECT x.* INTO child FROM work_task_currents c JOIN work_task_versions x ON x.tenant_id=c.tenant_id AND x.id=c.version_id
   WHERE c.tenant_id=t AND c.project_id=p.id AND c.task_id::text=ref->>'id' AND c.revision::text=ref->>'revision';
  IF child.id IS NULL OR child.task_id=prior.task_id OR child.state='cancelled'
   OR child.source_basis #>> '{npi_plan_task,plan_id}' IS DISTINCT FROM p.current_plan_id::text
   OR NOT EXISTS(SELECT 1 FROM project_tasks planned WHERE planned.tenant_id=t AND planned.project_id=p.id AND planned.plan_id=p.current_plan_id
     AND planned.id::text=child.source_basis #>> '{npi_plan_task,task,id}')
  THEN RAISE EXCEPTION 'Split replacement must retain its exact current checked plan task' USING ERRCODE='23514'; END IF;
  IF v.actor_id<>v.requester_id THEN
   SELECT * INTO STRICT birth FROM work_task_versions WHERE tenant_id=t AND task_id=child.task_id AND revision=1;
   IF child.state NOT IN ('proposed','assigned')
    OR (child.actor_id<>v.actor_id AND NOT npi_candidate_receipt(t,child.receipt_id,v.actor_id))
    OR (birth.actor_id<>v.actor_id AND NOT npi_candidate_receipt(t,birth.receipt_id,v.actor_id))
   THEN RAISE EXCEPTION 'Automatic split protects accepted and human-maintained replacement work' USING ERRCODE='23514'; END IF;
  END IF;
  FOR key IN SELECT value->>'key' FROM jsonb_array_elements(child.body->'outcomes') WHERE value->'required'='true'::jsonb LOOP
   covered=array_append(covered,key);
  END LOOP;
 END LOOP;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(prior.body->'outcomes') original WHERE original->'required'='true'::jsonb AND NOT (original->>'key'=ANY(covered)))
 THEN RAISE EXCEPTION 'Split replacement work must cover all original required outcomes' USING ERRCODE='23514'; END IF;
END $$;
REVOKE ALL ON FUNCTION assert_work_split(uuid,uuid) FROM PUBLIC;
"""

CHANGES = (
    ("assert_work_revision(uuid,uuid)", "IF declaration->>'action'='cancel' THEN", "IF declaration->>'action' IN ('cancel','split') THEN\n  IF declaration->>'action'='split' THEN PERFORM assert_work_split(t,target); END IF;"),
    ("assert_work_revision(uuid,uuid)", "ELSE '{}'::jsonb END)", "ELSE '{}'::jsonb END || CASE WHEN declaration->>'action'='split' THEN jsonb_build_object('split_into',declaration->'split_into') ELSE '{}'::jsonb END)"),
    ("assert_npi_automatic_task()", "NOT IN ('edit','cancel')", "NOT IN ('edit','cancel','split')"),
)


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    for function, before, after in CHANGES:
        _function(function, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM work_task_versions WHERE body #> '{cancellation,split_into}' IS NOT NULL)").scalar():
        raise RuntimeError("Preserve split task history before removing its transition proof")
    ordinary_owner()
    for function, before, after in reversed(CHANGES):
        _function(function, after, before)
    op.execute("DROP FUNCTION assert_work_split(uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
