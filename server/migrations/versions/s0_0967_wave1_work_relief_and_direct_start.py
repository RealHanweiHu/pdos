"""P245: allow optional work sources and single-version assigned -> in_progress task start."""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0967"
down_revision = "s0_0966"
branch_labels = depends_on = None

_OPTIONAL_SOURCES_CHECK = (
    "jsonb_typeof(command)='object' AND jsonb_typeof(body)='object' "
    "AND jsonb_typeof(source_basis)='object' AND jsonb_typeof(sources)='array' "
    "AND jsonb_typeof(reads)='array'"
)

_STRICT_STATUS_CHECK = (
    f"{_OPTIONAL_SOURCES_CHECK} AND jsonb_array_length(sources)>0 AND jsonb_array_length(reads)>0"
)

_STRICT_COMMITMENT_CHECK = (
    f"{_OPTIONAL_SOURCES_CHECK} AND ((jsonb_array_length(sources)>0 AND jsonb_array_length(reads)>0) "
    "OR (sources='[]'::jsonb AND COALESCE(jsonb_typeof(source_basis->'npi_plan_task')='object',false)))"
)

_STRICT_TASK_CHECK = (
    f"{_OPTIONAL_SOURCES_CHECK} AND ((((jsonb_array_length(sources)>0 AND jsonb_array_length(reads)>0) "
    "OR (sources='[]'::jsonb AND reads='[]'::jsonb AND g0_open_item_id IS NOT NULL AND g0_decision_id IS NOT NULL "
    "AND COALESCE(jsonb_typeof(source_basis->'g0_open_item')='object' "
    "AND source_basis->'g0_open_item'->>'id'=g0_open_item_id::text "
    "AND source_basis->'g0_open_item'->>'decision_id'=g0_decision_id::text "
    "AND source_basis->'g0_open_item'->>'digest' ~ '^[a-f0-9]{64}$',false)))) "
    "OR (sources='[]'::jsonb AND COALESCE(jsonb_typeof(source_basis->'npi_plan_task')='object',false)))"
)

_OLD_START = "ELSIF v.action='start' AND prior.state='accepted' AND v.state='in_progress'"
_NEW_START = (
    "ELSIF v.action='start' AND prior.state IN ('assigned','accepted') AND v.state='in_progress'"
)

_OLD_G0_SOURCES = (
    "OR (NOT (v.source_basis ? 'npi_plan_task') AND "
    "(jsonb_array_length(v.sources)=0 OR jsonb_array_length(v.reads)=0))"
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


def _status_source_constraint_name() -> str | None:
    bind = op.get_bind()
    return bind.exec_driver_sql(
        """
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'project_status_updates'
          AND c.contype = 'c'
          AND strpos(pg_get_constraintdef(c.oid), 'source_basis') > 0
        LIMIT 1
        """
    ).scalar_one_or_none()


def upgrade():
    ordinary_owner()
    _replace_fn("public.assert_work_task(uuid,uuid)", _OLD_START, _NEW_START)
    _replace_fn("public.assert_work_task_g0_source(uuid,uuid)", _OLD_G0_SOURCES, "")
    for table, name in (
        ("work_task_versions", "work_task_g0_sources"),
        ("work_commitment_versions", "work_commitment_versions_check1"),
    ):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, _OPTIONAL_SOURCES_CHECK)
    status_con = _status_source_constraint_name()
    if status_con:
        op.drop_constraint(status_con, "project_status_updates", type_="check")
    op.create_check_constraint(
        "project_status_updates_sources",
        "project_status_updates",
        _OPTIONAL_SOURCES_CHECK,
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _replace_fn("public.assert_work_task(uuid,uuid)", _NEW_START, _OLD_START)
    _replace_fn(
        "public.assert_work_task_g0_source(uuid,uuid)",
        # upgrade() leaves the clause's indented line behind empty; restore it verbatim
        # so s0_0892's downgrade still recognises the body (D871).
        "OR coalesce(native,'null'::jsonb)<>'null'::jsonb\n   \n",
        f"OR coalesce(native,'null'::jsonb)<>'null'::jsonb\n   {_OLD_G0_SOURCES}\n",
    )
    for table, name, check_sql in (
        ("work_task_versions", "work_task_g0_sources", _STRICT_TASK_CHECK),
        ("work_commitment_versions", "work_commitment_versions_check1", _STRICT_COMMITMENT_CHECK),
    ):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, check_sql)
    status_con = _status_source_constraint_name()
    if status_con:
        op.drop_constraint(status_con, "project_status_updates", type_="check")
    op.create_check_constraint(
        "project_status_updates_sources",
        "project_status_updates",
        _STRICT_STATUS_CHECK,
    )
    op.execute("SET LOCAL ROLE NONE")
