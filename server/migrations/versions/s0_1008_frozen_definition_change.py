"""Bind revisions of frozen specifications to project changes and their named approvals."""

# ruff: noqa: E501 -- installed SQL is reproduced exactly on downgrade.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1008"
down_revision = "s0_1007"
branch_labels = depends_on = None

# Before D952 a named freeze could leave the project link on its G0 version.
# The immutable publication signoff proves which project owns such a frozen basis.
REQUEST = """
CREATE FUNCTION definition_change_project(t uuid, product uuid, cr uuid, base uuid)
RETURNS uuid LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT l.project_id FROM change_request_currents c
 JOIN change_request_versions v ON v.tenant_id=c.tenant_id AND v.product_id=c.product_id
  AND v.change_id=c.change_id AND v.id=c.version_id
 JOIN project_product_links l ON l.tenant_id=t AND l.product_id=product AND l.project_id=v.project_id
 JOIN definition_revisions b ON b.tenant_id=t AND b.product_id=product AND b.id=base
  AND b.variant_id IS NOT DISTINCT FROM l.variant_id AND b.status='published'
 WHERE c.tenant_id=t AND c.product_id=product AND c.change_id=cr AND v.status<>'closed'
  AND (l.definition_id=b.id OR (l.definition_revision<b.revision AND EXISTS(
       SELECT FROM definition_signoffs f WHERE f.tenant_id=t AND f.project_id=l.project_id
       AND f.id=b.id AND f.operation='product.definition.publish' AND f.receipt_id=b.publication_receipt_id)))
$$;
REVOKE ALL ON FUNCTION definition_change_project(uuid,uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION definition_change_project(uuid,uuid,uuid,uuid) TO pdos_next_app;
"""

ORDER = """
CREATE FUNCTION definition_change_order(
 t uuid, product uuid, project uuid, cr uuid, base uuid, base_rev integer
) RETURNS uuid LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT o.order_id FROM change_request_currents c
 JOIN change_request_versions v ON v.tenant_id=c.tenant_id AND v.product_id=c.product_id
  AND v.change_id=c.change_id AND v.id=c.version_id AND v.revision=c.revision
 JOIN change_order_records o ON o.tenant_id=v.tenant_id AND o.product_id=v.product_id
  AND o.project_id=v.project_id AND o.change_id=v.change_id
  AND o.order_id::text=v.request_snapshot #>> '{orders,-1,id}'
 CROSS JOIN LATERAL (SELECT jsonb_build_object(
  'kind','spec','id',base,'revision',base_rev,'key',NULL) AS ref) spec
 WHERE c.tenant_id=t AND c.product_id=product AND c.change_id=cr AND v.project_id=project
  AND v.status IN ('approved','implementing') AND definition_change_project(t,product,cr,base)=project
  AND v.request_snapshot->'needs_recheck'='false'::jsonb
  AND o.content_sha256=v.request_snapshot #>> '{orders,-1,content_digest}'
  AND (o.order_snapshot #>> '{plan,expires_at}' IS NULL OR
       (o.order_snapshot #>> '{plan,expires_at}')::timestamptz>statement_timestamp())
  AND o.order_snapshot->'required_disciplines' @> '["engineering","manufacturing"]'::jsonb
  AND NOT EXISTS (
   SELECT FROM jsonb_array_elements_text(o.order_snapshot->'required_disciplines') role
   WHERE NOT EXISTS (SELECT FROM change_approval_records a WHERE a.order_record_id=o.id
    AND a.tenant_id=t AND a.product_id=product AND a.project_id=project AND a.change_id=cr
    AND a.discipline=role AND a.approval_snapshot->>'content_digest'=o.content_sha256
    AND (a.approval_snapshot->>'expires_at' IS NULL OR
         (a.approval_snapshot->>'expires_at')::timestamptz>statement_timestamp())))
  AND EXISTS (
   SELECT FROM jsonb_array_elements(o.order_snapshot #> '{plan,items}') item,
               jsonb_array_elements(o.order_snapshot #> '{plan,dispositions}') disp
    WHERE item #>> '{intent,kind}'='new_definition_revision'
     AND item #> '{intent,basis}' @> jsonb_build_array(spec.ref)
     AND item #> '{selection,objects}' @> jsonb_build_array(spec.ref)
     AND disp->'object'=spec.ref AND disp->>'handling'='covered_by_plan'
     AND disp->'item_ids' ? (item->>'id'))
$$;
REVOKE ALL ON FUNCTION definition_change_order(uuid,uuid,uuid,uuid,uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION definition_change_order(uuid,uuid,uuid,uuid,uuid,integer) TO pdos_next_app;
"""

