"""P253: a task carries its own due date (`body.due_at`).

Set when the task is created or assigned, changed by a task edit (`work.task.revise`, action
`edit`) by whoever may maintain the task at that point. Every other task action keeps it as it
was. Stored in the task version body, so its history is the task's own versions; tasks without
one keep bodies without the key. Compared as timestamptz so the JSON spelling does not matter.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0971"
down_revision = "s0_0970"
branch_labels = depends_on = None

_DUE = "(v.body->>'due_at')::timestamptz"
_PAYLOAD_DUE = "(v.command->'envelope'->'payload'->>'due_at')::timestamptz"

_CREATE = "OR v.body->'review' IS DISTINCT FROM 'null'::jsonb THEN\n   RAISE EXCEPTION 'Created task records proposed work only'"
_NEW_CREATE = (
    "OR v.body->'review' IS DISTINCT FROM 'null'::jsonb\n"
    f"   OR {_DUE} IS DISTINCT FROM {_PAYLOAD_DUE} THEN\n"
    "   RAISE EXCEPTION 'Created task records proposed work only'"
)

_ASSIGN = "allowed=allowed||ARRAY['assignee_id','recipient_id'];"
_NEW_ASSIGN = (
    "allowed=allowed||ARRAY['assignee_id','recipient_id','due_at'];\n"
    f"   IF {_DUE} IS DISTINCT FROM coalesce({_PAYLOAD_DUE},(prior.body->>'due_at')::timestamptz) THEN\n"
    "    RAISE EXCEPTION 'Task assignment due date differs from its declaration' USING ERRCODE='23514'; END IF;"
)

_REVISE = "allowed=allowed||ARRAY['title','goal','outcomes','cancellation','merged_from','merged_outcome_links'];"
_NEW_REVISE = "allowed=allowed||ARRAY['title','goal','outcomes','cancellation','merged_from','merged_outcome_links','due_at'];"

_EDIT_SAME = (
    "   OR (v.body-ARRAY['revision','title','goal','outcomes']) IS DISTINCT FROM\n"
    "      (prior.body-ARRAY['revision','title','goal','outcomes'])\n"
    "   OR (v.body->'title'=prior.body->'title' AND v.body->'goal'=prior.body->'goal'\n"
    "       AND v.body->'outcomes'=prior.body->'outcomes')"
)
_NEW_EDIT_SAME = (
    "   OR (v.body-ARRAY['revision','title','goal','outcomes','due_at']) IS DISTINCT FROM\n"
    "      (prior.body-ARRAY['revision','title','goal','outcomes','due_at'])\n"
    "   OR (v.body->'title'=prior.body->'title' AND v.body->'goal'=prior.body->'goal'\n"
    "       AND v.body->'outcomes'=prior.body->'outcomes'\n"
    f"       AND {_DUE} IS NOT DISTINCT FROM (prior.body->>'due_at')::timestamptz)"
)
_EDIT_LOOP_END = (
    "   THEN RAISE EXCEPTION 'Task edit differs from its named declaration' USING ERRCODE='23514'; END IF;\n"
    "  END LOOP;"
)
_NEW_EDIT_LOOP_END = (
    _EDIT_LOOP_END
    + f"\n  IF {_DUE} IS DISTINCT FROM coalesce((declaration->>'due_at')::timestamptz,(prior.body->>'due_at')::timestamptz)\n"
    "  THEN RAISE EXCEPTION 'Task edit differs from its named declaration' USING ERRCODE='23514'; END IF;"
)

_CHANGES = (
    ("assert_work_task(uuid,uuid)", _CREATE, _NEW_CREATE),
    ("assert_work_task(uuid,uuid)", _ASSIGN, _NEW_ASSIGN),
    ("assert_work_task(uuid,uuid)", _REVISE, _NEW_REVISE),
    ("assert_work_revision(uuid,uuid)", _EDIT_SAME, _NEW_EDIT_SAME),
    ("assert_work_revision(uuid,uuid)", _EDIT_LOOP_END, _NEW_EDIT_LOOP_END),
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


def upgrade() -> None:
    ordinary_owner()
    for regprocedure, before, after in _CHANGES:
        _replace_fn(regprocedure, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    for regprocedure, before, after in reversed(_CHANGES):
        _replace_fn(regprocedure, after, before)
    op.execute("SET LOCAL ROLE NONE")
