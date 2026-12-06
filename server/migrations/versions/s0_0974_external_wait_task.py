"""P253 step 3: an external wait may name the project task it holds up.

Optional `task` on creation (`{id, revision}` of a task of the same project, as read then);
the database checks that this exact task version exists in the wait's own project and keeps
it in the wait body. Waits without it keep bodies without the key, so every existing wait and
every later action is unchanged. A blocking open wait shows its task as 受阻 (read only).
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0974"
down_revision = "s0_0973"
branch_labels = depends_on = None

_BUILD = "   RAISE EXCEPTION 'Waiting Build must bind its actual project and version' USING ERRCODE='23514'; END IF;"
_NEW_BUILD = (
    _BUILD
    + "\n  IF coalesce(record->'task','null'::jsonb)<>'null'::jsonb AND NOT EXISTS(\n"
    "   SELECT 1 FROM public.work_task_versions w WHERE w.tenant_id=t AND w.category_id=v.category_id\n"
    "    AND w.product_id=v.product_id AND w.project_id=v.project_id AND w.task_id::text=record->'task'->>'id'\n"
    "    AND w.revision::text=record->'task'->>'revision') THEN\n"
    "   RAISE EXCEPTION 'Waiting task must bind an actual task version of its project' USING ERRCODE='23514'; END IF;"
)

_TAIL = "'initiation',NULL,'delivery',NULL,'counterparty_commitment',NULL,'reply',NULL,'last_closure',NULL,'transfer',NULL);"
_NEW_TAIL = (
    "'initiation',NULL,'delivery',NULL,'counterparty_commitment',NULL,'reply',NULL,'last_closure',NULL,'transfer',NULL)\n"
    "   || CASE WHEN coalesce(record->'task','null'::jsonb)<>'null'::jsonb\n"
    "      THEN jsonb_build_object('task',record->'task') ELSE '{}'::jsonb END;"
)

_CHANGES = ((_BUILD, _NEW_BUILD), (_TAIL, _NEW_TAIL))


def _replace_fn(regprocedure: str, before: str, after: str) -> None:
    bind = op.get_bind()
    body = bind.exec_driver_sql(
        f"SELECT pg_get_functiondef('{regprocedure}'::regprocedure)"
    ).scalar_one()
    if body.count(before) != 1:
        raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
    bind.exec_driver_sql(
        body.replace(before, after, 1),
        execution_options={"no_parameters": True},
    )


def upgrade() -> None:
    ordinary_owner()
    for before, after in _CHANGES:
        _replace_fn("assert_external_wait(uuid,uuid)", before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    for before, after in reversed(_CHANGES):
        _replace_fn("assert_external_wait(uuid,uuid)", after, before)
    op.execute("SET LOCAL ROLE NONE")
