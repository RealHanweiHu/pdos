"""P290 / D1010: weekly reports publish on schedule and can be withdrawn; event rules bind a project.

- ``project_status_updates.withdrawn_at``: the withdrawn mark lives on the report itself, so
  every reader filters one column. The app cannot set it: only the owner-privileged trigger on
  ``project_status_withdrawals`` does, once, changing nothing else.
- ``project_status_withdrawals``: the named, receipted withdrawal (who, when, why). Only the
  person who published the report or the project's current owner, in person.
- ``project_status_publications``: one row per rule and slot of the zero-model
  ``status_update_publish`` cadence: published (with the report it made), skipped or blocked
  (with the reason). Unique per rule and slot, so a repeated wake never publishes twice.
- ``project_status_cadence()`` also recognises that template and returns which one it is.
- An event rule may bind a project like a schedule does (``automation_service_start`` and
  ``assert_automation_service_run``).
- Retained answers no longer treat a withdrawn report as a visible source.
"""

# ruff: noqa: E501
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1031"
down_revision = "s0_1030"
branch_labels = depends_on = None

REPORTS = """
CREATE FUNCTION protect_project_status_update() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.withdrawn_at IS NOT NULL THEN
   RAISE EXCEPTION 'A new status update is never withdrawn' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF TG_OP='UPDATE' AND OLD.withdrawn_at IS NULL AND NEW.withdrawn_at IS NOT NULL
  AND (to_jsonb(NEW)-'withdrawn_at') IS NOT DISTINCT FROM (to_jsonb(OLD)-'withdrawn_at')
  AND EXISTS(SELECT 1 FROM public.project_status_withdrawals w WHERE w.tenant_id=NEW.tenant_id
   AND w.status_update_id=NEW.id AND w.created_at=NEW.withdrawn_at
   AND w.xmin=pg_current_xact_id()::text::xid) THEN
  RETURN NEW; END IF;
 RAISE EXCEPTION 'Work facts are immutable' USING ERRCODE='23514';
END $$;
REVOKE ALL ON FUNCTION protect_project_status_update() FROM PUBLIC,pdos_agent;
DROP TRIGGER work_immutable ON project_status_updates;
CREATE TRIGGER work_immutable BEFORE INSERT OR UPDATE OR DELETE ON project_status_updates
 FOR EACH ROW EXECUTE FUNCTION protect_project_status_update();
"""

WITHDRAWALS = """
CREATE TABLE project_status_withdrawals (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, status_update_id uuid NOT NULL, actor_id uuid NOT NULL,
 visibility varchar(16) NOT NULL, reason text NOT NULL, created_at timestamptz NOT NULL,
 CONSTRAINT fk_project_status_withdrawals_category
   FOREIGN KEY(tenant_id,category_id) REFERENCES categories(tenant_id,id),
 CONSTRAINT fk_project_status_withdrawals_category_product
   FOREIGN KEY(tenant_id,category_id,product_id) REFERENCES products(tenant_id,category_id,id),
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,status_update_id) REFERENCES project_status_updates(tenant_id,id),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id),
 UNIQUE(tenant_id,status_update_id),
 CHECK(length(reason)>0 AND length(reason)<=1000)
);
CREATE INDEX ix_project_status_withdrawals_tenant_id ON project_status_withdrawals(tenant_id);
CREATE INDEX ix_project_status_withdrawals_category_id ON project_status_withdrawals(category_id);
ALTER TABLE project_status_withdrawals ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_status_withdrawals FORCE ROW LEVEL SECURITY;
REVOKE ALL ON project_status_withdrawals FROM PUBLIC,pdos_agent,pdos_next_auth,pdos_next_dispatch;
GRANT SELECT,INSERT ON project_status_withdrawals TO pdos_next_app;
CREATE POLICY aggregate_owner ON project_status_withdrawals FOR SELECT TO pdos_next_owner USING (true);
CREATE POLICY readable ON project_status_withdrawals FOR SELECT TO pdos_next_app USING (
 category_access(tenant_id,category_id,false)
 AND EXISTS(SELECT FROM project_status_updates u WHERE u.id=status_update_id
  AND u.category_id=project_status_withdrawals.category_id));
CREATE POLICY named_withdrawal ON project_status_withdrawals FOR INSERT TO pdos_next_app WITH CHECK (
 category_access(tenant_id,category_id,true) AND actor_id=scope_actor() AND actor_id=scope_requester()
 AND EXISTS(SELECT FROM principals h WHERE h.id=actor_id AND h.active AND h.kind='human')
 AND EXISTS(SELECT FROM project_status_updates u JOIN projects p ON p.tenant_id=u.tenant_id AND p.id=u.project_id
  WHERE u.id=status_update_id AND u.category_id=project_status_withdrawals.category_id
   AND u.product_id=project_status_withdrawals.product_id AND u.project_id=project_status_withdrawals.project_id
   AND u.visibility=project_status_withdrawals.visibility AND u.withdrawn_at IS NULL
   AND p.status<>'closed'
   AND (u.actor_id=project_status_withdrawals.actor_id OR p.owner_id=project_status_withdrawals.actor_id)));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON project_status_withdrawals FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();
CREATE FUNCTION mark_status_update_withdrawn() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 UPDATE public.project_status_updates SET withdrawn_at=NEW.created_at
  WHERE tenant_id=NEW.tenant_id AND id=NEW.status_update_id AND withdrawn_at IS NULL;
 IF NOT FOUND THEN
  RAISE EXCEPTION 'Status update is already withdrawn' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION mark_status_update_withdrawn() FROM PUBLIC,pdos_agent;
CREATE TRIGGER mark_withdrawn AFTER INSERT ON project_status_withdrawals
 FOR EACH ROW EXECUTE FUNCTION mark_status_update_withdrawn();
CREATE FUNCTION require_status_withdrawal() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM public.action_receipts r JOIN public.confirmations c
   ON c.tenant_id=r.tenant_id AND c.id=r.confirmation_id
  WHERE r.tenant_id=NEW.tenant_id AND r.category_id=NEW.category_id AND r.product_id=NEW.product_id
   AND r.subject_id=NEW.id AND r.subject_type='project_status_withdrawal' AND r.subject_revision=1
   AND r.operation='work.status_update.withdraw' AND r.actor_id=NEW.actor_id AND r.requester_id=NEW.actor_id
   AND r.run_id IS NULL AND r.agent_run_id IS NULL AND r.xmin=pg_current_xact_id()::text::xid
   AND c.operation=r.operation AND c.actor_id=r.actor_id AND c.product_id=r.product_id
   AND c.subject_type='product' AND c.subject_id=r.product_id
   AND c.expires_at>NEW.created_at AND c.expires_at>statement_timestamp()
   AND c.category_id=r.category_id AND c.consumed AND c.xmin=pg_current_xact_id()::text::xid) THEN
  RAISE EXCEPTION 'Status withdrawal requires its named receipt' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION require_status_withdrawal() FROM PUBLIC,pdos_agent;
CREATE CONSTRAINT TRIGGER named_receipt AFTER INSERT ON project_status_withdrawals
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_status_withdrawal();
"""

