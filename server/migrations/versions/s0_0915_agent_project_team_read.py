"""Server-side NPI commands can verify their requester's owned project team."""

# ruff: noqa: E501 -- complete RLS predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = 's0_0915'
down_revision = 's0_0914'
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    agent = "EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=tenant_id AND a.id=public.scope_actor() AND a.active AND a.kind='agent')"
    for table in ['project_members', 'project_member_roles']:
        owned = f"EXISTS(SELECT 1 FROM public.projects p WHERE p.tenant_id={table}.tenant_id AND p.id={table}.project_id AND p.owner_id=public.scope_requester() AND public.category_access(p.tenant_id,p.category_id))"
        principal = agent.replace('a.tenant_id=tenant_id', f'a.tenant_id={table}.tenant_id')
        op.execute(f'CREATE POLICY npi_team_verification ON public.{table} FOR SELECT TO pdos_next_app USING({principal} AND {owned})')
    op.execute("CREATE POLICY npi_role_verification ON public.project_role_catalog_versions FOR SELECT TO pdos_next_app USING(EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=project_role_catalog_versions.tenant_id AND a.id=public.scope_actor() AND a.active AND a.kind='agent') AND EXISTS(SELECT 1 FROM public.projects p WHERE p.tenant_id=project_role_catalog_versions.tenant_id AND p.owner_id=public.scope_requester() AND public.category_access(p.tenant_id,p.category_id)))")
    op.execute('SET LOCAL ROLE NONE')


def downgrade():
    ordinary_owner()
    for table in ['project_members', 'project_member_roles']:
        op.execute(f'DROP POLICY npi_team_verification ON public.{table}')
    op.execute('DROP POLICY npi_role_verification ON public.project_role_catalog_versions')
    op.execute('SET LOCAL ROLE NONE')
