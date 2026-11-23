"""Limited NPI T0 facts require a current registered model call and qualification."""

# ruff: noqa: E501 -- complete SQL proof predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0914"
down_revision = "s0_0913"
branch_labels = depends_on = None

HUMAN = "(v.operation NOT IN ('work.task.create','work.external_wait.record') AND (v.actor_id<>v.requester_id OR NOT EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=t AND a.id=v.actor_id AND a.kind='human')))"
AUTOMATIC = (
    "(" + HUMAN + " AND NOT public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation))"
)
ASSIGN = "v.action='assign' AND prior.state IN ('proposed','assigned') AND v.state='assigned' AND v.actor_id=v.owner_id"
ASSIGN_AUTO = "v.action='assign' AND prior.state IN ('proposed','assigned') AND v.state='assigned' AND (v.actor_id=v.owner_id OR public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation))"
NAMED = "IF v.operation<>'work.task.revise' OR v.confirmation_id IS NULL\n  OR v.actor_id<>v.requester_id OR prior.state NOT IN ('proposed','assigned','accepted','in_progress')\n  OR (prior.state IN ('proposed','assigned') AND v.actor_id<>p.owner_id)"
NAMED_AUTO = "IF v.operation<>'work.task.revise' OR (NOT public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation) AND (v.confirmation_id IS NULL OR v.actor_id<>v.requester_id)) OR prior.state NOT IN ('proposed','assigned','accepted','in_progress')\n  OR (prior.state IN ('proposed','assigned') AND v.requester_id<>p.owner_id)"
ACTOR = "NEW.actor_id<>p.owner_id"
ACTOR_AUTO = "(NEW.actor_id<>p.owner_id AND NOT (NEW.confirmation_id IS NULL AND NEW.operation IN ('work.stage.adopt','work.stage.milestone.bind') AND public.scope_requester()=p.owner_id AND NEW.actor_id=public.scope_actor() AND EXISTS(SELECT 1 FROM principals a WHERE a.tenant_id=p.tenant_id AND a.id=NEW.actor_id AND a.kind='agent' AND a.active)))"

