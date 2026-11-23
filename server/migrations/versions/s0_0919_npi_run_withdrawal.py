"""Named partial planning withdrawals preserve all original facts and receipt links."""

# ruff: noqa: E501 -- complete SQL proof predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0919"
down_revision = "s0_0918"
branch_labels = depends_on = None

SQL = r"""
CREATE TABLE public.project_planning_withdrawals(
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL,
 product_id uuid NOT NULL, project_id uuid NOT NULL, run_id uuid NOT NULL, actor_id uuid NOT NULL,
 command_id uuid NOT NULL, receipt_id uuid NOT NULL, confirmation_id uuid NOT NULL,
 body jsonb NOT NULL, changes jsonb NOT NULL, created_at timestamptz NOT NULL,
 UNIQUE(tenant_id,id), UNIQUE(tenant_id,run_id), UNIQUE(tenant_id,receipt_id),
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,run_id) REFERENCES agent_runs(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,confirmation_id) REFERENCES confirmations(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(jsonb_typeof(body)='object' AND jsonb_typeof(changes)='array'));
CREATE INDEX ix_project_planning_withdrawals_tenant_id ON project_planning_withdrawals(tenant_id);
CREATE INDEX ix_project_planning_withdrawals_category_id ON project_planning_withdrawals(category_id);
ALTER TABLE project_planning_withdrawals ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_planning_withdrawals FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON project_planning_withdrawals TO pdos_next_owner USING(true) WITH CHECK(true);
CREATE POLICY planning_withdrawal_read ON project_planning_withdrawals FOR SELECT TO pdos_next_app USING(
 category_access(tenant_id,category_id) AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
CREATE POLICY planning_withdrawal_insert ON project_planning_withdrawals FOR INSERT TO pdos_next_app WITH CHECK(
 actor_id=scope_actor() AND actor_id=scope_requester() AND category_access(tenant_id,category_id,true)
 AND EXISTS(SELECT 1 FROM projects p WHERE p.tenant_id=project_planning_withdrawals.tenant_id
  AND p.id=project_planning_withdrawals.project_id AND p.owner_id=scope_actor()));
GRANT SELECT,INSERT ON project_planning_withdrawals TO pdos_next_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON project_planning_withdrawals FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();

CREATE FUNCTION public.assert_planning_withdrawal() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE r action_receipts; c confirmations; p projects; run agent_runs; item jsonb;
 v work_task_versions; prior work_task_versions; birth work_task_versions; original action_receipts; fx xid; rx xid; cx xid; vx xid;
BEGIN
 SELECT * INTO STRICT r FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=NEW.receipt_id;
 SELECT * INTO STRICT c FROM confirmations WHERE tenant_id=NEW.tenant_id AND id=NEW.confirmation_id;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=NEW.tenant_id AND id=NEW.project_id;
 SELECT * INTO STRICT run FROM agent_runs WHERE tenant_id=NEW.tenant_id AND id=NEW.run_id;
 SELECT xmin INTO fx FROM project_planning_withdrawals WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=r.id;
 SELECT xmin INTO cx FROM confirmations WHERE tenant_id=NEW.tenant_id AND id=c.id;
 IF r.operation<>'ai.run.revert' OR r.subject_type<>'agent_run' OR r.subject_id<>NEW.run_id
  OR r.command_id<>NEW.command_id OR r.confirmation_id<>c.id OR r.actor_id<>NEW.actor_id OR r.requester_id<>NEW.actor_id
  OR r.category_id<>NEW.category_id OR r.product_id<>NEW.product_id OR r.agent_run_id IS NOT NULL OR r.run_id IS NOT NULL
  OR c.actor_id<>NEW.actor_id OR NOT c.consumed OR c.operation<>r.operation OR c.snapshot->'npi' IS DISTINCT FROM NEW.body
  OR r.result->'npi_changes' IS DISTINCT FROM NEW.changes OR r.result->'retained_items' IS DISTINCT FROM NEW.body->'retained'
  OR rx IS DISTINCT FROM fx OR cx IS DISTINCT FROM fx
  OR p.owner_id<>NEW.actor_id OR run.requester_id<>NEW.actor_id OR run.project_id<>p.id OR run.product_id<>p.product_id
  OR p.revision<>(NEW.body->>'project_revision')::int+1
  OR p.current_plan_id::text IS DISTINCT FROM coalesce(NEW.body->>'restore_plan_id',NEW.body->>'current_plan_id') AND NEW.body->>'withdraw_plan_id' IS NULL
  OR (NEW.body->>'withdraw_plan_id' IS NOT NULL AND p.current_plan_id::text IS DISTINCT FROM NEW.body->>'restore_plan_id')
  OR NOT EXISTS(SELECT 1 FROM audit_entries a WHERE a.tenant_id=NEW.tenant_id AND a.receipt_id=r.id AND a.xmin=fx)
  OR NOT EXISTS(SELECT 1 FROM outbox_events e WHERE e.tenant_id=NEW.tenant_id AND e.receipt_id=r.id AND e.xmin=fx)
 THEN RAISE EXCEPTION 'Planning withdrawal requires its exact named receipt atom' USING ERRCODE='23514'; END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(NEW.body->'tasks') LOOP
  SELECT x.* INTO STRICT v FROM work_task_currents cur JOIN work_task_versions x ON x.tenant_id=cur.tenant_id AND x.id=cur.version_id
   WHERE cur.tenant_id=NEW.tenant_id AND cur.project_id=p.id AND cur.task_id::text=item->>'id';
  SELECT xmin INTO vx FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND id=v.id;
  SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND id=v.previous_id;
  SELECT * INTO STRICT birth FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND task_id=v.task_id AND revision=1;
  SELECT * INTO STRICT original FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=birth.receipt_id;
  IF v.operation<>'work.task.revise' OR v.state<>'cancelled' OR v.actor_id<>NEW.actor_id OR vx IS DISTINCT FROM fx
   OR prior.revision::text<>item->>'revision' OR prior.actor_id<>run.writer_id OR prior.state NOT IN ('proposed','assigned')
   OR original.agent_run_id<>run.id OR original.operation<>'work.task.create' OR birth.actor_id<>run.writer_id
  THEN RAISE EXCEPTION 'Withdrawn task must be this run original unaccepted AI work' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOR item IN SELECT value FROM jsonb_array_elements(NEW.body->'stage_event_ids') LOOP
  IF NOT EXISTS(SELECT 1 FROM project_governance_events e JOIN action_receipts ar ON ar.tenant_id=e.tenant_id AND ar.id=e.receipt_id
   WHERE e.tenant_id=NEW.tenant_id AND e.project_id=p.id AND e.id::text=item#>>'{}'
    AND e.actor_id=run.writer_id AND ar.agent_run_id=run.id AND e.operation IN ('work.stage.adopt','work.stage.milestone.bind')
    AND NOT EXISTS(SELECT 1 FROM project_governance_events later WHERE later.tenant_id=e.tenant_id AND later.project_id=e.project_id
     AND later.revision>e.revision AND NOT NEW.body->'stage_event_ids' ? later.id::text))
  THEN RAISE EXCEPTION 'Stage setup has downstream decisions or differs from its run' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF NEW.body->>'withdraw_plan_id' IS NOT NULL THEN
  IF NOT EXISTS(SELECT 1 FROM plan_revisions v JOIN plan_proposals d ON d.tenant_id=v.tenant_id AND d.id=v.proposal_id
   JOIN action_receipts ar ON ar.tenant_id=v.tenant_id AND ar.subject_id=v.id AND ar.operation='work.plan.apply'
   WHERE v.tenant_id=NEW.tenant_id AND v.project_id=p.id AND v.id::text=NEW.body->>'withdraw_plan_id'
    AND ar.agent_run_id=run.id AND d.base_plan_id::text IS NOT DISTINCT FROM NEW.body->>'restore_plan_id')
   OR EXISTS(SELECT 1 FROM project_governance_events e WHERE e.tenant_id=NEW.tenant_id AND e.project_id=p.id AND e.operation='work.baseline.approve')
   OR EXISTS(SELECT 1 FROM work_task_currents cur JOIN work_task_versions v ON v.tenant_id=cur.tenant_id AND v.id=cur.version_id
     WHERE v.tenant_id=NEW.tenant_id AND v.project_id=p.id AND v.state<>'cancelled'
       AND v.source_basis #>> '{npi_plan_task,plan_id}'=NEW.body->>'withdraw_plan_id')
  THEN RAISE EXCEPTION 'Consumed or baselined plan cannot be withdrawn' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.assert_planning_withdrawal() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER planning_withdrawal_atom AFTER INSERT ON project_planning_withdrawals
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_planning_withdrawal();

CREATE FUNCTION public.require_plan_rewind() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE old_version integer; new_version integer; px xid;
BEGIN
 IF OLD.current_plan_id IS NULL OR NEW.current_plan_id IS NOT DISTINCT FROM OLD.current_plan_id THEN RETURN NULL; END IF;
 SELECT revision INTO STRICT old_version FROM plan_revisions WHERE tenant_id=NEW.tenant_id AND id=OLD.current_plan_id;
 SELECT revision INTO new_version FROM plan_revisions WHERE tenant_id=NEW.tenant_id AND id=NEW.current_plan_id;
 IF NEW.current_plan_id IS NULL OR new_version<old_version THEN
  SELECT xmin INTO px FROM projects WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
  IF NOT EXISTS(SELECT 1 FROM project_planning_withdrawals f WHERE f.tenant_id=NEW.tenant_id AND f.project_id=NEW.id
   AND f.body->>'withdraw_plan_id'=OLD.current_plan_id::text AND f.body->>'restore_plan_id' IS NOT DISTINCT FROM NEW.current_plan_id::text
   AND (f.body->>'project_revision')::int=OLD.revision AND NEW.revision=OLD.revision+1 AND f.xmin=px)
  THEN RAISE EXCEPTION 'Plan rewind needs its exact same-transaction named withdrawal' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.require_plan_rewind() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER planning_rewind AFTER UPDATE ON projects
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_plan_rewind();
"""


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql("SELECT EXISTS(SELECT 1 FROM project_planning_withdrawals)")
        .scalar()
    ):
        raise RuntimeError(
            "Restore a pre-withdrawal backup before removing planning withdrawal history"
        )
    ordinary_owner()
    op.execute("DROP TRIGGER planning_rewind ON projects")
    op.execute("DROP FUNCTION public.require_plan_rewind()")
    op.execute("DROP TABLE project_planning_withdrawals")
    op.execute("DROP FUNCTION public.assert_planning_withdrawal()")
    op.execute("SET LOCAL ROLE NONE")