PUBLICATIONS = """
CREATE TABLE project_status_publications (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, owner_id uuid NOT NULL, visibility varchar(16) NOT NULL,
 rule_id uuid NOT NULL, published_version_id uuid NOT NULL, service_grant_id uuid NOT NULL,
 slot_at timestamptz NOT NULL, state varchar(16) NOT NULL, reason varchar(40),
 status_update_id uuid, created_at timestamptz NOT NULL,
 CONSTRAINT fk_project_status_publications_category
   FOREIGN KEY(tenant_id,category_id) REFERENCES categories(tenant_id,id),
 CONSTRAINT fk_project_status_publications_category_product
   FOREIGN KEY(tenant_id,category_id,product_id) REFERENCES products(tenant_id,category_id,id),
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,category_id,owner_id,service_grant_id) REFERENCES automation_service_grants(tenant_id,category_id,owner_id,id),
 FOREIGN KEY(tenant_id,status_update_id) REFERENCES project_status_updates(tenant_id,id),
 UNIQUE(tenant_id,rule_id,slot_at), UNIQUE(tenant_id,status_update_id),
 CHECK((state='published' AND status_update_id IS NOT NULL AND (reason IS NULL OR reason='RESPONSE_MISSING'))
  OR (state IN ('skipped','blocked') AND status_update_id IS NULL AND reason ~ '^[A-Z][A-Z_]+$'))
);
CREATE INDEX ix_project_status_publications_tenant_id ON project_status_publications(tenant_id);
CREATE INDEX ix_project_status_publications_category_id ON project_status_publications(category_id);
CREATE INDEX ix_project_status_publications_project ON project_status_publications(tenant_id,project_id,slot_at);
ALTER TABLE project_status_publications ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_status_publications FORCE ROW LEVEL SECURITY;
REVOKE ALL ON project_status_publications FROM PUBLIC,pdos_agent,pdos_next_auth,pdos_next_dispatch;
GRANT SELECT,INSERT ON project_status_publications TO pdos_next_app;
CREATE POLICY aggregate_owner ON project_status_publications FOR SELECT TO pdos_next_owner USING (true);
CREATE POLICY readable ON project_status_publications FOR SELECT TO pdos_next_app USING (
 category_access(tenant_id,category_id,false)
 AND EXISTS(SELECT FROM projects p WHERE p.id=project_id AND p.category_id=project_status_publications.category_id));
CREATE POLICY rule_owner ON project_status_publications FOR INSERT TO pdos_next_app WITH CHECK (
 category_access(tenant_id,category_id,true) AND owner_id=scope_actor() AND owner_id=scope_requester()
 AND EXISTS(SELECT FROM projects p WHERE p.id=project_id AND p.category_id=project_status_publications.category_id
  AND p.product_id=project_status_publications.product_id AND p.owner_id=project_status_publications.owner_id
  AND p.visibility=project_status_publications.visibility AND p.status='active'));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON project_status_publications FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();
CREATE FUNCTION require_status_publication() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 -- The enabled rule version that is current now, for this very project and its current owner.
 IF NOT EXISTS(SELECT 1 FROM public.automation_service_grants g
   JOIN public.automation_rule_versions v ON v.tenant_id=g.tenant_id AND v.id=g.published_version_id
   JOIN public.automation_rule_currents cur ON cur.tenant_id=g.tenant_id AND cur.rule_id=g.rule_id
    AND cur.published_version_id=g.published_version_id AND cur.state='active'
   JOIN public.projects p ON p.tenant_id=g.tenant_id AND p.id=NEW.project_id
    AND p.owner_id=g.owner_id AND p.status='active'
  WHERE g.tenant_id=NEW.tenant_id AND g.id=NEW.service_grant_id AND g.category_id=NEW.category_id
   AND g.owner_id=NEW.owner_id AND g.rule_id=NEW.rule_id AND g.published_version_id=NEW.published_version_id
   AND (g.expires_at IS NULL OR (NEW.slot_at<g.expires_at AND NEW.created_at<g.expires_at AND statement_timestamp()<g.expires_at))
   -- The app writes created_at; a slot cannot be answered early by writing a later one.
   AND NEW.created_at BETWEEN statement_timestamp()-interval '5 minutes' AND statement_timestamp()+interval '1 minute'
   AND NEW.slot_at>=g.created_at AND NEW.slot_at<=NEW.created_at
   AND v.spec->>'template'='status_update_publish'
   AND v.spec->'trigger_config'->>'project_id'=NEW.project_id::text) THEN
  RAISE EXCEPTION 'Scheduled publication requires its current enabled rule' USING ERRCODE='23514'; END IF;
 IF NEW.state='published' AND NOT EXISTS(SELECT 1 FROM public.project_status_updates u
   JOIN public.action_receipts r ON r.tenant_id=u.tenant_id AND r.id=u.receipt_id
  WHERE u.tenant_id=NEW.tenant_id AND u.id=NEW.status_update_id AND u.project_id=NEW.project_id
   AND u.actor_id=NEW.owner_id AND u.withdrawn_at IS NULL
   AND r.xmin=pg_current_xact_id()::text::xid) THEN
  RAISE EXCEPTION 'Scheduled publication requires the report made in its own transaction' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION require_status_publication() FROM PUBLIC,pdos_agent;
CREATE CONSTRAINT TRIGGER enabled_rule AFTER INSERT ON project_status_publications
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_status_publication();
"""