PROOF = r"""
CREATE FUNCTION public.npi_automatic_receipt(t uuid, receipt uuid, project uuid, operation text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE r action_receipts; p projects; run agent_runs; call agent_tool_calls;
 model agent_tool_calls; b jsonb; original jsonb; skill jsonb; q tenant_skill_enablements;
 rx xid; cx xid;
BEGIN
 IF operation NOT IN ('work.task.create','work.task.assign','work.task.revise','work.plan.apply','work.stage.adopt','work.stage.milestone.bind') THEN RETURN false; END IF;
 SELECT * INTO r FROM action_receipts WHERE tenant_id=t AND id=receipt;
 IF r.id IS NULL OR r.agent_run_id IS NULL OR r.confirmation_id IS NOT NULL OR r.operation<>operation THEN RETURN false; END IF;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=project;
 SELECT * INTO STRICT run FROM agent_runs WHERE tenant_id=t AND id=r.agent_run_id;
 SELECT * INTO call FROM agent_tool_calls WHERE tenant_id=t AND run_id=run.id AND receipt_id=r.id;
 IF call.id IS NULL THEN RETURN false; END IF;
 b=call.execution_binding; skill=b->'skill';
 SELECT * INTO model FROM agent_tool_calls WHERE tenant_id=t AND run_id=run.id AND id::text=b->>'model_call_id';
 original=model.result->'calls'->(b->>'response_index')::int;
 SELECT * INTO q FROM tenant_skill_enablements WHERE tenant_id=t AND skill_key='work_management';
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=t AND id=r.id;
 SELECT xmin INTO cx FROM agent_tool_calls WHERE tenant_id=t AND id=call.id;
 RETURN coalesce(
  r.category_id=p.category_id AND r.product_id=p.product_id AND r.requester_id=p.owner_id
  AND r.actor_id=run.writer_id AND run.requester_id=p.owner_id AND run.project_id=p.id
  AND run.product_id=p.product_id AND run.category_id=p.category_id AND p.framework_id IS NOT NULL
  AND run.reverted_at IS NULL AND run.state IN ('queued','running','waiting_input')
  AND NOT (run.versions ? 'work_followup_action')
  AND EXISTS(SELECT 1 FROM principals a WHERE a.tenant_id=t AND a.id=r.actor_id AND a.kind='agent' AND a.active)
  AND NOT EXISTS(SELECT 1 FROM project_governance_events e WHERE e.tenant_id=t AND e.project_id=p.id AND e.operation='work.baseline.approve')
  AND call.state='completed' AND call.tool=operation AND b->>'kind'='domain_t0'
  AND b->>'operation'=operation AND b->>'command_digest'=r.request_digest AND rx=cx
  AND b->>'cancel_epoch'=run.cancel_epoch::text
  AND b->>'model_version'=run.versions->>'model_version'
  AND b->>'model_route_digest'=run.versions->>'model_route_digest'
  AND b->>'tool_definitions_digest'=model.execution_binding->>'tool_definitions_digest'
  AND model.tool='model' AND model.state='completed'
  AND model.execution_binding->>'kind'='model' AND model.execution_binding->>'isolation'='main'
  AND model.execution_binding->>'model_version'=b->>'model_version'
  AND model.execution_binding->>'model_route_digest'=b->>'model_route_digest'
  AND model.execution_binding->'loaded_skills' @> jsonb_build_array(skill)
  AND original->>'name'=operation AND jsonb_typeof(original->'arguments')='object'
  AND call.input_digest=encode(sha256(convert_to(public.kernel_read_canonical_json(jsonb_build_array(operation,original->'arguments')),'UTF8')),'hex')
  AND skill->>'key'='work_management'
  AND EXISTS(SELECT 1 FROM agent_events e WHERE e.tenant_id=t AND e.run_id=run.id AND e.id::text=skill->>'load_event_id'
   AND e.body=jsonb_build_object('type','skill_loaded','key',skill->>'key','version',skill->>'version','digest',skill->>'digest','isolation','main'))
  AND q.enabled AND q.pilot AND NOT q.qualification_revoked AND NOT q.quality_paused
  AND q.qualified_skill_version=skill->>'version' AND q.qualified_skill_digest=skill->>'digest'
  AND q.qualified_model_version=b->>'model_version' AND q.qualified_model_digest IS NOT NULL
  AND q.qualified_tool_digest IS NOT NULL AND q.reviewed_by IS NOT NULL AND q.reviewed_at IS NOT NULL
  AND (SELECT count(DISTINCT value) FROM jsonb_array_elements(q.review_case_refs))>=10
  AND EXISTS(SELECT 1 FROM tenant_pilot_admissions a WHERE a.tenant_id=t AND a.active),false);
END $$;
REVOKE ALL ON FUNCTION public.npi_automatic_receipt(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION public.assert_npi_automatic_task() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE prior work_task_versions; birth work_task_versions;
BEGIN
 IF NEW.actor_id=NEW.requester_id THEN RETURN NULL; END IF;
 IF NEW.operation NOT IN ('work.task.create','work.task.assign','work.task.revise')
  OR NOT public.npi_automatic_receipt(NEW.tenant_id,NEW.receipt_id,NEW.project_id,NEW.operation)
 THEN RAISE EXCEPTION 'Automatic NPI task needs its registered qualified receipt' USING ERRCODE='23514'; END IF;
 IF NEW.revision=1 THEN
  IF NOT (NEW.source_basis ? 'npi_plan_task') THEN RAISE EXCEPTION 'Automatic task requires checked current plan provenance' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND id=NEW.previous_id;
  SELECT * INTO STRICT birth FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND task_id=NEW.task_id AND revision=1;
  IF prior.state NOT IN ('proposed','assigned') OR prior.actor_id<>NEW.actor_id OR birth.actor_id<>NEW.actor_id
   OR (NEW.operation='work.task.revise' AND NEW.command #>> '{envelope,payload,action}' NOT IN ('edit','cancel'))
  THEN RAISE EXCEPTION 'Automatic task maintenance protects human work and accepted scope' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.assert_npi_automatic_task() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_automatic_task AFTER INSERT ON public.work_task_versions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.assert_npi_automatic_task();
"""

