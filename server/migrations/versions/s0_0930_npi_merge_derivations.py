"""Bind deterministic merge cancellations to the actual registered qualified root."""

# ruff: noqa: E501 -- complete SQL source, actor, receipt and same-UOW predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0930"
down_revision = "s0_0929"
branch_labels = depends_on = None

SQL = r"""
CREATE TABLE project_work_derivations(
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, run_id uuid NOT NULL, call_id uuid NOT NULL, parent_receipt_id uuid NOT NULL,
 receipt_id uuid NOT NULL, created_at timestamptz NOT NULL,
 UNIQUE(tenant_id,id), UNIQUE(tenant_id,receipt_id),
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(call_id) REFERENCES agent_tool_calls(id),
 FOREIGN KEY(tenant_id,run_id) REFERENCES agent_runs(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,parent_receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(parent_receipt_id<>receipt_id));
CREATE INDEX ix_project_work_derivations_tenant_id ON project_work_derivations(tenant_id);
CREATE INDEX ix_project_work_derivations_category_id ON project_work_derivations(category_id);
ALTER TABLE project_work_derivations ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_work_derivations FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON project_work_derivations TO pdos_next_owner USING(true) WITH CHECK(true);
CREATE POLICY project_read ON project_work_derivations FOR SELECT TO pdos_next_app USING(
 category_access(tenant_id,category_id) AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
CREATE POLICY controlled_insert ON project_work_derivations FOR INSERT TO pdos_next_app WITH CHECK(
 category_access(tenant_id,category_id,true) AND EXISTS(SELECT 1 FROM agent_runs r
  WHERE r.tenant_id=project_work_derivations.tenant_id AND r.id=project_work_derivations.run_id
   AND r.project_id=project_work_derivations.project_id AND r.product_id=project_work_derivations.product_id
   AND r.writer_id=scope_actor() AND r.requester_id=scope_requester()));
GRANT SELECT,INSERT ON project_work_derivations TO pdos_next_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON project_work_derivations FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();

CREATE FUNCTION npi_derived_receipt(t uuid, target uuid, project uuid, operation text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE fact project_work_derivations; r action_receipts; parent action_receipts; call agent_tool_calls;
 v work_task_versions; retained work_task_versions; prior work_task_versions; run agent_runs; fx xid; rx xid; px xid; vx xid;
BEGIN
 IF operation<>'work.task.revise' THEN RETURN false; END IF;
 SELECT * INTO fact FROM project_work_derivations WHERE tenant_id=t AND receipt_id=target AND project_id=project;
 IF fact.id IS NULL OR fact.parent_receipt_id=target THEN RETURN false; END IF;
 SELECT * INTO STRICT r FROM action_receipts WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT parent FROM action_receipts WHERE tenant_id=t AND id=fact.parent_receipt_id;
 SELECT * INTO STRICT call FROM agent_tool_calls WHERE tenant_id=t AND id=fact.call_id;
 SELECT * INTO STRICT run FROM agent_runs WHERE tenant_id=t AND id=fact.run_id;
 SELECT * INTO v FROM work_task_versions WHERE tenant_id=t AND id=r.subject_id AND receipt_id=r.id;
 SELECT * INTO retained FROM work_task_versions WHERE tenant_id=t AND id=parent.subject_id AND receipt_id=parent.id;
 IF v.id IS NULL OR retained.id IS NULL THEN RETURN false; END IF;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=t AND id=v.previous_id;
 SELECT xmin INTO fx FROM project_work_derivations WHERE tenant_id=t AND id=fact.id;
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=t AND id=r.id;
 SELECT xmin INTO px FROM action_receipts WHERE tenant_id=t AND id=parent.id;
 SELECT xmin INTO vx FROM work_task_versions WHERE tenant_id=t AND id=v.id;
 RETURN coalesce(
  fx=rx AND rx=px AND px=vx AND parent.operation='work.task.revise' AND r.operation=parent.operation
  AND r.subject_type='work_task' AND parent.subject_type='work_task' AND v.project_id=fact.project_id AND retained.project_id=fact.project_id
  AND r.actor_id=parent.actor_id AND r.actor_id=run.writer_id AND r.requester_id=parent.requester_id AND r.requester_id=run.requester_id
  AND r.agent_run_id=run.id AND parent.agent_run_id=run.id AND r.confirmation_id IS NULL AND r.run_id IS NULL
  AND fact.product_id=r.product_id AND fact.category_id=r.category_id AND parent.product_id=r.product_id AND parent.category_id=r.category_id
  AND call.run_id=run.id AND call.receipt_id=parent.id AND call.tool=parent.operation AND call.state='completed'
  AND retained.command #>> '{envelope,payload,action}'='merge' AND v.command #>> '{envelope,payload,action}'='cancel'
  AND v.state='cancelled' AND prior.state IN ('proposed','assigned') AND v.actor_id=retained.actor_id
  AND v.command #> '{envelope,payload,superseded_by}'=jsonb_build_object('id',retained.task_id,'revision',retained.revision)
  AND retained.command #> '{envelope,payload,merge_from}' @> jsonb_build_array(jsonb_build_object('id',prior.task_id,'revision',prior.revision))
  AND public.npi_automatic_receipt(t,parent.id,project,parent.operation),false);
END $$;
REVOKE ALL ON FUNCTION npi_derived_receipt(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION assert_npi_work_derivation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF NOT npi_derived_receipt(NEW.tenant_id,NEW.receipt_id,NEW.project_id,'work.task.revise')
 THEN RAISE EXCEPTION 'Derived cancellation requires the exact registered qualified merge receipt' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION assert_npi_work_derivation() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_work_derivation_atom AFTER INSERT ON project_work_derivations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_npi_work_derivation();
"""

