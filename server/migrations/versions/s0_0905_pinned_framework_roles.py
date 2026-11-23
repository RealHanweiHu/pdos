"""Retain responsible roles in the framework pinned by active projects."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0905"
down_revision = "s0_0904"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE FUNCTION npi_project_framework_role_references(t uuid, keys text[]) RETURNS text[]
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
            SELECT coalesce(array_agg(DISTINCT outcome.value->>'role'
                                     ORDER BY outcome.value->>'role'),ARRAY[]::text[])
            FROM projects p JOIN npi_framework_revisions f
                ON f.tenant_id=p.tenant_id AND f.category_id=p.category_id AND f.id=p.framework_id
            CROSS JOIN LATERAL jsonb_array_elements(f.document->'outcomes') outcome
            WHERE p.tenant_id=t AND p.status='active' AND outcome.value->>'role'=ANY(keys)
                AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
                AND scope_actor()=scope_requester()
                AND EXISTS (
                    SELECT 1 FROM tenant_administrators a JOIN principals person
                        ON person.tenant_id=a.tenant_id AND person.id=a.principal_id
                    WHERE a.tenant_id=t AND a.principal_id=scope_actor()
                        AND a.active AND person.active AND person.kind='human'
                )
        $$;
        REVOKE ALL ON FUNCTION npi_project_framework_role_references(uuid,text[]) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION npi_project_framework_role_references(uuid,text[])
            TO pdos_next_app;
        CREATE FUNCTION protect_npi_project_framework_roles() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        DECLARE held text[];
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended(
                'project-role-catalog:'||NEW.tenant_id::text,0));
            SELECT npi_project_framework_role_references(NEW.tenant_id,
                    array_agg(DISTINCT outcome.value->>'role')) INTO held
            FROM projects p JOIN npi_framework_revisions f
                ON f.tenant_id=p.tenant_id AND f.id=p.framework_id
            CROSS JOIN LATERAL jsonb_array_elements(f.document->'outcomes') outcome
            WHERE p.tenant_id=NEW.tenant_id AND p.status='active'
                AND NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(NEW.roles) role
                    WHERE role->>'key'=outcome.value->>'role'
                );
            IF cardinality(held)>0 THEN
                RAISE EXCEPTION 'Active project framework role cannot be deleted'
                    USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION protect_npi_project_framework_roles() FROM PUBLIC;
        CREATE TRIGGER npi_pinned_role_guard BEFORE INSERT ON project_role_catalog_versions
            FOR EACH ROW EXECUTE FUNCTION protect_npi_project_framework_roles();
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP TRIGGER npi_pinned_role_guard ON project_role_catalog_versions")
    op.execute("DROP FUNCTION protect_npi_project_framework_roles()")
    op.execute("DROP FUNCTION npi_project_framework_role_references(uuid,text[])")
    op.execute("SET LOCAL ROLE NONE")
