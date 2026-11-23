"""Owner-signed specification freeze with independent same-version professional reviews."""

# ruff: noqa: E501 -- Named SQL guards retain complete proof predicates.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0901_outcome_waivers import NEXT as PREVIOUS_DEADLINE
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0910"
down_revision = "s0_0909"
branch_labels = depends_on = None

OLD_PUBLICATION = """ IF current_user='pdos_next_owner'
  AND OLD.status='draft' AND NOT OLD.sealed AND NEW.status='published' AND NEW.sealed
  AND (to_jsonb(NEW)-ARRAY['status','sealed','publication_receipt_id']) IS NOT DISTINCT FROM
      (to_jsonb(OLD)-ARRAY['status','sealed','publication_receipt_id']) THEN RETURN NEW; END IF;"""
NEW_PUBLICATION = """ IF current_user='pdos_next_owner' AND OLD.status='draft'
  AND NEW.status='published' AND NEW.sealed
  AND (to_jsonb(NEW)-ARRAY['status','sealed','publication_receipt_id']) IS NOT DISTINCT FROM
      (to_jsonb(OLD)-ARRAY['status','sealed','publication_receipt_id'])
  AND EXISTS(SELECT 1 FROM definition_signoffs f JOIN action_receipts r
      ON r.tenant_id=f.tenant_id AND r.id=f.receipt_id AND r.xmin=f.xmin
      WHERE f.tenant_id=NEW.tenant_id AND f.id=NEW.id AND f.definition_id=NEW.id
        AND f.operation='product.definition.publish' AND r.id=NEW.publication_receipt_id
        AND f.actor_id=scope_actor() AND f.actor_id=scope_requester()
        AND r.xmin::text=pg_current_xact_id()::text)
  THEN RETURN NEW; END IF;"""

