"""Role-scoped specification review and receipt-bound project definition advancement."""

# ruff: noqa: E501 -- frozen SQL fragments must match the installed function text.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1002"
down_revision = "s0_1001"
branch_labels = depends_on = None

# Mirror npi.planning.assignments, including a departed member or an expired write grant.
CANDIDATES = """
CREATE FUNCTION definition_review_candidates(t uuid, c uuid, project uuid, role_key_arg text)
RETURNS uuid[] LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT ARRAY(SELECT m.principal_id FROM project_members m
  JOIN project_member_roles r ON r.tenant_id=m.tenant_id AND r.project_id=m.project_id AND r.member_id=m.id
  JOIN principals person ON person.tenant_id=m.tenant_id AND person.id=m.principal_id
  JOIN grants g ON g.tenant_id=t AND g.category_id=c AND g.principal_id=m.principal_id
  WHERE m.tenant_id=t AND m.project_id=project AND m.left_at IS NULL AND r.role_key=role_key_arg
   AND person.active AND person.kind='human' AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>statement_timestamp())
   AND coalesce((SELECT EXISTS(SELECT FROM jsonb_array_elements(v.roles) item
                 WHERE item->>'key'=role_key_arg AND item->'active'='true'::jsonb)
                 FROM project_role_catalog_versions v WHERE v.tenant_id=t ORDER BY revision DESC LIMIT 1),true)
  ORDER BY m.principal_id)
$$;
REVOKE ALL ON FUNCTION definition_review_candidates(uuid,uuid,uuid,text) FROM PUBLIC;
"""

AUTHOR = """f.actor_id=d.owner_id OR EXISTS(SELECT 1 FROM definition_specs spec
      JOIN definition_spec_current c ON c.tenant_id=spec.tenant_id AND c.current_row_id=spec.id
      WHERE spec.tenant_id=t AND spec.definition_id=d.id AND spec.writer_id=f.actor_id AND NOT c.removed)"""
OLD_MEMBER = """NOT EXISTS(SELECT 1 FROM project_members m JOIN project_member_roles r ON r.tenant_id=m.tenant_id AND r.member_id=m.id
       WHERE m.tenant_id=t AND m.project_id=p.id AND m.principal_id=f.actor_id AND m.left_at IS NULL AND r.role_key=role)"""
SIGNOFF = "assert_definition_signoff(uuid,uuid)"
PUBLISH = "publish_named_definition(uuid,uuid)"
PUBLISH_END = """THEN RAISE EXCEPTION 'Named publication requires its active complete source graph' USING ERRCODE='23514'; END IF;"""
ADVANCE = """
 SELECT * INTO STRICT link FROM project_product_links WHERE tenant_id=t AND category_id=f.category_id
  AND project_id=f.project_id AND product_id=f.product_id FOR UPDATE;
 SELECT * INTO STRICT d FROM definition_revisions WHERE tenant_id=t AND id=f.definition_id;
 movement=jsonb_build_object('previous',jsonb_build_object('id',link.definition_id,'revision',link.definition_revision),
                             'current',jsonb_build_object('id',d.id,'revision',d.revision));
 IF link.variant_id IS DISTINCT FROM d.variant_id OR link.definition_revision>d.revision
  OR f.body->'project_definition_link' IS DISTINCT FROM movement
  OR NOT EXISTS(SELECT FROM action_receipts r WHERE r.tenant_id=t AND r.id=f.receipt_id
     AND r.result->'project_definition_link'=movement AND r.result->>'project_id'=f.project_id::text)
 THEN RAISE EXCEPTION 'Named publication must match the fixed project definition and its receipt' USING ERRCODE='23514'; END IF;
 IF link.definition_id<>d.id THEN
  UPDATE project_product_links SET definition_id=d.id,definition_revision=d.revision WHERE id=link.id;
 END IF;"""

# Keep every other fixed_snapshot trigger on its original, unconditional rejection path.
LINK_GUARD = """
CREATE FUNCTION protect_published_project_link() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF TG_OP='UPDATE' AND current_user='pdos_next_owner' THEN
  IF NEW.definition_revision>OLD.definition_revision
   AND (to_jsonb(NEW)-ARRAY['definition_id','definition_revision'])=(to_jsonb(OLD)-ARRAY['definition_id','definition_revision'])
   AND EXISTS(SELECT FROM definition_signoffs f
    JOIN action_receipts r ON r.tenant_id=f.tenant_id AND r.id=f.receipt_id AND r.xmin=f.xmin
    JOIN definition_revisions d ON d.tenant_id=f.tenant_id AND d.id=f.definition_id AND d.xmin=f.xmin
    WHERE f.tenant_id=NEW.tenant_id AND f.category_id=NEW.category_id AND f.project_id=NEW.project_id
     AND f.product_id=NEW.product_id AND f.id=NEW.definition_id AND f.definition_id=f.id AND f.revision=NEW.definition_revision
     AND f.actor_id=scope_actor() AND f.actor_id=scope_requester() AND f.operation='product.definition.publish'
     AND d.product_id=NEW.product_id AND d.variant_id IS NOT DISTINCT FROM NEW.variant_id AND d.revision=f.revision
     AND d.status='published' AND d.sealed AND d.publication_receipt_id=r.id
     AND r.operation=f.operation AND r.subject_id=d.id AND r.subject_revision=d.revision
     AND r.xmin::text::bigint=pg_current_xact_id()::text::bigint%4294967296
     AND r.result->'project_definition_link'=jsonb_build_object(
       'previous',jsonb_build_object('id',OLD.definition_id,'revision',OLD.definition_revision),
       'current',jsonb_build_object('id',NEW.definition_id,'revision',NEW.definition_revision)))
  THEN RETURN NEW; END IF;
 END IF;
 RAISE EXCEPTION 'Project definition link requires its same-transaction named publication' USING ERRCODE='23514';
END $$;
REVOKE ALL ON FUNCTION protect_published_project_link() FROM PUBLIC;
"""

