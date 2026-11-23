"""Named task edits and cancellation retain immutable facts and finite transitions."""

# ruff: noqa: E501 -- SQL guards retain complete PostgreSQL predicates.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0906"
down_revision = "s0_0905"
branch_labels = depends_on = None

STATE = "'proposed','assigned','accepted','in_progress','submitted','completed'"
ACTION = "'assign','accept','start','submit','review'"
BRANCH = """  IF v.action='assign' AND prior.state IN ('proposed','assigned')"""
EXTENSION = """  IF v.action='revise' THEN
   PERFORM public.assert_work_revision(t,target);
   allowed=allowed||ARRAY['title','goal','outcomes','cancellation'];
  ELSIF v.action='assign' AND prior.state IN ('proposed','assigned')"""
TIME = "(v.body #- '{recorded_at}'"
NEW_TIME = "(v.body #- '{cancellation,recorded_at}' #- '{recorded_at}'"
EVENT = "WHEN 'work.task.review' THEN 'task.reviewed'"
NEW_EVENT = EVENT + " WHEN 'work.task.revise' THEN 'task.revised'"


def _function(signature, before, after, count=1):
    conn = op.get_bind()
    value = conn.exec_driver_sql(
        "SELECT pg_get_functiondef(%s::regprocedure)", (signature,)
    ).scalar_one()
    if value.count(before) != count:
        raise RuntimeError(f"Unexpected installed task guard {signature}")
    conn.exec_driver_sql(value.replace(before, after), execution_options={"no_parameters": True})


def _constraints(adding):
    conn = op.get_bind()
    for table, needle, expression in (
        (
            "work_task_versions",
            "operation",
            "(action='create' AND operation='work.task.create' AND confirmation_id IS NULL) OR (action IN ("
            + ACTION
            + ") AND operation='work.task.'||action AND confirmation_id IS NOT NULL AND actor_id=requester_id)",
        ),
        ("work_task_versions", "state", "state IN (" + STATE + ")"),
        ("work_task_currents", "state", "revision>0 AND state IN (" + STATE + ")"),
    ):
        rows = conn.exec_driver_sql(
            "SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid=%s::regclass AND contype='c'",
            (table,),
        ).all()
        matches = [
            name
            for name, sql in rows
            if (needle == "operation" and "work.task." in sql and "assign" in sql)
            or (needle == "state" and "proposed" in sql and "assigned" in sql)
        ]
        if len(matches) != 1:
            raise RuntimeError(f"Unexpected task {needle} constraint {table}")
        name = matches[0]
        op.drop_constraint(name, table, type_="check")
        if adding:
            expression = expression.replace(ACTION, ACTION + ",'revise'").replace(
                STATE, STATE + ",'cancelled'"
            )
        op.create_check_constraint(name, table, expression)