SCHEMA = r"""
CREATE TABLE definition_signoffs (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL,
 created_at timestamptz NOT NULL, product_id uuid NOT NULL, project_id uuid NOT NULL,
 definition_id uuid NOT NULL, revision integer NOT NULL,
 operation text NOT NULL, actor_id uuid NOT NULL, framework_id uuid NOT NULL,
 body jsonb NOT NULL, command jsonb NOT NULL, confirmation_id uuid NOT NULL, receipt_id uuid NOT NULL,
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,product_id,definition_id) REFERENCES definition_revisions(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,category_id,framework_id) REFERENCES npi_framework_revisions(tenant_id,category_id,id),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id),
 FOREIGN KEY(tenant_id,confirmation_id) REFERENCES confirmations(tenant_id,id),
 FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(revision>0 AND operation IN ('product.definition.review','product.definition.publish')),
 CHECK(operation<>'product.definition.publish' OR id=definition_id)
);
CREATE INDEX ix_definition_signoffs_tenant_id ON definition_signoffs(tenant_id);
CREATE INDEX ix_definition_signoffs_category_id ON definition_signoffs(category_id);
CREATE UNIQUE INDEX definition_review_sequence ON definition_signoffs(tenant_id,project_id,definition_id,revision)
 WHERE operation='product.definition.review';
ALTER TABLE definition_signoffs ENABLE ROW LEVEL SECURITY;
ALTER TABLE definition_signoffs FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON definition_signoffs TO pdos_next_owner USING(true) WITH CHECK(true);
CREATE POLICY named_read ON definition_signoffs FOR SELECT TO pdos_next_app USING(
 category_access(tenant_id,category_id) AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
CREATE POLICY named_insert ON definition_signoffs FOR INSERT TO pdos_next_app WITH CHECK(
 category_access(tenant_id,category_id,true) AND actor_id=scope_actor() AND actor_id=scope_requester()
 AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
GRANT SELECT,INSERT ON definition_signoffs TO pdos_next_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON definition_signoffs FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();

CREATE FUNCTION assert_definition_signoff(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE f definition_signoffs; d definition_revisions; p projects; role text; check_item jsonb;
BEGIN
 SELECT * INTO STRICT f FROM definition_signoffs WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT d FROM definition_revisions WHERE tenant_id=t AND id=f.definition_id;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=f.project_id;
 IF f.actor_id<>scope_actor() OR f.actor_id<>scope_requester() OR p.framework_id<>f.framework_id
  OR f.body->'definition' IS DISTINCT FROM jsonb_build_object('id',d.id,'revision',d.revision,'title',d.title)
  OR f.command->>'operation' IS DISTINCT FROM f.operation OR f.command->'payload' IS DISTINCT FROM f.body->'declaration'
  OR f.command->>'product_id' IS DISTINCT FROM f.product_id::text
  OR f.body #>> '{declaration,project_id}' IS DISTINCT FROM p.id::text
  OR f.body #>> '{declaration,definition_id}' IS DISTINCT FROM d.id::text
  OR f.body #>> '{declaration,expected_definition_revision}' IS DISTINCT FROM d.revision::text
  OR NOT category_access(t,f.category_id,true)
  OR NOT EXISTS(SELECT 1 FROM principals person WHERE person.tenant_id=t AND person.id=f.actor_id AND person.active AND person.kind='human')
  OR NOT EXISTS(SELECT 1 FROM action_receipts r JOIN confirmations c ON c.tenant_id=r.tenant_id AND c.id=r.confirmation_id
    WHERE r.tenant_id=t AND r.id=f.receipt_id AND c.id=f.confirmation_id AND r.operation=f.operation
      AND r.category_id=f.category_id AND r.product_id=f.product_id AND r.subject_id=f.id AND r.subject_revision=f.revision
      AND r.subject_type=CASE WHEN f.operation='product.definition.publish' THEN 'definition_revision' ELSE 'definition_review' END
      AND r.actor_id=f.actor_id AND r.requester_id=f.actor_id AND r.run_id IS NULL AND r.agent_run_id IS NULL
      AND r.command_id::text=f.command->>'command_id' AND r.xmin=f.xmin
      AND r.result->'definition_digest'=f.body->'definition_digest'
      AND c.actor_id=f.actor_id AND c.operation=f.operation AND c.consumed AND c.snapshot=f.body
      AND c.subject_type='definition_revision' AND c.subject_id=d.id AND c.revision=d.revision
      AND EXISTS(SELECT 1 FROM audit_entries a WHERE a.tenant_id=t AND a.receipt_id=r.id)
      AND EXISTS(SELECT 1 FROM outbox_events e WHERE e.tenant_id=t AND e.receipt_id=r.id))
 THEN RAISE EXCEPTION 'Definition signoff requires exact named current confirmation and receipt atom' USING ERRCODE='23514'; END IF;
 IF f.operation='product.definition.review' THEN
  role=f.body #>> '{declaration,role_key}';
  IF f.actor_id=d.owner_id OR EXISTS(SELECT 1 FROM definition_specs spec
      JOIN definition_spec_current c ON c.tenant_id=spec.tenant_id AND c.current_row_id=spec.id
      WHERE spec.tenant_id=t AND spec.definition_id=d.id AND spec.writer_id=f.actor_id AND NOT c.removed)
   OR f.revision<>(f.body->>'review_revision')::integer+1
   OR NOT EXISTS(SELECT 1 FROM npi_framework_revisions framework WHERE framework.tenant_id=t AND framework.id=f.framework_id
       AND framework.document->'definition_review_roles' ? role)
   OR NOT EXISTS(SELECT 1 FROM project_members m JOIN project_member_roles r ON r.tenant_id=m.tenant_id AND r.member_id=m.id
       WHERE m.tenant_id=t AND m.project_id=p.id AND m.principal_id=f.actor_id AND m.left_at IS NULL AND r.role_key=role)
  THEN RAISE EXCEPTION 'Definition professional review requires its independent project role' USING ERRCODE='23514'; END IF;
 ELSE
  IF p.owner_id<>f.actor_id OR f.id<>d.id OR f.revision<>d.revision
   OR f.body->'can_publish' IS DISTINCT FROM 'true'::jsonb
   OR f.body->'blockers' IS DISTINCT FROM '[]'::jsonb
   OR NOT EXISTS(SELECT 1 FROM npi_framework_revisions framework WHERE framework.tenant_id=t AND framework.id=f.framework_id
       AND jsonb_typeof(framework.document->'definition_review_roles')='array'
       AND jsonb_array_length(framework.document->'definition_review_roles')>0)
  THEN RAISE EXCEPTION 'Specification freeze needs the project owner and completed current reviews' USING ERRCODE='23514'; END IF;
  FOR role IN SELECT jsonb_array_elements_text(document->'definition_review_roles') FROM npi_framework_revisions
      WHERE tenant_id=t AND id=f.framework_id LOOP
   SELECT r.body INTO check_item FROM definition_signoffs r WHERE r.tenant_id=t AND r.project_id=p.id AND r.definition_id=d.id
     AND r.framework_id=f.framework_id AND r.operation='product.definition.review'
     AND r.body->'definition_digest'=f.body->'definition_digest' AND r.body #>> '{declaration,role_key}'=role
     ORDER BY r.revision DESC LIMIT 1;
   IF check_item IS NULL OR check_item #>> '{declaration,decision}' NOT IN ('accepted','not_applicable')
    OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(f.body->'checks') item
      WHERE item->>'role_key'=role AND item #> '{review,definition_digest}'=f.body->'definition_digest'
        AND item #> '{review,declaration}'=check_item->'declaration')
   THEN RAISE EXCEPTION 'Publication requires latest same-content professional review for every configured role' USING ERRCODE='23514'; END IF;
  END LOOP;
 END IF;
END $$;
CREATE FUNCTION require_definition_signoff() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN PERFORM assert_definition_signoff(NEW.tenant_id,NEW.id); RETURN NULL; END $$;
CREATE CONSTRAINT TRIGGER definition_signoff_atom AFTER INSERT ON definition_signoffs
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_definition_signoff();

CREATE FUNCTION publish_named_definition(t uuid,target uuid) RETURNS void LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE f definition_signoffs;
BEGIN
 PERFORM assert_definition_signoff(t,target);
 SELECT * INTO STRICT f FROM definition_signoffs WHERE tenant_id=t AND id=target AND operation='product.definition.publish';
 UPDATE definition_revisions SET status='published',sealed=true,publication_receipt_id=f.receipt_id
   WHERE tenant_id=t AND id=f.definition_id AND status='draft';
 IF NOT FOUND OR m3_published_baseline_valid(t,f.category_id,f.product_id,f.definition_id,f.revision) IS DISTINCT FROM true
 THEN RAISE EXCEPTION 'Named publication requires its active complete source graph' USING ERRCODE='23514'; END IF;
END $$;
REVOKE ALL ON FUNCTION assert_definition_signoff(uuid,uuid),require_definition_signoff(),publish_named_definition(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION publish_named_definition(uuid,uuid) TO pdos_next_app;
"""


def upgrade():
    ordinary_owner()
    op.execute(SCHEMA)
    _function("protect_fixed_definition()", OLD_PUBLICATION, NEW_PUBLICATION)
    op.execute("ALTER TABLE confirmations DROP CONSTRAINT ck_confirmations_decision_deadline")
    op.execute(PREVIOUS_DEADLINE.removesuffix("))") + ",'product.definition.publish'))")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM definition_signoffs) OR EXISTS(SELECT 1 FROM confirmations WHERE operation IN ('product.definition.review','product.definition.publish'))").scalar():
        raise RuntimeError("Restore a pre-freeze backup before removing named signoff support")
    ordinary_owner()
    op.execute("ALTER TABLE confirmations DROP CONSTRAINT ck_confirmations_decision_deadline")
    op.execute(PREVIOUS_DEADLINE)
    _function("protect_fixed_definition()", NEW_PUBLICATION, OLD_PUBLICATION)
    op.execute("DROP TABLE definition_signoffs; DROP FUNCTION require_definition_signoff(); DROP FUNCTION publish_named_definition(uuid,uuid); DROP FUNCTION assert_definition_signoff(uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
