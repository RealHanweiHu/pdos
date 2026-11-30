"""Record pre-Build issues and concept costs under the project's current audience."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0953"
down_revision = "s0_0952"
branch_labels = depends_on = None
TABLE = "project_tracking_entries"
VISIBLE = """
tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
AND public.scope_actor()=public.scope_requester()
AND EXISTS (SELECT FROM principals a WHERE a.id=public.scope_actor() AND a.active
 AND a.kind='human')
AND EXISTS (SELECT FROM projects p JOIN products m ON m.id=p.product_id
 WHERE p.tenant_id=project_tracking_entries.tenant_id AND p.id=project_tracking_entries.project_id
 AND p.product_id=project_tracking_entries.product_id
 AND p.category_id=project_tracking_entries.category_id)
"""


def upgrade():
    ordinary_owner()
    op.execute("ALTER TABLE proposal_submissions ADD COLUMN missing_inputs_reason text")
    op.execute("""
        CREATE TABLE project_tracking_entries (
          id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL,
          product_id uuid NOT NULL, project_id uuid NOT NULL, created_at timestamptz NOT NULL,
          actor_id uuid NOT NULL, request_key uuid NOT NULL, kind text NOT NULL, issue_id uuid,
          cost_revision integer, body jsonb NOT NULL,
          FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
          FOREIGN KEY(tenant_id,category_id,product_id)
            REFERENCES products(tenant_id,category_id,id),
          FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id),
          UNIQUE(project_id,id), FOREIGN KEY(project_id,issue_id)
            REFERENCES project_tracking_entries(project_id,id),
          UNIQUE(project_id,actor_id,request_key), UNIQUE(project_id,issue_id),
          UNIQUE(project_id,cost_revision),
          CHECK(kind IN ('issue','close','cost') AND (kind='close')=(issue_id IS NOT NULL)
            AND (kind='cost')=(cost_revision IS NOT NULL) AND cost_revision>0)
        )""")
    for name, columns in (
        ("ix_project_tracking_kind", "tenant_id,project_id,kind"),
        ("ix_project_tracking_entries_tenant_id", "tenant_id"),
        ("ix_project_tracking_entries_category_id", "category_id"),
    ):
        op.execute(f"CREATE INDEX {name} ON {TABLE} ({columns})")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC, pdos_agent, pdos_next_app")
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO pdos_next_app")
    op.execute(
        f"CREATE POLICY tracking_read ON {TABLE} FOR SELECT TO pdos_next_app USING ({VISIBLE})"
    )
    op.execute(f"""CREATE POLICY tracking_append ON {TABLE} FOR INSERT TO pdos_next_app
        WITH CHECK ({VISIBLE} AND actor_id=public.scope_actor()
        AND category_id=nullif(current_setting('pdos.category_id',true),'')::uuid
        AND EXISTS (SELECT FROM grants g WHERE g.tenant_id=project_tracking_entries.tenant_id
          AND g.category_id=project_tracking_entries.category_id AND g.principal_id=actor_id
          AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>statement_timestamp()))
        AND (EXISTS(SELECT FROM projects p WHERE p.id=project_tracking_entries.project_id
            AND p.owner_id=public.scope_actor())
          OR (kind<>'cost' AND EXISTS (SELECT FROM project_members m
            WHERE m.project_id=project_tracking_entries.project_id
            AND m.principal_id=public.scope_actor()
            AND m.left_at IS NULL))))""")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute(f"DROP TABLE {TABLE}")
    op.execute("ALTER TABLE proposal_submissions DROP COLUMN missing_inputs_reason")
    op.execute("SET LOCAL ROLE NONE")
