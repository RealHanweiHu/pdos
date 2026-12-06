"""P250 / D816: the assignee may take back their own latest accept or start (revise step_back).

`work.task.revise` with action `step_back` restores the task exactly to the version before the
actor's own newest `work.task.accept` / `work.task.start`: same state and actual start, nothing
else changed. It is the one-step reverse that lets those two operations be done on a person's
own instruction (P250 item 1). A task cannot step back to before its acceptance while a personal
commitment on it still stands.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0970"
down_revision = "s0_0969"
branch_labels = depends_on = None

_DECLARE = " declaration jsonb; field text; item jsonb;"
_NEW_DECLARE = " declaration jsonb; field text; item jsonb; earlier public.work_task_versions;"

_MERGE = " ELSIF declaration->>'action'='merge' THEN"
_STEP_BACK = (
    " ELSIF declaration->>'action'='step_back' THEN\n"
    "  SELECT * INTO STRICT earlier FROM work_task_versions WHERE tenant_id=t AND id=prior.previous_id;\n"
    "  IF prior.operation NOT IN ('work.task.accept','work.task.start') OR prior.actor_id<>v.actor_id\n"
    "   OR prior.body->>'assignee_id'<>v.actor_id::text OR v.actor_id<>v.requester_id OR v.confirmation_id IS NULL\n"
    "   OR v.state<>earlier.state OR v.body->'actual_start' IS DISTINCT FROM earlier.body->'actual_start'\n"
    "   OR (v.body-ARRAY['revision','state','actual_start']) IS DISTINCT FROM (prior.body-ARRAY['revision','state','actual_start'])\n"
    "   OR coalesce(declaration->'title','null')<>'null'::jsonb OR coalesce(declaration->'goal','null')<>'null'::jsonb\n"
    "   OR coalesce(declaration->'outcomes','null')<>'null'::jsonb\n"
    "  THEN RAISE EXCEPTION 'Step back restores the actor''s own previous task step' USING ERRCODE='23514'; END IF;\n"
    "  IF v.state NOT IN ('accepted','in_progress') AND EXISTS(SELECT 1 FROM work_commitment_currents c\n"
    "      WHERE c.tenant_id=t AND c.task_id=v.task_id)\n"
    "  THEN RAISE EXCEPTION 'Step back cannot leave a commitment without its acceptance' USING ERRCODE='23514'; END IF;\n"
    + _MERGE
)

_REVISE_ALLOWED = (
    "allowed=allowed||ARRAY['title','goal','outcomes','cancellation','merged_from','merged_outcome_links'];"
)
_NEW_REVISE_ALLOWED = (
    _REVISE_ALLOWED
    + "\n   IF v.command #>> '{envelope,payload,action}'='step_back' THEN allowed=allowed||ARRAY['actual_start']; END IF;"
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
    _replace_fn("assert_work_revision(uuid,uuid)", _DECLARE, _NEW_DECLARE)
    _replace_fn("assert_work_revision(uuid,uuid)", _MERGE, _STEP_BACK)
    _replace_fn("assert_work_task(uuid,uuid)", _REVISE_ALLOWED, _NEW_REVISE_ALLOWED)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    _replace_fn("assert_work_task(uuid,uuid)", _NEW_REVISE_ALLOWED, _REVISE_ALLOWED)
    _replace_fn("assert_work_revision(uuid,uuid)", _STEP_BACK, _MERGE)
    _replace_fn("assert_work_revision(uuid,uuid)", _NEW_DECLARE, _DECLARE)
    op.execute("SET LOCAL ROLE NONE")