DERIVED_RESULT = """expected_result || CASE WHEN EXISTS(SELECT 1 FROM project_work_derivations derived WHERE derived.tenant_id=t AND derived.parent_receipt_id=r.id)
 THEN jsonb_build_object('derived_receipts',(SELECT jsonb_agg(jsonb_build_object('id',child.id,'operation',child.operation,'task_id',work.task_id) ORDER BY work.task_id)
  FROM project_work_derivations derived JOIN action_receipts child ON child.tenant_id=derived.tenant_id AND child.id=derived.receipt_id
  JOIN work_task_versions work ON work.tenant_id=child.tenant_id AND work.id=child.subject_id
  WHERE derived.tenant_id=t AND derived.parent_receipt_id=r.id)) ELSE '{}'::jsonb END || CASE WHEN npi_candidate_receipt"""
CHANGES = (
    ("npi_automatic_receipt(uuid,uuid,uuid,text)", "IF call.id IS NULL THEN RETURN false; END IF;", "IF call.id IS NULL THEN RETURN public.npi_derived_receipt(t,receipt,project,operation); END IF;"),
    ("assert_npi_automatic_task()", "NOT IN ('edit','cancel','split')", "NOT IN ('edit','cancel','split','merge')"),
    ("assert_named_work_merge(uuid,uuid)", "OR v.actor_id<>v.owner_id", "OR (v.actor_id<>v.owner_id AND NOT public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation))"),
    ("assert_work_management_members(uuid,uuid,text)", "expected_result || CASE WHEN npi_candidate_receipt", DERIVED_RESULT),
)


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    for function, before, after in CHANGES:
        _function(function, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM project_work_derivations)").scalar():
        raise RuntimeError("Preserve derived merge receipts before removing their proof")
    ordinary_owner()
    for function, before, after in reversed(CHANGES):
        _function(function, after, before)
    op.execute("DROP TABLE project_work_derivations")
    op.execute("DROP FUNCTION assert_npi_work_derivation()")
    op.execute("DROP FUNCTION npi_derived_receipt(uuid,uuid,uuid,text)")
    op.execute("SET LOCAL ROLE NONE")
