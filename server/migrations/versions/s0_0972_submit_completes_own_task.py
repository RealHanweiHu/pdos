"""P253 step 2: submitting completes a task unless someone else checks it.

A task whose recipient is its own assignee has nobody else to check the outcome, so the submit
is the completion: the version goes straight from `in_progress` to `completed`, carries the
submission and no review, and every required outcome must be reported present. A task that
names a different recipient still goes to `submitted` and waits for that person's review,
exactly as before. Which of the two applies is fixed by the task's own recipient, never by
the caller.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0972"
down_revision = "s0_0971"
branch_labels = depends_on = None

_SUBMIT = (
    "  ELSIF v.action='submit' AND prior.state='in_progress' AND v.state='submitted' AND prior.body->>'assignee_id'=v.actor_id::text THEN\n"
    "   allowed=allowed||ARRAY['submission','review'];"
)
_NEW_SUBMIT = (
    "  ELSIF v.action='submit' AND prior.state='in_progress' AND prior.body->>'assignee_id'=v.actor_id::text\n"
    "   AND ((v.state='submitted' AND prior.body->>'recipient_id'<>prior.body->>'assignee_id')\n"
    "     OR (v.state='completed' AND prior.body->>'recipient_id'=prior.body->>'assignee_id')) THEN\n"
    "   allowed=allowed||ARRAY['submission','review'];\n"
    "   IF v.state='completed' THEN\n"
    "    IF coalesce(v.body->'review','null'::jsonb)<>'null'::jsonb THEN\n"
    "     RAISE EXCEPTION 'An own task completes without a review' USING ERRCODE='23514'; END IF;\n"
    "    FOR required_key IN SELECT value->>'key' FROM jsonb_array_elements(v.body->'outcomes') WHERE value->'required'='true'::jsonb LOOP\n"
    "     IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.body->'submission'->'results') x WHERE x->>'key'=required_key AND x->>'status'='present') THEN\n"
    "      RAISE EXCEPTION 'Required task outcome not present' USING ERRCODE='23514'; END IF;\n"
    "    END LOOP;\n"
    "   END IF;"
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
    _replace_fn("assert_work_task(uuid,uuid)", _SUBMIT, _NEW_SUBMIT)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    _replace_fn("assert_work_task(uuid,uuid)", _NEW_SUBMIT, _SUBMIT)
    op.execute("SET LOCAL ROLE NONE")
