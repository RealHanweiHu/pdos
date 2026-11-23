"""Expose execution-task time references to the same actual project audience."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0900"
down_revision = "s0_0899"
branch_labels = depends_on = None

ORIGINAL_FORECAST = """'forecast_finish',coalesce(forecast.value #> '{finish,latest}',
                                      task.forecast->'latest_finish')"""
CURRENT_FORECAST = """'forecast_finish',CASE WHEN f.id IS NULL
                THEN task.forecast->'latest_finish'
                ELSE forecast.value #> '{finish,latest}' END"""


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE FUNCTION work_execution_times(t uuid, project uuid) RETURNS jsonb
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        SELECT coalesce(jsonb_object_agg(w.task_id::text,jsonb_build_object(
            'plan_task',w.body->'plan_task',
            'planned_finish',task.forecast->'latest_finish',
            'planned_start',task.forecast->'earliest_start',
            'current_plan_id',p.current_plan_id,
            'baseline_finish',baseline.value->'latest_finish',
            'baseline_id',g.body #> '{baseline,id}',
            'forecast_finish',coalesce(forecast.value #> '{finish,latest}',
                                      task.forecast->'latest_finish'),
            'forecast_id',f.id,'forecast_at',f.as_of,
            'calendar',coalesce(f.result->'calendar',
                               d.input_snapshot->'calendar_basis')
        )),'{}'::jsonb)
        FROM projects p
        JOIN work_task_currents c ON c.tenant_id=p.tenant_id AND c.project_id=p.id
        JOIN work_task_versions w ON w.tenant_id=c.tenant_id AND w.id=c.version_id
        JOIN project_tasks original ON original.tenant_id=w.tenant_id
            AND original.project_id=w.project_id AND original.id::text=w.body #>> '{plan_task,id}'
        LEFT JOIN project_tasks task ON task.tenant_id=p.tenant_id
            AND task.project_id=p.id AND task.plan_id=p.current_plan_id AND task.key=original.key
        LEFT JOIN plan_revisions plan ON plan.tenant_id=p.tenant_id AND plan.id=p.current_plan_id
        LEFT JOIN plan_proposals d ON d.tenant_id=plan.tenant_id AND d.id=plan.proposal_id
        LEFT JOIN work_forecast_currents fc ON fc.tenant_id=p.tenant_id AND fc.project_id=p.id
        LEFT JOIN work_forecast_refreshes f ON f.tenant_id=fc.tenant_id AND f.id=fc.version_id
            AND f.plan_id=p.current_plan_id
        LEFT JOIN LATERAL jsonb_array_elements(f.result->'tasks') forecast
            ON forecast.value->>'key'=original.key
        LEFT JOIN LATERAL (
            SELECT body FROM project_governance_events e
            WHERE e.tenant_id=p.tenant_id AND e.project_id=p.id
            ORDER BY revision DESC LIMIT 1
        ) g ON true
        LEFT JOIN LATERAL jsonb_array_elements(g.body #> '{baseline,forecast,tasks}') baseline
            ON baseline.value->>'key'=original.key
        WHERE p.tenant_id=t AND p.id=project
            AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
            AND scope_actor()=scope_requester()
            AND category_access(p.tenant_id,p.category_id)
            AND upstream_row_visible(p.tenant_id,p.category_id,p.product_id,'projects',p.id)
        $$;
        REVOKE ALL ON FUNCTION work_execution_times(uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION work_execution_times(uuid,uuid) TO pdos_next_app;
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP FUNCTION work_execution_times(uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
