"""Retain registered planning authorship alongside the human T1 confirmation."""

# ruff: noqa: E501 -- complete SQL receipt predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0926"
down_revision = "s0_0925"
branch_labels = depends_on = None

SQL = r"""
CREATE TABLE project_plan_adoptions(
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, plan_id uuid NOT NULL, run_id uuid NOT NULL, event_id uuid NOT NULL,
 receipt_id uuid NOT NULL, command jsonb NOT NULL, created_at timestamptz NOT NULL,
 UNIQUE(tenant_id,id), UNIQUE(tenant_id,plan_id), UNIQUE(tenant_id,event_id), UNIQUE(tenant_id,receipt_id),
 FOREIGN KEY(tenant_id,product_id,project_id,plan_id) REFERENCES plan_revisions(tenant_id,product_id,project_id,id),
 FOREIGN KEY(tenant_id,run_id) REFERENCES agent_runs(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(event_id) REFERENCES agent_run_events(id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(jsonb_typeof(command)='object'));
CREATE INDEX ix_project_plan_adoptions_tenant_id ON project_plan_adoptions(tenant_id);
CREATE INDEX ix_project_plan_adoptions_category_id ON project_plan_adoptions(category_id);
ALTER TABLE project_plan_adoptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_plan_adoptions FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON project_plan_adoptions TO pdos_next_owner USING(true) WITH CHECK(true);
CREATE POLICY project_read ON project_plan_adoptions FOR SELECT TO pdos_next_app USING(
 category_access(tenant_id,category_id) AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
CREATE POLICY named_insert ON project_plan_adoptions FOR INSERT TO pdos_next_app WITH CHECK(
 category_access(tenant_id,category_id,true) AND scope_actor()=scope_requester()
 AND EXISTS(SELECT 1 FROM projects p WHERE p.tenant_id=project_plan_adoptions.tenant_id AND p.id=project_plan_adoptions.project_id AND p.owner_id=scope_actor()));
GRANT SELECT,INSERT ON project_plan_adoptions TO pdos_next_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON project_plan_adoptions FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();

CREATE FUNCTION assert_npi_plan_adoption() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE r action_receipts; run agent_runs; e agent_run_events; p projects; c confirmations; fx xid; rx xid; cx xid; candidate jsonb; intent jsonb;
BEGIN
 SELECT * INTO STRICT r FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=NEW.receipt_id;
 SELECT * INTO STRICT run FROM agent_runs WHERE tenant_id=NEW.tenant_id AND id=NEW.run_id;
 SELECT * INTO STRICT e FROM agent_run_events WHERE tenant_id=NEW.tenant_id AND id=NEW.event_id;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=NEW.tenant_id AND id=NEW.project_id;
 SELECT * INTO STRICT c FROM confirmations WHERE tenant_id=NEW.tenant_id AND id=r.confirmation_id;
 SELECT xmin INTO fx FROM project_plan_adoptions WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=r.id;
 SELECT xmin INTO cx FROM confirmations WHERE tenant_id=NEW.tenant_id AND id=c.id;
 candidate=e.body->'command';
 intent=jsonb_build_object('operation','work.plan.apply','category',NEW.category_id,'product',NEW.product_id,
  'payload',NEW.command->'payload','named_actor',run.requester_id,'source_revision',null,'private_owner',run.requester_id);
 IF r.operation<>'work.plan.apply' OR r.subject_type<>'plan_revision' OR r.subject_id<>NEW.plan_id
  OR r.category_id<>NEW.category_id OR r.product_id<>NEW.product_id OR r.actor_id<>p.owner_id OR r.requester_id<>p.owner_id
  OR r.agent_run_id IS DISTINCT FROM run.id OR r.run_id IS NOT NULL OR r.confirmation_id IS NULL
  OR run.requester_id<>p.owner_id OR run.project_id<>p.id OR run.product_id<>p.product_id OR run.category_id<>p.category_id
  OR run.reverted_at IS NOT NULL OR run.state='cancelled' OR e.run_id<>run.id
  OR e.body->>'type' IS DISTINCT FROM 'npi_plan_candidate' OR e.body->>'skill_key' IS DISTINCT FROM 'work_management'
  OR e.body->>'fingerprint' IS DISTINCT FROM encode(sha256(convert_to(kernel_read_canonical_json(candidate),'UTF8')),'hex')
  OR (NEW.command #- '{payload,draft,execution_recipient_id}') IS DISTINCT FROM (candidate #- '{payload,confirmation_token}' #- '{payload,draft,execution_recipient_id}')
  OR NEW.command #> '{payload,confirmation_token}' IS NOT NULL
  OR NEW.command->>'command_id' IS DISTINCT FROM r.command_id::text
  OR NEW.command->>'operation' IS DISTINCT FROM r.operation OR NEW.command->>'category_id' IS DISTINCT FROM r.category_id::text
  OR NEW.command->>'product_id' IS DISTINCT FROM r.product_id::text
  OR r.intent_digest IS DISTINCT FROM encode(sha256(convert_to(kernel_read_canonical_json(intent),'UTF8')),'hex')
  OR c.actor_id<>r.actor_id OR NOT c.consumed OR c.operation<>r.operation OR fx IS DISTINCT FROM rx OR fx IS DISTINCT FROM cx
  OR r.result->>'origin' IS DISTINCT FROM 'ai_draft' OR r.result->>'adoption_id' IS DISTINCT FROM NEW.id::text
  OR r.result->>'writer_id' IS DISTINCT FROM run.writer_id::text OR r.result->>'confirmed_by' IS DISTINCT FROM p.owner_id::text
 THEN RAISE EXCEPTION 'Planning authorship needs the exact fixed candidate and named receipt' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION assert_npi_plan_adoption() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_plan_adoption_atom AFTER INSERT ON project_plan_adoptions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_npi_plan_adoption();

CREATE FUNCTION npi_candidate_receipt(t uuid, receipt uuid, writer uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE r action_receipts; a project_plan_adoptions; run agent_runs; v work_task_versions; g project_governance_events; ax xid; rx xid;
BEGIN
 SELECT * INTO r FROM action_receipts WHERE tenant_id=t AND id=receipt;
 IF r.id IS NULL OR r.result->>'origin' IS DISTINCT FROM 'ai_draft' THEN RETURN false; END IF;
 SELECT * INTO a FROM project_plan_adoptions WHERE tenant_id=t AND id::text=r.result->>'adoption_id';
 IF a.id IS NULL THEN RETURN false; END IF;
 SELECT * INTO STRICT run FROM agent_runs WHERE tenant_id=t AND id=a.run_id;
 SELECT xmin INTO ax FROM project_plan_adoptions WHERE tenant_id=t AND id=a.id;
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=t AND id=r.id;
 IF ax IS DISTINCT FROM rx OR writer IS DISTINCT FROM run.writer_id OR r.agent_run_id IS DISTINCT FROM run.id
  OR r.actor_id<>run.requester_id OR r.requester_id<>run.requester_id OR r.run_id IS NOT NULL
  OR r.category_id<>a.category_id OR r.product_id<>a.product_id
  OR r.result->>'writer_id' IS DISTINCT FROM writer::text OR r.result->>'confirmed_by' IS DISTINCT FROM run.requester_id::text
  OR scope_requester() IS DISTINCT FROM run.requester_id OR NOT category_access(t,a.category_id)
 THEN RETURN false; END IF;
 IF r.id=a.receipt_id THEN RETURN r.operation='work.plan.apply' AND r.subject_id=a.plan_id AND r.confirmation_id IS NOT NULL; END IF;
 IF r.operation IN ('work.task.create','work.task.assign') AND r.subject_type='work_task' THEN
  SELECT * INTO v FROM work_task_versions WHERE tenant_id=t AND id=r.subject_id AND receipt_id=r.id;
  RETURN coalesce(v.project_id=a.project_id AND v.actor_id=run.requester_id
   AND v.source_basis #>> '{npi_plan_task,plan_id}'=a.plan_id::text
   AND ((r.operation='work.task.create' AND v.revision=1) OR (r.operation='work.task.assign' AND v.revision=2 AND v.state='assigned' AND r.confirmation_id IS NOT NULL)),false);
 END IF;
 IF r.operation='work.stage.adopt' AND r.subject_type='project_governance' THEN
  SELECT * INTO g FROM project_governance_events WHERE tenant_id=t AND id=r.subject_id AND receipt_id=r.id;
  RETURN coalesce(g.project_id=a.project_id AND g.actor_id=run.requester_id AND g.body #>> '{template,plan_id}'=a.plan_id::text AND r.confirmation_id IS NOT NULL,false);
 END IF;
 RETURN false;
END $$;
REVOKE ALL ON FUNCTION npi_candidate_receipt(uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION npi_candidate_receipt(uuid,uuid,uuid) TO pdos_next_app;

CREATE FUNCTION assert_npi_candidate_receipt() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE writer uuid;
BEGIN
 IF NEW.operation IN ('work.plan.apply','work.task.create','work.task.assign','work.stage.adopt') AND NEW.result->>'origin'='ai_draft' THEN
  writer=(NEW.result->>'writer_id')::uuid;
  IF NOT npi_candidate_receipt(NEW.tenant_id,NEW.id,writer)
  THEN RAISE EXCEPTION 'Planning child authorship requires the actual same-transaction adoption' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION assert_npi_candidate_receipt() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_candidate_receipt_atom AFTER INSERT ON action_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_npi_candidate_receipt();
"""