DRAFT = """
CREATE FUNCTION require_definition_change_request() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE base definition_revisions;
BEGIN
 SELECT * INTO base FROM definition_revisions b WHERE b.tenant_id=NEW.tenant_id
  AND b.product_id=NEW.product_id AND b.variant_id IS NOT DISTINCT FROM NEW.variant_id
  AND b.status='published' ORDER BY b.revision DESC LIMIT 1;
 IF base.id IS NULL AND NEW.change_request_id IS NULL THEN RETURN NEW; END IF;
 IF definition_change_project(NEW.tenant_id,NEW.product_id,NEW.change_request_id,base.id) IS NULL
  OR NOT EXISTS(SELECT FROM definition_revisions p WHERE p.tenant_id=NEW.tenant_id
    AND p.product_id=NEW.product_id AND p.variant_id IS NOT DISTINCT FROM NEW.variant_id
    AND p.id=NEW.parent_definition_id AND p.revision>=base.revision AND p.revision<NEW.revision)
 THEN RAISE EXCEPTION 'Frozen definition revision requires a registered project change' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION require_definition_change_request() FROM PUBLIC;
CREATE TRIGGER frozen_definition_draft BEFORE INSERT ON definition_revisions
FOR EACH ROW EXECUTE FUNCTION require_definition_change_request();
"""

POINT = " movement=jsonb_build_object("
PUBLISH_CHECK = """
 IF EXISTS(SELECT FROM definition_revisions b WHERE b.tenant_id=t AND b.product_id=d.product_id
   AND b.variant_id IS NOT DISTINCT FROM d.variant_id AND b.status='published' AND b.id<>d.id) THEN
  PERFORM 1 FROM change_request_currents c WHERE c.tenant_id=t AND c.product_id=d.product_id
   AND c.change_id=d.change_request_id FOR SHARE;
  IF NOT EXISTS(SELECT FROM (
   SELECT b.id,b.revision FROM definition_revisions b WHERE b.tenant_id=t AND b.product_id=d.product_id
    AND b.variant_id IS NOT DISTINCT FROM d.variant_id AND b.status='published' AND b.id<>d.id
    ORDER BY b.revision DESC LIMIT 1
   ) b WHERE b.revision<d.revision
   AND f.body #> '{change_control,definition}'=jsonb_build_object('id',b.id,'revision',b.revision)
   AND EXISTS(SELECT FROM action_receipts r WHERE r.tenant_id=t AND r.id=f.receipt_id
              AND r.result->'change_control'=f.body->'change_control')
   AND f.body #>> '{change_control,change_request_id}'=d.change_request_id::text
   AND f.body #>> '{change_control,order_id}'=
     definition_change_order(t,d.product_id,f.project_id,d.change_request_id,b.id,b.revision)::text)
  THEN RAISE EXCEPTION 'Frozen definition publication requires its approved scoped ECN' USING ERRCODE='23514'; END IF;
 END IF;
"""


def upgrade():
    ordinary_owner()
    op.execute(
        "ALTER TABLE definition_revisions ADD COLUMN change_request_id uuid, "
        "ADD CONSTRAINT definition_change_request_fk FOREIGN KEY (tenant_id,product_id,change_request_id) "
        "REFERENCES change_request_currents(tenant_id,product_id,change_id)"
    )
    op.execute(REQUEST)
    op.execute(ORDER)
    op.execute(DRAFT)
    _function("publish_named_definition(uuid,uuid)", POINT, PUBLISH_CHECK + POINT)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function("publish_named_definition(uuid,uuid)", PUBLISH_CHECK + POINT, POINT)
    op.execute("DROP TRIGGER frozen_definition_draft ON definition_revisions")
    op.execute(
        "DROP FUNCTION require_definition_change_request(), "
        "definition_change_order(uuid,uuid,uuid,uuid,uuid,integer), "
        "definition_change_project(uuid,uuid,uuid,uuid)"
    )
    op.execute("ALTER TABLE definition_revisions DROP COLUMN change_request_id")
    op.execute("SET LOCAL ROLE NONE")
