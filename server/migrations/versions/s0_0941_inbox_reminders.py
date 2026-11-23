"""Personal deadline reminders projected from currently readable business records."""

from alembic import op

from migrations.schema_s0_0817 import HUMAN
from migrations.schema_s0_0818 import NEW_GUARD, NEW_STATE
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0941"
down_revision = "s0_0940"
branch_labels = None
depends_on = None

# No recipients or content are stored by the view. All underlying reads use the
# caller's ordinary row policies, including current project visibility.
REMINDERS = """
CREATE VIEW public.personal_inbox_reminders WITH (security_invoker=true) AS
WITH tasks AS NOT MATERIALIZED (
 SELECT t.*
 FROM public.work_task_currents c JOIN public.work_task_versions t
 ON t.tenant_id=c.tenant_id AND t.id=c.version_id
 WHERE c.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
), sources AS (
 SELECT v.series_id AS id, v.tenant_id, v.project_id, t.task_id,
        'commitment'::text AS kind, t.body->>'title' AS title,
        v.promised_at AS due_at, NULL::date AS due_date, v.original_timezone AS zone,
        r.name AS recipient_name
 FROM public.work_commitment_currents c JOIN public.work_commitment_versions v
 ON v.tenant_id=c.tenant_id AND v.id=c.version_id
 JOIN tasks t ON t.tenant_id=v.tenant_id AND t.project_id=v.project_id AND t.task_id=v.task_id
 LEFT JOIN public.principals r ON r.tenant_id=v.tenant_id AND r.id=v.recipient_id
 WHERE v.promisor_id=public.scope_requester() AND t.body->>'assignee_id'=v.promisor_id::text
   AND t.state IN ('accepted','in_progress') AND v.promised_at IS NOT NULL
   AND v.promised_at<=public.work_weekday_add(now(),1,v.original_timezone)
   AND NOT EXISTS (SELECT FROM public.work_task_versions changed WHERE changed.tenant_id=v.tenant_id
     AND changed.task_id=v.task_id AND changed.project_id=v.project_id
     AND changed.action='assign' AND changed.revision>v.task_revision)
   AND NOT EXISTS (SELECT FROM public.work_commitment_review_currents review
     WHERE review.tenant_id=v.tenant_id AND review.commitment_id=v.id AND review.state='fulfilled')
 UNION ALL
 SELECT i.id, i.tenant_id, i.project_id, t.task_id, 'task_date', coalesce(t.body->>'title',i.title),
        (i.due_date+1)::timestamp AT TIME ZONE 'Asia/Shanghai', i.due_date, 'Asia/Shanghai', NULL
 FROM public.project_open_items i LEFT JOIN tasks t ON t.tenant_id=i.tenant_id
   AND t.project_id=i.project_id AND t.g0_open_item_id=i.id AND t.g0_decision_id=i.g0_decision_id
 WHERE i.kind='task' AND (t.state IN ('proposed','assigned','accepted','in_progress')
   OR (t.id IS NULL AND i.status NOT IN ('done','closed','cancelled','completed')))
   AND coalesce(t.body->>'assignee_id',i.owner_id::text)=public.scope_requester()::text
   AND i.due_date<=
       (public.work_weekday_add(now(),1,'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai')::date
 UNION ALL
 SELECT v.wait_id, v.tenant_id, v.project_id, NULL::uuid, 'external_check', v.body->>'title',
        (v.body->>'next_check_at')::timestamptz, NULL::date, v.body->>'original_timezone', NULL
 FROM public.external_wait_currents c JOIN public.external_wait_versions v
 ON v.tenant_id=c.tenant_id AND v.id=c.version_id
 WHERE v.state='open' AND v.body->>'responsible_id'=public.scope_requester()::text
   AND (v.body->>'next_check_at')::timestamptz<=now()
   AND coalesce((v.body#>>'{reply,recorded_at}')::timestamptz,'-infinity')
       <(v.body->>'next_check_at')::timestamptz
), reminders AS (
 SELECT s.*, p.category_id, p.product_id, p.name AS project_name,
        CASE WHEN s.kind='external_check' THEN 'check'
             WHEN s.due_at<=now() THEN 'overdue' ELSE 'due_soon' END AS phase
 FROM sources s JOIN public.projects p ON s.project_id=p.id AND s.tenant_id=p.tenant_id
 WHERE s.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
 AND public.scope_actor()=public.scope_requester()
)
SELECT reminders.*, phase||':'||extract(epoch FROM due_at)::text AS reading_token FROM reminders
"""
PREDICATE = f"""({NEW_STATE}) OR ({HUMAN} AND owner_id=public.scope_requester()
 AND kind='reminder' AND EXISTS(SELECT FROM public.personal_inbox_reminders r
 WHERE r.tenant_id=inbox_states.tenant_id AND r.id=inbox_states.target_id))"""
GUARD = NEW_GUARD.replace(
    "   ELSIF NEW.kind='project' THEN",
    """   ELSIF NEW.kind='reminder' THEN
    SELECT reading_token INTO current_token FROM personal_inbox_reminders
      WHERE tenant_id=NEW.tenant_id AND id=NEW.target_id;
    IF NEW.read_through IS DISTINCT FROM current_token THEN
     RAISE EXCEPTION 'Reminder changed' USING ERRCODE='23514'; END IF;
   ELSIF NEW.kind='project' THEN""",
)


def configure(kinds, predicate, guard):
    op.execute("ALTER TABLE inbox_states DROP CONSTRAINT inbox_state_kind")
    op.execute(f"ALTER TABLE inbox_states ADD CONSTRAINT inbox_state_kind CHECK(kind IN ({kinds}))")
    op.execute("DROP POLICY inbox_read ON inbox_states")
    op.execute("DROP POLICY inbox_insert ON inbox_states")
    op.execute(
        f"CREATE POLICY inbox_read ON inbox_states FOR SELECT TO pdos_next_app USING({predicate})"
    )
    op.execute(
        "CREATE POLICY inbox_insert ON inbox_states FOR INSERT TO pdos_next_app "
        f"WITH CHECK({predicate})"
    )
    op.get_bind().exec_driver_sql(guard)


def upgrade():
    ordinary_owner()
    op.execute(REMINDERS)
    op.execute("GRANT SELECT ON public.personal_inbox_reminders TO pdos_next_app")
    configure("'conversation','run','project','reminder'", PREDICATE, GUARD)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    if (
        op.get_bind()
        .exec_driver_sql("SELECT EXISTS(SELECT FROM inbox_states WHERE kind='reminder')")
        .scalar()
    ):
        raise RuntimeError("Preserve personal reminder reading history before downgrade")
    configure("'conversation','run','project'", NEW_STATE, NEW_GUARD)
    op.execute("DROP VIEW public.personal_inbox_reminders")
    op.execute("SET LOCAL ROLE NONE")
