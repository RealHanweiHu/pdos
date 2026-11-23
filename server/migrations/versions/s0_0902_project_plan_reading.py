"""Read applied project plans through the existing project audience."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0902"
down_revision = "s0_0901"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE FUNCTION project_applied_plan_reader(
            t uuid, category uuid, product uuid, project uuid, target uuid, kind text
        ) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $$
            SELECT t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
                AND scope_actor()=scope_requester() AND category_access(t,category)
                AND upstream_row_visible(t,category,product,'projects',project)
                AND EXISTS (
                    SELECT 1 FROM projects p JOIN plan_revisions r
                        ON r.tenant_id=p.tenant_id AND r.project_id=p.id
                            AND r.product_id=p.product_id
                    JOIN plan_proposals d ON d.tenant_id=r.tenant_id AND d.id=r.proposal_id
                    WHERE p.tenant_id=t AND p.category_id=category AND p.product_id=product
                        AND p.id=project AND d.project_id=p.id AND d.product_id=p.product_id
                        AND r.owner_id=p.owner_id AND d.owner_id=p.owner_id
                        AND ((kind='plan' AND r.id=target) OR (kind='proposal' AND d.id=target))
                        AND EXISTS (
                            SELECT 1 FROM action_receipts a WHERE a.tenant_id=t
                                AND a.subject_type='plan_revision' AND a.subject_id=r.id
                                AND a.subject_revision=r.revision AND a.category_id=category
                                AND a.product_id=product AND a.operation='work.plan.apply'
                        )
                )
        $$;
        REVOKE ALL ON FUNCTION project_applied_plan_reader(
            uuid,uuid,uuid,uuid,uuid,text
        ) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION project_applied_plan_reader(
            uuid,uuid,uuid,uuid,uuid,text
        ) TO pdos_next_app;
        CREATE POLICY project_applied_plan_read ON plan_revisions FOR SELECT TO pdos_next_app
            USING (project_applied_plan_reader(
                tenant_id,category_id,product_id,project_id,id,'plan'
            ));
        CREATE POLICY project_applied_plan_read ON plan_proposals FOR SELECT TO pdos_next_app
            USING (project_applied_plan_reader(
                tenant_id,category_id,product_id,project_id,id,'proposal'
            ));
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP POLICY project_applied_plan_read ON plan_proposals")
    op.execute("DROP POLICY project_applied_plan_read ON plan_revisions")
    op.execute("DROP FUNCTION project_applied_plan_reader(uuid,uuid,uuid,uuid,uuid,text)")
    op.execute("SET LOCAL ROLE NONE")
