"""Advance native context only with the exact same-UOW registered NPI receipt."""

# ruff: noqa: E501 -- complete SQL authority predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = 's0_0922'
down_revision = 's0_0921'
branch_labels = depends_on = None

BEFORE = """  IF ROW(r.tenant_id,r.category_id,r.product_id,r.read_sources,
     r.versions->'project_current_context',r.versions->'personal_sources') IS DISTINCT FROM
     ROW(prior.tenant_id,prior.category_id,prior.product_id,prior.read_sources,
     prior.versions->'project_current_context',prior.versions->'personal_sources')
  THEN RAISE EXCEPTION 'Run source scope immutable' USING ERRCODE='23514'; END IF;"""
AFTER = """  IF ROW(r.tenant_id,r.category_id,r.product_id,r.read_sources,r.versions->'personal_sources') IS DISTINCT FROM
     ROW(prior.tenant_id,prior.category_id,prior.product_id,prior.read_sources,prior.versions->'personal_sources')
  THEN RAISE EXCEPTION 'Run source scope immutable' USING ERRCODE='23514'; END IF;
  IF r.versions->'project_current_context' IS DISTINCT FROM prior.versions->'project_current_context'
   AND NOT public.npi_context_advance(r.tenant_id,r.id,prior.versions->'project_current_context',r.versions->'project_current_context')
  THEN RAISE EXCEPTION 'Native context advance requires its exact registered receipt' USING ERRCODE='23514'; END IF;"""
SQL = r"""
CREATE TABLE project_context_advances(
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, run_id uuid NOT NULL, receipt_id uuid NOT NULL,
 before jsonb NOT NULL, after jsonb NOT NULL, created_at timestamptz NOT NULL,
 UNIQUE(tenant_id,id), UNIQUE(tenant_id,receipt_id),
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,run_id) REFERENCES agent_runs(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(jsonb_typeof(before)='object' AND jsonb_typeof(after)='object' AND before<>after));
CREATE INDEX ix_project_context_advances_tenant_id ON project_context_advances(tenant_id);
CREATE INDEX ix_project_context_advances_category_id ON project_context_advances(category_id);
ALTER TABLE project_context_advances ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_context_advances FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON project_context_advances TO pdos_next_owner USING(true) WITH CHECK(true);
CREATE POLICY requester_read ON project_context_advances FOR SELECT TO pdos_next_app USING(
 category_access(tenant_id,category_id) AND EXISTS(SELECT 1 FROM agent_runs a WHERE a.tenant_id=project_context_advances.tenant_id AND a.id=project_context_advances.run_id AND a.requester_id=scope_requester()));
CREATE POLICY controlled_insert ON project_context_advances FOR INSERT TO pdos_next_app WITH CHECK(
 category_access(tenant_id,category_id,true) AND EXISTS(SELECT 1 FROM agent_runs a WHERE a.tenant_id=project_context_advances.tenant_id AND a.id=project_context_advances.run_id AND a.requester_id=scope_requester() AND a.writer_id=scope_actor() AND a.project_id=project_context_advances.project_id));
GRANT SELECT,INSERT ON project_context_advances TO pdos_next_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON project_context_advances FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();

CREATE FUNCTION npi_context_advance(t uuid, target uuid, old_context jsonb, new_context jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE run agent_runs; fact project_context_advances; r action_receipts; p projects; fx xid; rx xid; ref jsonb;
BEGIN
 SELECT * INTO run FROM agent_runs WHERE tenant_id=t AND id=target;
 SELECT * INTO fact FROM project_context_advances WHERE tenant_id=t AND run_id=target AND before=old_context AND after=new_context;
 IF run.id IS NULL OR fact.id IS NULL THEN RETURN false; END IF;
 SELECT * INTO STRICT r FROM action_receipts WHERE tenant_id=t AND id=fact.receipt_id;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=fact.project_id;
 SELECT xmin INTO fx FROM project_context_advances WHERE tenant_id=t AND id=fact.id;
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=t AND id=r.id;
 IF fx IS DISTINCT FROM rx OR run.project_id<>fact.project_id OR run.product_id<>fact.product_id
  OR run.category_id<>fact.category_id OR p.owner_id<>run.requester_id
  OR NOT public.npi_automatic_receipt(t,r.id,p.id,r.operation)
  OR scope_actor()<>run.writer_id OR scope_requester()<>run.requester_id
  OR (new_context->'private_context'='true'::jsonb AND NOT run.private_context)
  OR (new_context->'data_categories') <@ run.data_categories IS DISTINCT FROM true
  OR new_context->>'tenant_id' IS DISTINCT FROM t::text OR new_context->>'category_id' IS DISTINCT FROM run.category_id::text
  OR new_context->>'product_id' IS DISTINCT FROM run.product_id::text OR new_context->>'project_id' IS DISTINCT FROM p.id::text
  OR new_context->>'requester_id' IS DISTINCT FROM run.requester_id::text
  OR new_context #>> '{metadata_snapshot,project_revision}' IS DISTINCT FROM p.revision::text
  OR new_context #>> '{metadata_snapshot,current_plan_id}' IS DISTINCT FROM p.current_plan_id::text
  OR jsonb_typeof(new_context->'source_proof') IS DISTINCT FROM 'array'
 THEN RETURN false; END IF;
 FOR ref IN SELECT value FROM jsonb_array_elements(new_context->'source_proof') LOOP
  IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(old_context->'source_proof','[]'::jsonb)||run.read_sources) prior
    WHERE prior->>'artifact_id'=ref->>'artifact_id' AND prior->'expected_revision'=ref->'expected_revision')
   OR NOT EXISTS(SELECT 1 FROM artifact_versions a WHERE a.tenant_id=t AND a.category_id=run.category_id
      AND a.id::text=ref->>'artifact_id' AND a.revision::text=ref->>'expected_revision'
      AND a.content_hash=ref->>'content_hash' AND a.status='active')
  THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION npi_context_advance(uuid,uuid,jsonb,jsonb) FROM PUBLIC;

CREATE FUNCTION assert_npi_context_advance() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF NOT npi_context_advance(NEW.tenant_id,NEW.run_id,NEW.before,NEW.after)
 THEN RAISE EXCEPTION 'Context advance must retain its actual receipt and source authority' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION assert_npi_context_advance() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_context_advance_atom AFTER INSERT ON project_context_advances
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_npi_context_advance();
"""


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    _function('kernel_source_reference_gate()', BEFORE, AFTER)
    op.execute('SET LOCAL ROLE NONE')


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT EXISTS(SELECT 1 FROM project_context_advances)').scalar():
        raise RuntimeError('Restore a pre-context-advance backup before removing run context history')
    ordinary_owner()
    _function('kernel_source_reference_gate()', AFTER, BEFORE)
    op.execute('DROP TABLE project_context_advances')
    op.execute('DROP FUNCTION assert_npi_context_advance()')
    op.execute('DROP FUNCTION npi_context_advance(uuid,uuid,jsonb,jsonb)')
    op.execute('SET LOCAL ROLE NONE')
