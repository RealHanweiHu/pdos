"""Bind publication receipt authority to the new same-transaction named signoff."""

# ruff: noqa: E501 -- Keep proof predicates together.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0911"
down_revision = "s0_0910"
branch_labels = depends_on = None

OLD_AUTHORITY = "NEW.operation='product.definition.publish' AND current_user<>'pdos_next_owner'"
NEW_AUTHORITY = OLD_AUTHORITY + """ AND NOT EXISTS(
   SELECT 1 FROM definition_signoffs f JOIN projects p ON p.tenant_id=f.tenant_id AND p.id=f.project_id
   JOIN confirmations c ON c.tenant_id=f.tenant_id AND c.id=f.confirmation_id
   WHERE f.tenant_id=NEW.tenant_id AND f.id=NEW.subject_id AND f.receipt_id=NEW.id
     AND f.operation=NEW.operation AND f.product_id=NEW.product_id AND f.category_id=NEW.category_id
     AND f.revision=NEW.subject_revision AND NEW.subject_type='definition_revision'
     AND f.actor_id=p.owner_id AND f.actor_id=NEW.actor_id AND f.actor_id=NEW.requester_id
     AND f.actor_id=scope_actor() AND f.actor_id=scope_requester()
     AND NEW.run_id IS NULL AND NEW.agent_run_id IS NULL AND NEW.confirmation_id=c.id
     AND NEW.result->'definition_digest'=f.body->'definition_digest'
     AND c.actor_id=f.actor_id AND c.consumed AND c.operation=f.operation AND c.snapshot=f.body
     AND c.subject_type='definition_revision' AND c.subject_id=f.definition_id
     AND c.revision=f.revision AND category_access(f.tenant_id,f.category_id,true)
 )"""

ROLES = r"""
CREATE FUNCTION npi_review_role_references(t uuid, keys text[]) RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT coalesce(array_agg(DISTINCT role ORDER BY role),ARRAY[]::text[]) FROM (
  SELECT f.* FROM npi_framework_revisions f JOIN (
   SELECT DISTINCT ON(category_id,project_type) id FROM npi_framework_revisions
    WHERE tenant_id=t AND state<>'draft' ORDER BY category_id,project_type,revision DESC
  ) latest ON latest.id=f.id WHERE f.state='published'
  UNION SELECT f.* FROM projects p JOIN npi_framework_revisions f ON f.tenant_id=p.tenant_id AND f.id=p.framework_id
    WHERE p.tenant_id=t AND p.status='active'
 ) framework CROSS JOIN LATERAL jsonb_array_elements_text(nullif(framework.document->'definition_review_roles','null'::jsonb)) role
 WHERE role=ANY(keys) AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
  AND scope_actor()=scope_requester() AND EXISTS(SELECT 1 FROM tenant_administrators a JOIN principals person
   ON person.tenant_id=a.tenant_id AND person.id=a.principal_id
   WHERE a.tenant_id=t AND a.principal_id=scope_actor() AND a.active AND person.active AND person.kind='human')
$$;
CREATE FUNCTION protect_npi_review_roles() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE held text[];
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('project-role-catalog:'||NEW.tenant_id::text,0));
 SELECT npi_review_role_references(NEW.tenant_id,array_agg(DISTINCT role)) INTO held
 FROM npi_framework_revisions f CROSS JOIN LATERAL
  jsonb_array_elements_text(nullif(f.document->'definition_review_roles','null'::jsonb)) role
 WHERE f.tenant_id=NEW.tenant_id AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.roles) e WHERE e->>'key'=role);
 IF cardinality(held)>0 THEN RAISE EXCEPTION 'Active framework professional review role cannot be deleted' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION npi_review_role_references(uuid,text[]),protect_npi_review_roles() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION npi_review_role_references(uuid,text[]) TO pdos_next_app;
CREATE TRIGGER npi_review_role_guard BEFORE INSERT ON project_role_catalog_versions
 FOR EACH ROW EXECUTE FUNCTION protect_npi_review_roles();
"""


def upgrade():
    ordinary_owner()
    _function("m3_definition_publication_receipt_guard()", OLD_AUTHORITY, NEW_AUTHORITY)
    op.execute(ROLES)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM definition_signoffs WHERE operation='product.definition.publish')").scalar():
        raise RuntimeError("Restore a pre-publication backup before removing named authority")
    ordinary_owner()
    op.execute("DROP TRIGGER npi_review_role_guard ON project_role_catalog_versions; DROP FUNCTION protect_npi_review_roles(); DROP FUNCTION npi_review_role_references(uuid,text[])")
    _function("m3_definition_publication_receipt_guard()", NEW_AUTHORITY, OLD_AUTHORITY)
    op.execute("SET LOCAL ROLE NONE")
