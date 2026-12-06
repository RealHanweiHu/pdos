"""P253 step 4: the project owner reassigns a started task directly.

Before, an accepted or in-progress task could only be reassigned through an approved change
request (`work_change_approved`). Now the project owner may also do it straight away, as a
person and not through 小Pai's automatic NPI path; the previous assignee is notified by the
application. Everything else about an assignment is checked exactly as before (the new
assignee and recipient match the declaration, the execution start is cleared).
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0976"
down_revision = "s0_0975"
branch_labels = depends_on = None

_ASSIGN = "ELSIF v.action='assign' AND (prior.state IN ('proposed','assigned') OR (prior.state IN ('accepted','in_progress') AND work_change_approved(t,target))) AND v.state='assigned'"
_NEW_ASSIGN = (
    "ELSIF v.action='assign' AND (prior.state IN ('proposed','assigned') OR (prior.state IN ('accepted','in_progress') AND (work_change_approved(t,target)"
    " OR (v.actor_id=v.owner_id AND v.requester_id=v.owner_id AND NOT public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation))))) AND v.state='assigned'"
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
    _replace_fn("assert_work_task(uuid,uuid)", _ASSIGN, _NEW_ASSIGN)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    _replace_fn("assert_work_task(uuid,uuid)", _NEW_ASSIGN, _ASSIGN)
    op.execute("SET LOCAL ROLE NONE")