GUARD = r"""
CREATE FUNCTION public.assert_work_revision(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v public.work_task_versions; prior public.work_task_versions; p public.projects;
 declaration jsonb; field text; item jsonb;
BEGIN
 SELECT * INTO STRICT v FROM work_task_versions WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=t AND id=v.previous_id;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=v.project_id;
 declaration=v.command #> '{envelope,payload}';
 IF v.operation<>'work.task.revise' OR v.confirmation_id IS NULL
  OR v.actor_id<>v.requester_id OR prior.state NOT IN ('proposed','assigned','accepted','in_progress')
  OR (prior.state IN ('proposed','assigned') AND v.actor_id<>p.owner_id)
  OR (prior.state IN ('accepted','in_progress') AND prior.body->>'assignee_id'<>v.actor_id::text)
 THEN RAISE EXCEPTION 'Task revision needs its named responsible actor' USING ERRCODE='23514'; END IF;
 IF declaration->>'action'='cancel' THEN
  IF v.state<>'cancelled' OR v.body->'cancellation' IS DISTINCT FROM jsonb_build_object(
      'actor_id',v.actor_id,'reason',declaration->>'reason',
      'recorded_at',v.body #> '{cancellation,recorded_at}')
   OR (v.body #>> '{cancellation,recorded_at}')::timestamptz IS NULL
   OR (v.body #>> '{cancellation,recorded_at}')::timestamptz>v.created_at
   OR (v.body-ARRAY['revision','state','cancellation']) IS DISTINCT FROM
      (prior.body-ARRAY['revision','state','cancellation'])
   OR coalesce(declaration->'title','null')<>'null'::jsonb
   OR coalesce(declaration->'goal','null')<>'null'::jsonb
   OR coalesce(declaration->'outcomes','null')<>'null'::jsonb
  THEN RAISE EXCEPTION 'Cancellation preserves scope and records reason actor time' USING ERRCODE='23514'; END IF;
 ELSIF declaration->>'action'='edit' THEN
  IF v.state<>prior.state OR coalesce(v.body->'cancellation','null')<>'null'::jsonb
   OR (v.body-ARRAY['revision','title','goal','outcomes']) IS DISTINCT FROM
      (prior.body-ARRAY['revision','title','goal','outcomes'])
   OR (v.body->'title'=prior.body->'title' AND v.body->'goal'=prior.body->'goal'
       AND v.body->'outcomes'=prior.body->'outcomes')
  THEN RAISE EXCEPTION 'Task edit must preserve all other facts' USING ERRCODE='23514'; END IF;
  FOREACH field IN ARRAY ARRAY['title','goal','outcomes'] LOOP
   IF v.body->field IS DISTINCT FROM coalesce(nullif(declaration->field,'null'::jsonb),prior.body->field)
   THEN RAISE EXCEPTION 'Task edit differs from its named declaration' USING ERRCODE='23514'; END IF;
  END LOOP;
  IF EXISTS(SELECT 1 FROM work_commitment_currents c JOIN work_commitment_versions w
      ON w.tenant_id=c.tenant_id AND w.id=c.version_id,
      jsonb_array_elements_text(w.outcome_keys) promised
      WHERE w.tenant_id=t AND w.project_id=p.id AND w.task_id=v.task_id
      AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.body->'outcomes') x
          WHERE x->>'key'=promised.value))
  THEN RAISE EXCEPTION 'Task edit cannot discard committed outcomes' USING ERRCODE='23514'; END IF;
 ELSE RAISE EXCEPTION 'Unknown task maintenance action' USING ERRCODE='23514'; END IF;
 IF p.framework_id IS NOT NULL AND EXISTS(
  SELECT 1 FROM project_tasks required,
      jsonb_array_elements_text(required.forecast->'outcome_keys') outcome
  WHERE required.tenant_id=t AND required.project_id=p.id AND required.plan_id=p.current_plan_id
    AND NOT EXISTS(SELECT 1 FROM project_tasks pending
       WHERE pending.tenant_id=t AND pending.project_id=p.id AND pending.plan_id=p.current_plan_id
       AND pending.forecast->'outcome_keys' ? outcome.value
       AND NOT EXISTS(SELECT 1 FROM work_task_currents c JOIN work_task_versions w
          ON w.tenant_id=c.tenant_id AND w.id=c.version_id
          WHERE w.tenant_id=t AND w.project_id=p.id
            AND w.source_basis #>> '{npi_plan_task,key}'=pending.key))
    AND NOT EXISTS(SELECT 1 FROM work_task_currents c JOIN work_task_versions w
        ON w.tenant_id=c.tenant_id AND w.id=c.version_id
        JOIN project_tasks mapped ON mapped.tenant_id=w.tenant_id AND mapped.project_id=p.id
          AND mapped.plan_id=p.current_plan_id AND mapped.key=w.source_basis #>> '{npi_plan_task,key}'
        WHERE w.tenant_id=t AND w.project_id=p.id AND w.state<>'cancelled'
          AND mapped.forecast->'outcome_keys' ? outcome.value
          AND EXISTS(SELECT 1 FROM jsonb_array_elements(w.body->'outcomes') x
             WHERE x->>'key'=outcome.value AND x->'required'='true'::jsonb))
 ) THEN RAISE EXCEPTION 'Task revision would uncover an active plan outcome' USING ERRCODE='23514'; END IF;
END $$;
REVOKE ALL ON FUNCTION public.assert_work_revision(uuid,uuid) FROM PUBLIC;
"""


def upgrade():
    ordinary_owner()
    _constraints(True)
    op.execute(GUARD)
    _function("assert_work_task(uuid,uuid)", BRANCH, EXTENSION)
    _function("assert_work_management_write(uuid,uuid,text)", TIME, NEW_TIME)
    _function("assert_work_management_members(uuid,uuid,text)", EVENT, NEW_EVENT)
    _function(
        "require_work_confirmation()",
        "'work.task.review','work.status_update.create'",
        "'work.task.review','work.task.revise','work.status_update.create'",
    )
    _function(
        "protect_work_confirmation()",
        "'work.task.review','work.status_update.create'",
        "'work.task.review','work.task.revise','work.status_update.create'",
        count=2,
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM work_task_versions WHERE operation='work.task.revise') "
            "OR EXISTS(SELECT 1 FROM confirmations WHERE operation='work.task.revise')"
        )
        .scalar()
    ):
        raise RuntimeError("Restore a pre-maintenance backup before removing task history support")
    ordinary_owner()
    _function(
        "protect_work_confirmation()",
        "'work.task.review','work.task.revise','work.status_update.create'",
        "'work.task.review','work.status_update.create'",
        count=2,
    )
    _function(
        "require_work_confirmation()",
        "'work.task.review','work.task.revise','work.status_update.create'",
        "'work.task.review','work.status_update.create'",
    )
    _function("assert_work_management_members(uuid,uuid,text)", NEW_EVENT, EVENT)
    _function("assert_work_management_write(uuid,uuid,text)", NEW_TIME, TIME)
    _function("assert_work_task(uuid,uuid)", EXTENSION, BRANCH)
    op.execute("DROP FUNCTION public.assert_work_revision(uuid,uuid)")
    _constraints(False)
    op.execute("SET LOCAL ROLE NONE")