CHANGES = (
    ("assert_npi_automatic_task()", "prior.actor_id<>NEW.actor_id", "(prior.actor_id<>NEW.actor_id AND NOT npi_candidate_receipt(NEW.tenant_id,prior.receipt_id,NEW.actor_id))"),
    ("assert_npi_automatic_task()", "birth.actor_id<>NEW.actor_id", "(birth.actor_id<>NEW.actor_id AND NOT npi_candidate_receipt(NEW.tenant_id,birth.receipt_id,NEW.actor_id))"),
    ("assert_planning_withdrawal()", "prior.actor_id<>run.writer_id", "(prior.actor_id<>run.writer_id AND NOT npi_candidate_receipt(NEW.tenant_id,prior.receipt_id,run.writer_id))"),
    ("assert_planning_withdrawal()", "birth.actor_id<>run.writer_id", "(birth.actor_id<>run.writer_id AND NOT npi_candidate_receipt(NEW.tenant_id,birth.receipt_id,run.writer_id))"),
    ("assert_planning_withdrawal()", "e.actor_id=run.writer_id AND ar.agent_run_id=run.id", "(e.actor_id=run.writer_id OR npi_candidate_receipt(NEW.tenant_id,ar.id,run.writer_id)) AND ar.agent_run_id=run.id"),
)


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    for function, before, after in CHANGES:
        _function(function, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM project_plan_adoptions)").scalar():
        raise RuntimeError("Preserve adopted planning authorship before removing its proof")
    ordinary_owner()
    for function, before, after in reversed(CHANGES):
        _function(function, after, before)
    op.execute("DROP TRIGGER npi_candidate_receipt_atom ON action_receipts")
    op.execute("DROP FUNCTION assert_npi_candidate_receipt()")
    op.execute("DROP FUNCTION npi_candidate_receipt(uuid,uuid,uuid)")
    op.execute("DROP TABLE project_plan_adoptions")
    op.execute("DROP FUNCTION assert_npi_plan_adoption()")
    op.execute("SET LOCAL ROLE NONE")
