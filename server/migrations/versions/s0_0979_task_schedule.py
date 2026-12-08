"""P258 / D858: a task carries its own place in the plan (`body.schedule`).

Set when the task is created, changed only by a task edit (`work.task.revise`, action `edit`)
by whoever may maintain the task then; every other action keeps it as it was. Stored in the
task version body like `due_at` (s0_0971), so its history is the task's own versions; tasks
without one keep bodies without the key.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0979"
down_revision = "s0_0978"
branch_labels = depends_on = None

_SCHEDULE_CREATED = "v.body->'schedule' IS DISTINCT FROM v.command->'envelope'->'payload'->'schedule'"
_CREATE = (
    "   OR (v.body->>'due_at')::timestamptz IS DISTINCT FROM (v.command->'envelope'->'payload'->>'due_at')::timestamptz THEN\n"
    "   RAISE EXCEPTION 'Created task records proposed work only'"
)
_NEW_CREATE = (
    "   OR (v.body->>'due_at')::timestamptz IS DISTINCT FROM (v.command->'envelope'->'payload'->>'due_at')::timestamptz\n"
    f"   OR {_SCHEDULE_CREATED} THEN\n"
    "   RAISE EXCEPTION 'Created task records proposed work only'"
)

_REVISE = "allowed=allowed||ARRAY['title','goal','outcomes','cancellation','merged_from','merged_outcome_links','due_at'];"
_NEW_REVISE = "allowed=allowed||ARRAY['title','goal','outcomes','cancellation','merged_from','merged_outcome_links','due_at','schedule'];"

_EDIT_SAME = (
    "   OR (v.body-ARRAY['revision','title','goal','outcomes','due_at']) IS DISTINCT FROM\n"
    "      (prior.body-ARRAY['revision','title','goal','outcomes','due_at'])\n"
    "   OR (v.body->'title'=prior.body->'title' AND v.body->'goal'=prior.body->'goal'\n"
    "       AND v.body->'outcomes'=prior.body->'outcomes'\n"
    "       AND (v.body->>'due_at')::timestamptz IS NOT DISTINCT FROM (prior.body->>'due_at')::timestamptz)"
)
_NEW_EDIT_SAME = (
    "   OR (v.body-ARRAY['revision','title','goal','outcomes','due_at','schedule']) IS DISTINCT FROM\n"
    "      (prior.body-ARRAY['revision','title','goal','outcomes','due_at','schedule'])\n"
    "   OR (v.body->'title'=prior.body->'title' AND v.body->'goal'=prior.body->'goal'\n"
    "       AND v.body->'outcomes'=prior.body->'outcomes'\n"
    "       AND (v.body->>'due_at')::timestamptz IS NOT DISTINCT FROM (prior.body->>'due_at')::timestamptz\n"
    "       AND v.body->'schedule' IS NOT DISTINCT FROM prior.body->'schedule')"
)
_EDIT_DUE = (
    "  IF (v.body->>'due_at')::timestamptz IS DISTINCT FROM coalesce((declaration->>'due_at')::timestamptz,(prior.body->>'due_at')::timestamptz)\n"
    "  THEN RAISE EXCEPTION 'Task edit differs from its named declaration' USING ERRCODE='23514'; END IF;"
)
_NEW_EDIT_DUE = (
    _EDIT_DUE
    + "\n  IF v.body->'schedule' IS DISTINCT FROM coalesce(nullif(declaration->'schedule','null'::jsonb),prior.body->'schedule')\n"
    "  THEN RAISE EXCEPTION 'Task edit differs from its named declaration' USING ERRCODE='23514'; END IF;"
)

_CHANGES = (
    ("assert_work_task(uuid,uuid)", _CREATE, _NEW_CREATE),
    ("assert_work_task(uuid,uuid)", _REVISE, _NEW_REVISE),
    ("assert_work_revision(uuid,uuid)", _EDIT_SAME, _NEW_EDIT_SAME),
    ("assert_work_revision(uuid,uuid)", _EDIT_DUE, _NEW_EDIT_DUE),
)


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


def upgrade():
    ordinary_owner()
    for regprocedure, before, after in _CHANGES:
        _replace_fn(regprocedure, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    if op.get_bind().exec_driver_sql(
        "SELECT EXISTS(SELECT 1 FROM work_task_versions WHERE body ? 'schedule')"
    ).scalar_one():
        raise RuntimeError("Task schedules recorded after s0_0979; downgrade refused")
    for regprocedure, before, after in reversed(_CHANGES):
        _replace_fn(regprocedure, after, before)
    op.execute("SET LOCAL ROLE NONE")