# The preview item in the owner's queue needs the next slot inside SQL. Publishing itself uses
# domain/automations/trigger_time.py; tests hold the two to the same answers.
SLOTS = """
CREATE FUNCTION status_publication_slots(schedule jsonb, at_time timestamptz)
RETURNS TABLE(previous_at timestamptz, next_at timestamptz) LANGUAGE sql STABLE
SET search_path=pg_catalog,public,pg_temp AS $$
 WITH x AS (SELECT (schedule->>'first_at')::timestamptz AS first_at, schedule->>'original_timezone' AS zone,
   schedule->>'calendar' AS calendar, (schedule->>'interval_seconds')::bigint AS step,
   (schedule->>'expires_at')::timestamptz AS expires_at),
 candidates AS (
  SELECT x.first_at + make_interval(secs=>x.step*(greatest(0,floor(extract(epoch FROM at_time-x.first_at)/x.step))+d)) AS slot
   FROM x, generate_series(0,1) d WHERE x.calendar IS NULL AND x.step IS NOT NULL
  UNION ALL
  SELECT ((at_time AT TIME ZONE x.zone)::date + d + (x.first_at AT TIME ZONE x.zone)::time) AT TIME ZONE x.zone
   FROM x, generate_series(-7,7) d WHERE x.calendar IS NOT NULL
    AND extract(isodow FROM (at_time AT TIME ZONE x.zone)::date + d) <= CASE x.calendar WHEN 'weekly_monday' THEN 1 ELSE 5 END)
 SELECT max(slot) FILTER (WHERE slot<=at_time), min(slot) FILTER (WHERE slot>at_time)
  FROM candidates, x WHERE slot>=x.first_at AND (x.expires_at IS NULL OR slot<x.expires_at)
$$;
REVOKE ALL ON FUNCTION status_publication_slots(jsonb,timestamptz) FROM PUBLIC,pdos_agent;
GRANT EXECUTE ON FUNCTION status_publication_slots(jsonb,timestamptz) TO pdos_next_app;
"""

