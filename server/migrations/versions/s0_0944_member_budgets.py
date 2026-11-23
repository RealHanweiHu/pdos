"""A current tenant administrator may configure one active human member's model budget (P47 item 5).

Members keep reading and settling only their own wallets. An administrator acting
as themselves additionally reads tenant wallets, inserts a wallet for an active
human member, and may only deactivate a member's wallet; limits and usage stay
guarded by ``kernel_budget_guard``.
"""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0944"
down_revision = "s0_0943"
branch_labels = depends_on = None

TENANT = "tenant_id=NULLIF(current_setting('pdos.tenant_id',true),'')::uuid"
OWN = "requester_id=scope_requester()"


def upgrade():
    ordinary_owner()
    # Read-only check (no row locks) so snapshot reads can use it.
    op.execute("""CREATE FUNCTION budget_admin_reader() RETURNS boolean
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
      SELECT scope_actor() IS NOT DISTINCT FROM scope_requester() AND EXISTS (
        SELECT 1 FROM tenant_administrators a
        JOIN principals p ON p.tenant_id=a.tenant_id AND p.id=a.principal_id
        WHERE a.tenant_id=NULLIF(current_setting('pdos.tenant_id',true),'')::uuid
        AND a.principal_id=scope_actor() AND a.active AND p.active AND p.kind='human') $$""")
    op.execute("""CREATE FUNCTION budget_member_assignable(member uuid) RETURNS boolean
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
      SELECT EXISTS (SELECT 1 FROM principals p
        WHERE p.tenant_id=NULLIF(current_setting('pdos.tenant_id',true),'')::uuid
        AND p.id=member AND p.active AND p.kind='human') $$""")
    for name in ("budget_admin_reader()", "budget_member_assignable(uuid)"):
        op.execute(f"REVOKE ALL ON FUNCTION {name} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {name} TO pdos_next_app")
    op.execute(f"""ALTER POLICY budget_read ON agent_validation_budgets USING (
      {TENANT} AND ({OWN} OR (SELECT budget_admin_reader())))""")
    op.execute(f"""ALTER POLICY budget_provision ON agent_validation_budgets WITH CHECK (
      {TENANT} AND kernel_admin_authorized()
      AND ({OWN} OR budget_member_assignable(requester_id)))""")
    op.execute(f"""ALTER POLICY budget_settle ON agent_validation_budgets USING (
      {TENANT} AND ({OWN} OR (SELECT kernel_admin_authorized())))
      WITH CHECK ({OWN} OR (active IS FALSE AND (SELECT kernel_admin_authorized())))""")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute(f"ALTER POLICY budget_read ON agent_validation_budgets USING ({TENANT} AND {OWN})")
    op.execute(f"""ALTER POLICY budget_provision ON agent_validation_budgets WITH CHECK (
      {TENANT} AND {OWN} AND kernel_admin_authorized())""")
    op.execute(f"""ALTER POLICY budget_settle ON agent_validation_budgets
      USING ({TENANT} AND {OWN}) WITH CHECK ({OWN})""")
    op.execute("DROP FUNCTION budget_member_assignable(uuid)")
    op.execute("DROP FUNCTION budget_admin_reader()")
    op.execute("SET LOCAL ROLE NONE")