GOVERNANCE = r"""
 IF NEW.confirmation_id IS NULL THEN
  SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=r.id;
  SELECT xmin INTO ownx FROM project_governance_events WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
  IF NOT public.npi_automatic_receipt(NEW.tenant_id,NEW.receipt_id,NEW.project_id,NEW.operation)
   OR rx IS DISTINCT FROM ownx
   OR ROW(r.category_id,r.product_id,r.command_id,r.actor_id,r.operation,r.subject_type,r.subject_id,r.subject_revision)
    IS DISTINCT FROM ROW(NEW.category_id,NEW.product_id,NEW.command_id,NEW.actor_id,NEW.operation,'project_governance'::varchar,NEW.id,NEW.revision)
   OR NOT EXISTS(SELECT 1 FROM audit_entries WHERE tenant_id=NEW.tenant_id AND receipt_id=r.id AND actor_id=NEW.actor_id AND xmin=ownx)
   OR NOT EXISTS(SELECT 1 FROM outbox_events WHERE tenant_id=NEW.tenant_id AND receipt_id=r.id AND subject_id=NEW.id AND xmin=ownx)
  THEN RAISE EXCEPTION 'Automatic governance needs its exact registered qualified receipt' USING ERRCODE='23514'; END IF;
  RETURN NULL;
 END IF;
"""


def _constraint(automatic):
    conn = op.get_bind()
    rows = conn.exec_driver_sql(
        "SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='work_task_versions'::regclass AND contype='c'"
    ).all()
    matches = [(name, sql) for name, sql in rows if "work.task." in sql and "assign" in sql]
    if len(matches) != 1:
        raise RuntimeError("Unexpected work operation constraint")
    name, _ = matches[0]
    expression = "(action='create' AND operation='work.task.create' AND confirmation_id IS NULL) OR (action IN ('assign','accept','start','submit','review','revise') AND operation='work.task.'||action AND confirmation_id IS NOT NULL AND actor_id=requester_id)"
    if automatic:
        expression += " OR (action IN ('assign','revise') AND operation='work.task.'||action AND confirmation_id IS NULL AND actor_id<>requester_id)"
    op.drop_constraint(name, "work_task_versions", type_="check")
    op.create_check_constraint(name, "work_task_versions", expression)


def upgrade():
    ordinary_owner()
    op.execute(PROOF)
    _constraint(True)
    _function("assert_work_management_write(uuid,uuid,text)", HUMAN, AUTOMATIC)
    _function("assert_work_task(uuid,uuid)", ASSIGN, ASSIGN_AUTO)
    _function("assert_work_revision(uuid,uuid)", NAMED, NAMED_AUTO)
    op.alter_column("project_governance_events", "confirmation_id", nullable=True)
    _function("guard_project_governance_append()", ACTOR, ACTOR_AUTO)
    anchor = " SELECT * INTO STRICT c FROM confirmations WHERE tenant_id=NEW.tenant_id AND id=NEW.confirmation_id;"
    _function("assert_project_governance_receipt()", anchor, GOVERNANCE + anchor)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM action_receipts WHERE agent_run_id IS NOT NULL AND operation IN ('work.task.create','work.task.assign','work.task.revise','work.plan.apply','work.stage.adopt','work.stage.milestone.bind'))"
        )
        .scalar()
    ):
        raise RuntimeError("Restore a pre-automatic backup before removing NPI automatic facts")
    ordinary_owner()
    anchor = " SELECT * INTO STRICT c FROM confirmations WHERE tenant_id=NEW.tenant_id AND id=NEW.confirmation_id;"
    _function("assert_project_governance_receipt()", GOVERNANCE + anchor, anchor)
    _function("guard_project_governance_append()", ACTOR_AUTO, ACTOR)
    op.alter_column("project_governance_events", "confirmation_id", nullable=False)
    _function("assert_work_revision(uuid,uuid)", NAMED_AUTO, NAMED)
    _function("assert_work_task(uuid,uuid)", ASSIGN_AUTO, ASSIGN)
    _function("assert_work_management_write(uuid,uuid,text)", AUTOMATIC, HUMAN)
    _constraint(False)
    op.execute("DROP TRIGGER npi_automatic_task ON public.work_task_versions")
    op.execute("DROP FUNCTION public.assert_npi_automatic_task()")
    op.execute("DROP FUNCTION public.npi_automatic_receipt(uuid,uuid,uuid,text)")
    op.execute("SET LOCAL ROLE NONE")