CADENCE = "public.project_status_cadence(uuid,uuid)"
CADENCE_EDITS = (
    ("activated_at timestamp with time zone)", "activated_at timestamp with time zone, template text)"),
    ("v.spec->'trigger_config', v.created_at\n", "v.spec->'trigger_config', v.created_at, v.spec->>'template'\n"),
    ("v.spec->>'template'='status_update_draft'", "v.spec->>'template' IN ('status_update_draft','status_update_publish')"),
)
START = "public.automation_service_start(uuid)"
START_EDIT = (
    "(v.spec->>'trigger_kind'='schedule' AND v.spec->'trigger_config'->>'project_id' IS NOT NULL)",
    "(v.spec->>'trigger_kind' IN ('schedule','domain_event') AND v.spec->'trigger_config'->>'project_id' IS NOT NULL)",
)
RUN = "public.assert_automation_service_run(uuid,uuid)"
RUN_EDIT = (
    "NOT IN ('relative_milestone','schedule')",
    "NOT IN ('relative_milestone','schedule','domain_event')",
)
SEEN_EDIT = (
    "FROM project_status_updates \nWHERE project_status_updates.tenant_id = ",
    "FROM project_status_updates \nWHERE project_status_updates.withdrawn_at IS NULL AND project_status_updates.tenant_id = ",
)


def _seen():
    return op.get_bind().exec_driver_sql(
        "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
        "WHERE n.nspname='public' AND p.proname='knowledge_answer_sources_visible'"
    ).scalar_one()


def _cadence(edits):
    """The returned columns change, so the function is dropped and created with its grants."""
    conn = op.get_bind()
    value = conn.exec_driver_sql(
        "SELECT pg_get_functiondef(%s::regprocedure)", (CADENCE,)
    ).scalar_one()
    for before, after in edits:
        if value.count(before) != 1:
            raise RuntimeError("Unexpected installed status cadence function")
        value = value.replace(before, after)
    conn.exec_driver_sql(f"DROP FUNCTION {CADENCE}")
    conn.exec_driver_sql(value, execution_options={"no_parameters": True})
    conn.exec_driver_sql(f"REVOKE ALL ON FUNCTION {CADENCE} FROM PUBLIC,pdos_agent")
    conn.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {CADENCE} TO pdos_next_app")


def upgrade():
    ordinary_owner()
    op.execute("ALTER TABLE project_status_updates ADD COLUMN withdrawn_at timestamptz")
    op.execute(WITHDRAWALS)
    op.execute(REPORTS)
    op.execute(PUBLICATIONS)
    op.execute(SLOTS)
    _cadence(CADENCE_EDITS)
    _function(START, *START_EDIT)
    _function(RUN, *RUN_EDIT)
    _function(_seen(), *SEEN_EDIT)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute(
        "LOCK TABLE project_status_updates,project_status_withdrawals,project_status_publications,"
        "automation_rule_versions IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM project_status_withdrawals)
        OR EXISTS(SELECT FROM project_status_publications)
        OR EXISTS(SELECT FROM action_receipts WHERE operation='work.status_update.withdraw')
        OR EXISTS(SELECT FROM confirmations WHERE operation='work.status_update.withdraw')
        OR EXISTS(SELECT FROM automation_rule_versions WHERE spec->>'template'='status_update_publish'
         OR (spec->>'trigger_kind'='domain_event' AND spec->'trigger_config'->>'project_id' IS NOT NULL))
        THEN RAISE EXCEPTION 'Preserve withdrawn reports, scheduled publications and their rules'; END IF; END $$""")
    _function(_seen(), *reversed(SEEN_EDIT))
    _function(RUN, *reversed(RUN_EDIT))
    _function(START, *reversed(START_EDIT))
    _cadence([(after, before) for before, after in reversed(CADENCE_EDITS)])
    op.drop_table("project_status_publications")
    op.execute("DROP TRIGGER work_immutable ON project_status_updates")
    op.execute("""CREATE TRIGGER work_immutable BEFORE UPDATE OR DELETE ON project_status_updates
        FOR EACH ROW EXECUTE FUNCTION reject_work_mutation()""")
    op.drop_table("project_status_withdrawals")
    op.execute("DROP FUNCTION protect_project_status_update()")
    op.drop_column("project_status_updates", "withdrawn_at")
    op.execute("DROP FUNCTION mark_status_update_withdrawn()")
    op.execute("DROP FUNCTION require_status_withdrawal()")
    op.execute("DROP FUNCTION require_status_publication()")
    op.execute("DROP FUNCTION status_publication_slots(jsonb,timestamptz)")
    op.execute("SET LOCAL ROLE NONE")
