"""P244: allow any named human product manager to self-approve proposals in all tenants."""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0966"
down_revision = "s0_0965"
branch_labels = depends_on = None

_PILOT_REVIEWER = (
    "(x.owner_id<>sub.reviewer_id OR EXISTS("
    "SELECT 1 FROM public.tenant_pilot_admissions pa WHERE pa.tenant_id=t AND pa.active))"
)
_PM_REVIEWER = "(x.owner_id<>sub.reviewer_id OR g.product_manager)"

_PILOT_ATOM = (
    "OR (NEW.owner_id=NEW.reviewer_id AND NOT EXISTS("
    "SELECT 1 FROM public.tenant_pilot_admissions pa "
    "WHERE pa.tenant_id=NEW.tenant_id AND pa.active)) THEN"
)
_PM_ATOM = (
    "OR (NEW.owner_id=NEW.reviewer_id AND NOT EXISTS("
    "SELECT 1 FROM public.grants g "
    "WHERE g.tenant_id=NEW.tenant_id AND g.category_id=NEW.category_id "
    "AND g.principal_id=NEW.reviewer_id AND g.product_manager "
    "AND (g.expires_at IS NULL OR g.expires_at>now()))) THEN"
)


def _replace_fn(regprocedure: str, before: str, after: str) -> None:
    bind = op.get_bind()
    body = bind.exec_driver_sql(
        f"SELECT pg_get_functiondef('{regprocedure}'::regprocedure)"
    ).scalar_one()
    if body.count(before) != 1:
        raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
    bind.exec_driver_sql(
        body.replace(before, after),
        execution_options={"no_parameters": True},
    )


def upgrade():
    ordinary_owner()
    op.execute("""
CREATE OR REPLACE FUNCTION public.guard_g0_pilot_self_review() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE reviewer uuid;
BEGIN
 reviewer=COALESCE((to_jsonb(NEW)->>'reviewer_id')::uuid,(to_jsonb(NEW)->>'decided_by')::uuid);
 IF reviewer=NEW.owner_id THEN
  IF public.scope_actor() IS DISTINCT FROM reviewer OR public.scope_requester() IS DISTINCT FROM reviewer
   OR NOT EXISTS(SELECT 1 FROM public.principals p JOIN public.grants g
    ON g.tenant_id=p.tenant_id AND g.principal_id=p.id
    WHERE p.tenant_id=NEW.tenant_id AND p.id=reviewer AND p.kind='human' AND p.active
     AND g.category_id=NEW.category_id AND g.product_manager AND (g.expires_at IS NULL OR g.expires_at>now())) THEN
   RAISE EXCEPTION 'G0 owner review requires the named human product manager' USING ERRCODE='42501';
  END IF;
 END IF;
 RETURN NEW;
END $$
""")
    _replace_fn("public.m3_reviewer(uuid,uuid,uuid)", _PILOT_REVIEWER, _PM_REVIEWER)
    _replace_fn("public.m3_atom_guard()", _PILOT_ATOM, _PM_ATOM)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _replace_fn("public.m3_atom_guard()", _PM_ATOM, _PILOT_ATOM)
    _replace_fn("public.m3_reviewer(uuid,uuid,uuid)", _PM_REVIEWER, _PILOT_REVIEWER)
    op.execute("""
CREATE OR REPLACE FUNCTION public.guard_g0_pilot_self_review() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE reviewer uuid;
BEGIN
 reviewer=COALESCE((to_jsonb(NEW)->>'reviewer_id')::uuid,(to_jsonb(NEW)->>'decided_by')::uuid);
 IF reviewer=NEW.owner_id THEN
  PERFORM 1 FROM public.tenant_pilot_admissions WHERE tenant_id=NEW.tenant_id AND active FOR SHARE;
  IF NOT FOUND THEN
   RAISE EXCEPTION 'G0 owner review requires an active pilot tenant' USING ERRCODE='23514';
  END IF;
  IF public.scope_actor() IS DISTINCT FROM reviewer OR public.scope_requester() IS DISTINCT FROM reviewer
   OR NOT EXISTS(SELECT 1 FROM public.principals p JOIN public.grants g
    ON g.tenant_id=p.tenant_id AND g.principal_id=p.id
    WHERE p.tenant_id=NEW.tenant_id AND p.id=reviewer AND p.kind='human' AND p.active
     AND g.category_id=NEW.category_id AND g.product_manager AND (g.expires_at IS NULL OR g.expires_at>now())) THEN
   RAISE EXCEPTION 'G0 owner review requires the named human product manager' USING ERRCODE='42501';
  END IF;
 END IF;
 RETURN NEW;
END $$
""")
    op.execute("SET LOCAL ROLE NONE")
