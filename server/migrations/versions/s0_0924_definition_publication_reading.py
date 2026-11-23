"""Read a new named freeze receipt through its exact project and definition audience."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0924"
down_revision = "s0_0923"
branch_labels = depends_on = None

SQL = """
CREATE FUNCTION definition_freeze_receipt_visible(
 t uuid,c uuid,p uuid,kind text,target uuid,ver integer,receipt uuid,actor uuid)
RETURNS boolean LANGUAGE sql STABLE STRICT SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT kind='definition_revision' AND category_access(t,c,false) AND EXISTS(
  SELECT 1 FROM definition_signoffs f
  JOIN definition_revisions d ON d.tenant_id=f.tenant_id AND d.id=f.definition_id
  JOIN projects project ON project.tenant_id=f.tenant_id AND project.id=f.project_id
  JOIN products model ON model.tenant_id=d.tenant_id AND model.id=d.product_id
  WHERE f.tenant_id=t AND f.category_id=c AND f.product_id=p
   AND f.operation='product.definition.publish' AND f.id=target AND f.definition_id=target
   AND f.revision=ver AND f.receipt_id=receipt AND f.actor_id=actor
   AND d.category_id=c AND d.product_id=p AND d.revision=ver AND d.status='published'
   AND d.sealed AND d.publication_receipt_id=receipt
   AND project.category_id=c AND project.product_id=p
   AND source_object_audience(t,c,'projects',project.id,project.owner_id,project.visibility)
   AND source_object_audience(t,c,'products',model.id,model.owner_id,model.visibility)
   AND source_object_audience(t,c,'definition_revisions',d.id,d.owner_id,d.visibility)
   AND definition_sources_visible(t,c,p,d.id))
$$;
REVOKE ALL ON FUNCTION definition_freeze_receipt_visible(
 uuid,uuid,uuid,text,uuid,integer,uuid,uuid) FROM PUBLIC,pdos_agent;
GRANT EXECUTE ON FUNCTION definition_freeze_receipt_visible(
 uuid,uuid,uuid,text,uuid,integer,uuid,uuid) TO pdos_next_app;
CREATE POLICY definition_freeze_project_read ON action_receipts FOR SELECT TO pdos_next_app
 USING(definition_freeze_receipt_visible(tenant_id,category_id,product_id,subject_type::text,
  subject_id,subject_revision,id,actor_id));
"""


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP POLICY definition_freeze_project_read ON action_receipts")
    op.execute(
        "DROP FUNCTION definition_freeze_receipt_visible("
        "uuid,uuid,uuid,text,uuid,integer,uuid,uuid)"
    )
    op.execute("SET LOCAL ROLE NONE")
