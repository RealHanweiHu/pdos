"""D853: drop the internal commitment tables, their guards and every read of them.

The commands, reads and pages went in 68c98db0; the four `work_commitment_*` tables stayed
read-only until now. This removes them for good:

- the shared work guards, handover, receipt-visibility and lifecycle functions lose their
  commitment branches (each live definition must equal its pinned s0_0977 text; exact edits in
  `schema_s0_0978.EDITS`);
- the personal inbox reminders view loses its promise branch and gains the ordinary task's own
  due date (P253), so a task due within one working day or past due reaches its assignee's
  inbox, as a promise did; tasks born from a G0 to-do keep their to-do's date branch;
- a service rule still bound to a commitment source is suppressed and stops (SCOPE_INVALID);
- the commitment-only trigger functions, their triggers on shared tables and the four tables
  (with their rows: synthetic only, approved for deletion by the user) are dropped.

Receipts, audit entries and outbox events of old commitment commands stay as written.
Downgrade restores every object exactly as captured at s0_0977, with empty tables.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations import schema_s0_0978 as pinned
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0978"
down_revision = "s0_0977"
branch_labels = depends_on = None

VIEW = "public.personal_inbox_reminders"

_PROMISE_BRANCH_START = """ SELECT v.series_id AS id,
            v.tenant_id,
            v.project_id,
            t.task_id,
            'commitment'::text AS kind,"""
_PROMISE_BRANCH_END = """        UNION ALL
         SELECT i.id,"""
_TASK_DUE_BRANCH = """ SELECT t.task_id AS id,
            t.tenant_id,
            t.project_id,
            t.task_id,
            'task_date'::text AS kind,
            t.body ->> 'title'::text AS title,
            (t.body ->> 'due_at'::text)::timestamp with time zone AS due_at,
            NULL::date AS due_date,
            'Asia/Shanghai'::text AS zone,
            NULL::character varying AS recipient_name
           FROM tasks t
          WHERE t.g0_open_item_id IS NULL AND (t.state::text = ANY (ARRAY['assigned'::text, 'accepted'::text, 'in_progress'::text])) AND (t.body ->> 'assignee_id'::text) = scope_requester()::text AND (t.body ->> 'due_at'::text) IS NOT NULL AND ((t.body ->> 'due_at'::text)::timestamp with time zone) <= work_weekday_add(now(), 1, 'Asia/Shanghai'::text)
"""


def _new_view() -> str:
    old = pinned.VIEW_OLD
    start = old.index(_PROMISE_BRANCH_START)
    end = old.index(_PROMISE_BRANCH_END)
    if old.count(_PROMISE_BRANCH_START) != 1 or old.count(_PROMISE_BRANCH_END) != 1 or end < start:
        raise RuntimeError("Unexpected pinned inbox reminders view")
    return old[:start] + _TASK_DUE_BRANCH + old[end:]


def _view(body: str) -> None:
    op.get_bind().exec_driver_sql(
        f"CREATE OR REPLACE VIEW {VIEW} WITH (security_invoker=true) AS {body}",
        execution_options={"no_parameters": True},
    )


def _require_view(*, promise: bool) -> None:
    # A view's stored text is re-deparsed on dump and restore, so it is not compared verbatim
    # (function bodies are). Check the one branch this migration swaps; the rest is pinned.
    live = op.get_bind().exec_driver_sql(f"SELECT pg_get_viewdef('{VIEW}'::regclass)").scalar_one()
    has_promise = "'commitment'::text AS kind" in live and "work_commitment_currents" in live
    has_task_due = "'task_date'::text AS kind" in live and "work_commitment" not in live
    if (has_promise, has_task_due) != (promise, not promise):
        raise RuntimeError("Unexpected inbox reminders view; inspect before migrating")


def _definition(regprocedure: str) -> str:
    return op.get_bind().exec_driver_sql(
        f"SELECT pg_get_functiondef('public.{regprocedure}'::regprocedure)"
    ).scalar_one()


def _edited() -> dict[str, str]:
    """Each changed function's s0_0978 text: its pinned s0_0977 text with its exact edits."""
    bodies = dict(pinned.EDITED_OLD)
    for regprocedure, before, after, count in pinned.EDITS:
        if bodies[regprocedure].count(before) != count:
            raise RuntimeError(f"Unexpected pinned {regprocedure} definition")
        bodies[regprocedure] = bodies[regprocedure].replace(before, after)
    return bodies


def _replace_whole(regprocedure: str, before: str, after: str) -> None:
    if _definition(regprocedure) != before:
        raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
    op.get_bind().exec_driver_sql(after, execution_options={"no_parameters": True})


def upgrade() -> None:
    ordinary_owner()
    _require_view(promise=True)
    _view(_new_view())
    for regprocedure, body in _edited().items():
        _replace_whole(regprocedure, pinned.EDITED_OLD[regprocedure], body)
    _replace_whole(
        "automation_commitment_source_state(uuid)", pinned.SOURCE_STATE_OLD, pinned.SOURCE_STATE_NEW
    )
    for table, name, _ in pinned.SHARED_TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    for table in reversed(pinned.TABLES):
        op.execute(f"DROP TABLE public.{table}")
    for regprocedure in pinned.DROPPED_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{regprocedure}")
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    # The guards declare the tables' row types, which do not exist yet; as pg_dump does,
    # create the functions first without body checks, then the tables and their triggers.
    op.execute("SET LOCAL check_function_bodies = off")
    for regprocedure, body in pinned.DROPPED_FUNCTIONS.items():
        op.get_bind().exec_driver_sql(body, execution_options={"no_parameters": True})
        op.execute(f"REVOKE ALL ON FUNCTION public.{regprocedure} FROM PUBLIC")
    for statement in pinned.TABLES_SQL:
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})
    for _, _, definition in pinned.SHARED_TRIGGERS:
        op.get_bind().exec_driver_sql(definition, execution_options={"no_parameters": True})
    _replace_whole(
        "automation_commitment_source_state(uuid)", pinned.SOURCE_STATE_NEW, pinned.SOURCE_STATE_OLD
    )
    for regprocedure, body in _edited().items():
        _replace_whole(regprocedure, body, pinned.EDITED_OLD[regprocedure])
    _require_view(promise=False)
    _view(pinned.VIEW_OLD)
    op.execute("SET LOCAL ROLE NONE")