OLD_CHECK = "IF check_item IS NULL OR check_item #>> '{declaration,decision}'"
NEW_CHECK = """IF (check_item->'self_reviewed'='true'::jsonb AND
       definition_review_candidates(t,f.category_id,p.id,role) IS DISTINCT FROM ARRAY[reviewer])
    OR check_item IS NULL OR check_item #>> '{declaration,decision}'"""
# This trigger is deferred until commit. A publication signoff without the matching
# published header and project link cannot leave a successful receipt behind.
POSTCONDITION = """
 IF NEW.operation='product.definition.publish' AND NOT EXISTS(
  SELECT FROM project_product_links link JOIN definition_revisions d
   ON d.tenant_id=link.tenant_id AND d.product_id=link.product_id AND d.id=link.definition_id AND d.revision=link.definition_revision
   WHERE link.tenant_id=NEW.tenant_id AND link.category_id=NEW.category_id AND link.project_id=NEW.project_id
    AND d.id=NEW.definition_id AND d.status='published' AND d.publication_receipt_id=NEW.receipt_id)
 THEN RAISE EXCEPTION 'Publication did not fix the named project definition' USING ERRCODE='23514'; END IF;"""
EDITS = [
    ("require_definition_signoff()", "RETURN NULL;", POSTCONDITION + " RETURN NULL;"),
    (
        SIGNOFF,
        "role text; check_item jsonb;",
        "role text; check_item jsonb; reviewer uuid; candidates uuid[]; authored boolean;",
    ),
    (
        SIGNOFF,
        "  IF " + AUTHOR,
        """  candidates=definition_review_candidates(t,f.category_id,p.id,role);
  authored="""
        + AUTHOR
        + """;
  IF f.body->'self_reviewed' IS DISTINCT FROM to_jsonb(authored)
   OR (authored AND (candidates<>ARRAY[f.actor_id]
       OR jsonb_typeof(f.body #> '{declaration,reason}') IS DISTINCT FROM 'string'
       OR length(regexp_replace(f.body #>> '{declaration,reason}', '^[[:space:]]+|[[:space:]]+$','','g'))<3))""",
    ),
    (SIGNOFF, OLD_MEMBER, "NOT (f.actor_id=ANY(candidates))"),
    (SIGNOFF, "SELECT r.body INTO check_item", "SELECT r.body,r.actor_id INTO check_item,reviewer"),
    (SIGNOFF, OLD_CHECK, NEW_CHECK),
    (
        SIGNOFF,
        "AND item #> '{review,declaration}'=check_item->'declaration'",
        """AND item #> '{review,declaration}'=check_item->'declaration'
        AND coalesce(item #> '{review,self_reviewed}','false'::jsonb)=coalesce(check_item->'self_reviewed','false'::jsonb)""",
    ),
    (
        PUBLISH,
        "DECLARE f definition_signoffs;",
        "DECLARE f definition_signoffs; link project_product_links; d definition_revisions; movement jsonb;",
    ),
    (PUBLISH, PUBLISH_END, PUBLISH_END + ADVANCE),
]


def _guard(function):
    op.execute("DROP TRIGGER fixed_snapshot ON project_product_links")
    op.execute(
        f"CREATE TRIGGER fixed_snapshot BEFORE UPDATE OR DELETE ON project_product_links FOR EACH ROW EXECUTE FUNCTION {function}()"
    )


def upgrade():
    ordinary_owner()
    op.execute(CANDIDATES)
    op.execute(LINK_GUARD)
    _guard("protect_published_project_link")
    for signature, before, after in EDITS:
        _function(signature, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for signature, before, after in reversed(EDITS):
        _function(signature, after, before)
    _guard("protect_next_snapshot")
    op.execute(
        "DROP FUNCTION protect_published_project_link(), definition_review_candidates(uuid,uuid,uuid,text)"
    )
    op.execute("SET LOCAL ROLE NONE")
