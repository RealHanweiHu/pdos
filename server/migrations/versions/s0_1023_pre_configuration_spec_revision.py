"""P280 / D987: a frozen specification needs a change request only once it was used.

D957 (s0_1008) required every revision of a frozen definition to carry a registered
change request and its publication an approved change order. A change request must be
based on a real issue, CAPA or located field feedback, which only exist after a build,
so a specification frozen at design review could not be revised before any build.

Change control now starts when an engineering configuration of the same product line
(product and variant) uses any of its definitions. Before that, a revision is drafted
and frozen through the ordinary named review and freeze. A draft that does carry a
change request keeps the full D957 check, and so does every revision once a
configuration exists (also when one appeared between drafting and freezing).
"""

# ruff: noqa: E501 -- installed SQL is reproduced exactly on downgrade.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1023"
down_revision = "s0_1022"
branch_labels = depends_on = None

CONTROLLED = """
CREATE FUNCTION definition_change_controlled(t uuid, product uuid, variant uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 -- Definer: a configuration the caller cannot read still starts change control.
 -- Fail closed (agy D987 review): a caller outside this tenant or without read access
 -- to the model learns nothing and gets no relaxation.
 SELECT NOT (
   t IS NOT DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid
   AND EXISTS(SELECT FROM products p WHERE p.tenant_id=t AND p.id=product
    AND category_access(t,p.category_id)
    AND source_object_audience(t,p.category_id,'products',p.id,p.owner_id,p.visibility)))
  OR EXISTS(SELECT FROM engineering_configurations e JOIN definition_revisions d
  ON d.tenant_id=e.tenant_id AND d.product_id=e.product_id AND d.id=e.definition_id
  WHERE e.tenant_id=t AND e.product_id=product AND d.variant_id IS NOT DISTINCT FROM variant)
$$;
REVOKE ALL ON FUNCTION definition_change_controlled(uuid,uuid,uuid)
 FROM PUBLIC, pdos_agent, pdos_next_auth, pdos_next_dispatch;
GRANT EXECUTE ON FUNCTION definition_change_controlled(uuid,uuid,uuid) TO pdos_next_app;
"""

DRAFT = "public.require_definition_change_request()"
DRAFT_CHANGES = [
    (
        " IF base.id IS NULL AND NEW.change_request_id IS NULL THEN RETURN NEW; END IF;",
        # Same lock as lifecycle_reference takes next, so a configuration created
        # concurrently is either committed and counted or waits for this draft.
        " IF NEW.change_request_id IS NULL AND base.id IS NOT NULL THEN\n"
        "  PERFORM 1 FROM products WHERE tenant_id=NEW.tenant_id AND id=NEW.product_id FOR UPDATE;\n"
        " END IF;\n"
        " IF NEW.change_request_id IS NULL AND (base.id IS NULL\n"
        "  OR NOT definition_change_controlled(NEW.tenant_id,NEW.product_id,NEW.variant_id)) THEN RETURN NEW; END IF;",
    )
]

PUBLISH = "public.publish_named_definition(uuid,uuid)"
PUBLISH_CHANGES = [
    (
        "AND b.status='published' AND b.id<>d.id) THEN\n  PERFORM 1 FROM change_request_currents",
        "AND b.status='published' AND b.id<>d.id)\n"
        "   AND (d.change_request_id IS NOT NULL OR definition_change_controlled(t,d.product_id,d.variant_id)) THEN\n"
        "  PERFORM 1 FROM change_request_currents",
    )
]


def upgrade():
    ordinary_owner()
    op.execute(CONTROLLED)
    for previous, updated in DRAFT_CHANGES:
        _function(DRAFT, previous, updated)
    for previous, updated in PUBLISH_CHANGES:
        _function(PUBLISH, previous, updated)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for previous, updated in reversed(PUBLISH_CHANGES):
        _function(PUBLISH, updated, previous)
    for previous, updated in reversed(DRAFT_CHANGES):
        _function(DRAFT, updated, previous)
    op.execute("DROP FUNCTION definition_change_controlled(uuid,uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
