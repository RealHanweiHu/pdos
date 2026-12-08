"""P263: the owner may withdraw shared experience by narrowing its continuation to themself.

A knowledge candidate's continuation kept every scope column fixed, visibility included.
It may now narrow ``category`` to ``private`` when a human writes the continuation; it
still never widens, and the rest of the scope stays fixed. The candidate's current pointer
follows: its guard lets visibility narrow the same way, and the app may update that column.
Rule pointers are unchanged.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0981"
down_revision = "s0_0980"
branch_labels = depends_on = None

_FIXED = """   OR ROW(v.category_id,v.product_id,v.project_id,v.owner_id,v.visibility,v.candidate_id)
    IS DISTINCT FROM ROW(prior.category_id,prior.product_id,prior.project_id,prior.owner_id,prior.visibility,prior.candidate_id) THEN"""
_NARROWING = """   OR ROW(v.category_id,v.product_id,v.project_id,v.owner_id,v.candidate_id)
    IS DISTINCT FROM ROW(prior.category_id,prior.product_id,prior.project_id,prior.owner_id,prior.candidate_id)
   OR (v.visibility<>prior.visibility AND NOT (prior.visibility='category' AND v.visibility='private'
    AND EXISTS(SELECT 1 FROM public.principals h WHERE h.tenant_id=t AND h.id=v.actor_id AND h.kind='human'))) THEN"""

_POINTER_FIXED = "(to_jsonb(NEW)-ARRAY['version_id','revision']) IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['version_id','revision'])"
_POINTER_NARROWING = (
    "(to_jsonb(NEW)-ARRAY['version_id','revision','visibility']) IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['version_id','revision','visibility'])"
    " AND (NEW.visibility=OLD.visibility OR (OLD.visibility='category' AND NEW.visibility='private'))"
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
    _replace_fn("public.assert_knowledge_candidate(uuid,uuid)", _FIXED, _NARROWING)
    _replace_fn("public.protect_knowledge_candidate_current()", _POINTER_FIXED, _POINTER_NARROWING)
    op.execute('GRANT UPDATE(visibility) ON public."knowledge_candidate_currents" TO pdos_next_app')
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    # Existing continuations are not re-checked; only new ones go back to the fixed rule.
    ordinary_owner()
    op.execute('REVOKE UPDATE(visibility) ON public."knowledge_candidate_currents" FROM pdos_next_app')
    _replace_fn("public.protect_knowledge_candidate_current()", _POINTER_NARROWING, _POINTER_FIXED)
    _replace_fn("public.assert_knowledge_candidate(uuid,uuid)", _NARROWING, _FIXED)
    op.execute("SET LOCAL ROLE NONE")
