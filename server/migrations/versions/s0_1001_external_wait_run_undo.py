"""P276 / D935: whole-run undo of run-created external waits by removing their Current pointer.

External wait versions and action receipts remain immutable history. When a human confirms
``ai.run.revert`` on a run that created an external wait (and no later receipt or other
record references that wait), ``external_wait_currents`` deletes that wait's live pointer
so every reader (boards, attention prompts, automations, blocked-task views, inbox
reminders, handover, tooling progress, enterprise search, and 小Pai ``work.external_wait.read``)
immediately excludes it without side-table tombstones or per-view filters.

Database guards:
- ``pdos_next_app`` gets ``DELETE`` on ``external_wait_currents`` with the same category and
  project visibility RLS predicate as ``external_wait_advance``.
- ``protect_external_wait_current()`` permits ``DELETE`` only for an active human acting as
  requester with category write access.
- Deferred constraint trigger ``external_wait_current_withdraw_atom``
  (``require_external_wait_withdraw()``) verifies at commit that a same-transaction
  ``ai.run.revert`` receipt and its consumed ``agent_run`` confirmation reverted the exact
  run that created the wait (revision 1 ``create`` through ``OLD.revision`` with no other
  receipts).
- ``revert_nested_uuids`` and ``revert_subjects_consumed`` learn ``work.external_wait.record``
  / ``external_wait`` and scan both the legacy tables and all work/wait/attention/automation/
  supply/notification/inbox/handover tables for any FK, column, or nested JSONB reference to
  the wait id or any of its version ids.
"""

# Exact SQL fragments are matched against the installed functions on upgrade and downgrade.
# ruff: noqa: E501

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1001"
down_revision = "s0_1000"
branch_labels = None
depends_on = None

POLICY_PREDICATE = (
    "public.category_access(tenant_id,category_id,true) "
    "AND public.category_access(tenant_id,category_id) "
    "AND EXISTS(SELECT 1 FROM public.projects p "
    "WHERE p.tenant_id=external_wait_currents.tenant_id "
    "AND p.category_id=external_wait_currents.category_id "
    "AND p.product_id=external_wait_currents.product_id "
    "AND p.id=external_wait_currents.project_id "
    "AND p.owner_id=external_wait_currents.owner_id "
    "AND p.visibility=external_wait_currents.visibility)"
)

PROTECT_OLD = """ END IF;
 RAISE EXCEPTION 'external_wait_currents requires one exact Current CAS' USING ERRCODE='23514';"""

PROTECT_NEW = """ ELSIF TG_OP='DELETE' AND public.scope_actor()=public.scope_requester()
  AND public.category_access(OLD.tenant_id,OLD.category_id,true)
  AND EXISTS(SELECT 1 FROM public.principals h WHERE h.tenant_id=OLD.tenant_id
   AND h.id=public.scope_requester() AND h.kind='human' AND h.active) THEN RETURN OLD;
 END IF;
 RAISE EXCEPTION 'external_wait_currents requires one exact Current CAS' USING ERRCODE='23514';"""

WITHDRAW_FUNCTION = """
CREATE FUNCTION public.require_external_wait_withdraw() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $external_wait_undo$
DECLARE
 r public.action_receipts;
 ar public.agent_runs;
 c public.confirmations;
 v_count integer;
 own_count integer;
 max_rev integer;
 latest_id uuid;
BEGIN
 IF EXISTS(SELECT 1 FROM public.external_wait_currents cur
   WHERE cur.tenant_id=OLD.tenant_id AND cur.product_id=OLD.product_id AND cur.wait_id=OLD.wait_id) THEN
  RAISE EXCEPTION 'External wait withdrawal must remove its Current pointer' USING ERRCODE='23514';
 END IF;
 SELECT * INTO r FROM public.action_receipts
  WHERE tenant_id=OLD.tenant_id AND category_id=OLD.category_id AND product_id=OLD.product_id
   AND operation='ai.run.revert' AND subject_type='agent_run'
   AND actor_id=public.scope_requester() AND requester_id=public.scope_requester()
   AND run_id IS NULL AND agent_run_id IS NULL
   AND xmin::text::bigint=txid_current()%4294967296
  ORDER BY created_at DESC LIMIT 1;
 IF r.id IS NULL OR r.confirmation_id IS NULL THEN
  RAISE EXCEPTION 'External wait Current delete requires a same-transaction ai.run.revert receipt' USING ERRCODE='23514';
 END IF;
 SELECT * INTO c FROM public.confirmations
  WHERE tenant_id=OLD.tenant_id AND id=r.confirmation_id;
 IF c.id IS NULL OR c.consumed IS DISTINCT FROM true
  OR c.operation<>'ai.run.revert' OR c.subject_type<>'agent_run'
  OR c.subject_id<>r.subject_id OR c.actor_id<>r.requester_id THEN
  RAISE EXCEPTION 'External wait withdrawal requires its consumed ai.run.revert confirmation' USING ERRCODE='23514';
 END IF;
 SELECT * INTO ar FROM public.agent_runs
  WHERE tenant_id=OLD.tenant_id AND id=r.subject_id;
 IF ar.id IS NULL OR ar.category_id IS DISTINCT FROM OLD.category_id
  OR ar.product_id IS DISTINCT FROM OLD.product_id
  OR ar.requester_id IS DISTINCT FROM r.requester_id
  OR ar.revert_receipt_id IS DISTINCT FROM r.id
  OR ar.reverted_at IS NULL THEN
  RAISE EXCEPTION 'External wait withdrawal must bind its reverted run' USING ERRCODE='23514';
 END IF;
 SELECT count(*), max(v.revision) INTO v_count, max_rev
  FROM public.external_wait_versions v
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id AND v.wait_id=OLD.wait_id;
 SELECT v.id INTO latest_id FROM public.external_wait_versions v
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
   AND v.wait_id=OLD.wait_id AND v.revision=max_rev;
 SELECT count(*) INTO own_count
  FROM public.external_wait_versions v
  JOIN public.action_receipts vr ON vr.tenant_id=v.tenant_id AND vr.id=v.receipt_id
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id AND v.wait_id=OLD.wait_id
   AND vr.operation='work.external_wait.record' AND vr.subject_type='external_wait'
   AND vr.subject_id=v.id AND vr.agent_run_id=ar.id
   AND vr.actor_id=ar.writer_id AND vr.requester_id=ar.requester_id
   AND v.actor_id=ar.writer_id AND v.requester_id=ar.requester_id;
 IF v_count<1 OR own_count<>v_count OR max_rev<>OLD.revision OR latest_id IS DISTINCT FROM OLD.version_id
  OR NOT EXISTS(SELECT 1 FROM public.external_wait_versions v
   WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
    AND v.wait_id=OLD.wait_id AND v.revision=1 AND v.action='create') THEN
  RAISE EXCEPTION 'External wait withdrawal only permits runs that created the wait with no later receipts' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END;
$external_wait_undo$
"""

NESTED_UUIDS_FUNCTION = """
CREATE FUNCTION public.revert_nested_uuids(value jsonb, depth integer DEFAULT 0) RETURNS uuid[]
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $nested_uuids$
DECLARE
 answer uuid[]='{}';
 child record;
 item jsonb;
 raw text;
 identity_keys text[]=ARRAY[
  'accountable_owner_id','actor_id','category_id','human_owner_id','id',
  'named_decider_id','owner_id','principal_id','product_id','requester_id',
  'tenant_id','writer_id'
 ];
BEGIN
 IF jsonb_typeof(value)='object' THEN
  FOR child IN SELECT key,v FROM jsonb_each(value) AS x(key,v) LOOP
   IF depth>0 OR NOT child.key=ANY(identity_keys) THEN
    answer=answer || public.revert_nested_uuids(child.v, depth+1);
   END IF;
  END LOOP;
 ELSIF jsonb_typeof(value)='array' THEN
  FOR item IN SELECT v FROM jsonb_array_elements(value) AS x(v) LOOP
   answer=answer || public.revert_nested_uuids(item, depth+1);
  END LOOP;
 ELSIF jsonb_typeof(value)='string' THEN
  raw=value #>> '{}';
  IF length(raw)=36 AND raw ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN
   answer=array_append(answer, raw::uuid);
  END IF;
 END IF;
 RETURN answer;
END;
$nested_uuids$
"""

WAIT_TABLES_SQL = (
    "ARRAY['external_wait_versions','work_task_versions','work_task_changes',"
    "'project_status_updates','project_governance_events','project_open_items',"
    "'project_risk_followups','project_tracking_entries','supply_commitment_versions',"
    "'discussion_threads','notifications','automation_trigger_occurrences',"
    "'automation_causal_chains','automation_service_attempts','field_feedback_versions',"
    "'knowledge_candidate_versions','knowledge_rule_versions','scope_note_versions',"
    "'scope_note_evidence','release_packages','release_decisions',"
    "'release_exception_decisions','export_audits']"
)

CONSUMED_CHANGES = [
    (
        "lineages uuid[]='{}'; history uuid[]='{}';",
        "lineages uuid[]='{}'; history uuid[]='{}'; wait_ids uuid[]='{}'; "
        f"wait_tables text[]={WAIT_TABLES_SQL};",
    ),
    (
        "'evidence.link.create','product.definition.item.patch','category.knowledge.add')",
        "'evidence.link.create','product.definition.item.patch','category.knowledge.add','work.external_wait.record')",
    ),
    (
        "OR (rr.operation<>'product.definition.item.patch' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(v) WHERE v->>'type'=rr.subject_type AND (v->>'id')::uuid=rr.subject_id))",
        "OR (rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record') AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(v) WHERE v->>'type'=rr.subject_type AND (v->>'id')::uuid=rr.subject_id))\n"
        "   OR (rr.operation='work.external_wait.record' AND NOT EXISTS(SELECT 1 FROM external_wait_versions wv WHERE wv.tenant_id=t AND wv.category_id=c AND wv.product_id=ar.product_id AND wv.id=rr.subject_id AND wv.receipt_id=rr.id AND EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(v) WHERE v->>'type'='external_wait' AND (v->>'id')::uuid=wv.wait_id)))",
    ),
    (
        "  ELSIF target->>'type'='definition_spec' THEN",
        "  ELSIF target->>'type'='external_wait' THEN\n"
        "   IF NOT EXISTS(SELECT 1 FROM external_wait_currents ew\n"
        "     WHERE ew.tenant_id=t AND ew.category_id=c AND ew.product_id=ar.product_id\n"
        "      AND ew.wait_id=(target->>'id')::uuid)\n"
        "    OR NOT EXISTS(SELECT 1 FROM external_wait_versions wv\n"
        "     WHERE wv.tenant_id=t AND wv.category_id=c AND wv.product_id=ar.product_id\n"
        "      AND wv.wait_id=(target->>'id')::uuid AND wv.revision=1 AND wv.action='create'\n"
        "      AND wv.actor_id=ar.writer_id AND wv.requester_id=ar.requester_id\n"
        "      AND wv.receipt_id=ANY(own_receipts))\n"
        "    OR EXISTS(SELECT 1 FROM external_wait_versions wv\n"
        "     WHERE wv.tenant_id=t AND wv.category_id=c AND wv.product_id=ar.product_id\n"
        "      AND wv.wait_id=(target->>'id')::uuid\n"
        "      AND (wv.actor_id IS DISTINCT FROM ar.writer_id OR wv.requester_id IS DISTINCT FROM ar.requester_id\n"
        "       OR NOT wv.receipt_id=ANY(own_receipts))) THEN RETURN true; END IF;\n"
        "   wait_ids=array_append(wait_ids,(target->>'id')::uuid);\n"
        "   ids=ids||ARRAY(SELECT wv.id FROM external_wait_versions wv\n"
        "    WHERE wv.tenant_id=t AND wv.category_id=c AND wv.product_id=ar.product_id\n"
        "     AND wv.wait_id=(target->>'id')::uuid);\n"
        "  ELSIF target->>'type'='definition_spec' THEN",
    ),
    (
        "   IF lifecycle_payload_links(payload) && ids OR m3_evidence_reference_ids(payload) && ids THEN RETURN true; END IF;",
        "   IF lifecycle_payload_links(payload) && ids OR m3_evidence_reference_ids(payload) && ids\n"
        "    OR (cardinality(wait_ids)>0 AND public.revert_nested_uuids(payload) && ids) THEN RETURN true; END IF;",
    ),
    (
        " END LOOP;\n RETURN false;",
        " END LOOP;\n"
        " IF cardinality(wait_ids)>0 THEN\n"
        "  FOREACH table_name IN ARRAY wait_tables LOOP\n"
        "   FOR payload IN EXECUTE format('SELECT to_jsonb(x) FROM public.%I x WHERE tenant_id=$1 AND category_id=$2',table_name) USING t,c LOOP\n"
        "    IF (payload->>'id')::uuid=ANY(ids) OR (payload->>'id')::uuid=ANY(own_receipts)\n"
        "       OR (payload->>'receipt_id')::uuid=ANY(own_receipts)\n"
        "       OR (payload->>'receipt_id')::uuid=ar.revert_receipt_id THEN CONTINUE; END IF;\n"
        "    IF table_name='external_wait_versions' AND (payload->>'wait_id')::uuid=ANY(wait_ids) THEN CONTINUE; END IF;\n"
        "    IF lifecycle_payload_links(payload) && ids OR public.revert_nested_uuids(payload) && ids THEN RETURN true; END IF;\n"
        "   END LOOP;\n"
        "  END LOOP;\n"
        "  IF EXISTS(SELECT 1 FROM public.inbox_states x WHERE x.tenant_id=t AND x.target_id=ANY(ids)) THEN RETURN true; END IF;\n"
        "  IF EXISTS(SELECT 1 FROM public.project_team_changes x WHERE x.tenant_id=t AND public.revert_nested_uuids(to_jsonb(x)) && ids) THEN RETURN true; END IF;\n"
        " END IF;\n"
        " RETURN false;",
    ),
]


def _replace_all(sql, changes, forward, message):
    for old, new in changes:
        if not forward:
            old, new = new, old
        if sql.count(old) != 1:
            raise RuntimeError(f"{message}: expected 1 occurrence of anchor: {old[:80]!r}")
        sql = sql.replace(old, new, 1)
    return sql


def upgrade():
    ordinary_owner()
    conn = op.get_bind()

    conn.exec_driver_sql(NESTED_UUIDS_FUNCTION, execution_options={"no_parameters": True})
    op.execute(
        "REVOKE ALL ON FUNCTION public.revert_nested_uuids(jsonb,integer) "
        "FROM PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"
    )

    op.execute("GRANT DELETE ON public.external_wait_currents TO pdos_next_app")
    op.execute(
        "CREATE POLICY external_wait_withdraw ON public.external_wait_currents "
        f"FOR DELETE TO pdos_next_app USING({POLICY_PREDICATE})"
    )

    protect_sql = conn.scalar(
        text("SELECT pg_get_functiondef('public.protect_external_wait_current()'::regprocedure)")
    )
    protect_sql = _replace_all(
        protect_sql,
        [(PROTECT_OLD, PROTECT_NEW)],
        True,
        "Unexpected protect_external_wait_current guard",
    )
    conn.exec_driver_sql(protect_sql, execution_options={"no_parameters": True})

    conn.exec_driver_sql(WITHDRAW_FUNCTION, execution_options={"no_parameters": True})
    op.execute(
        "REVOKE ALL ON FUNCTION public.require_external_wait_withdraw() "
        "FROM PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER external_wait_current_withdraw_atom "
        "AFTER DELETE ON public.external_wait_currents "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION public.require_external_wait_withdraw()"
    )

    consumed_sql = conn.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'public.revert_subjects_consumed(uuid,uuid,jsonb,uuid[])'::regprocedure)"
        )
    )
    consumed_sql = _replace_all(
        consumed_sql,
        CONSUMED_CHANGES,
        True,
        "Unexpected revert_subjects_consumed guard",
    )
    conn.exec_driver_sql(consumed_sql, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    conn = op.get_bind()
    op.execute("LOCK TABLE public.external_wait_versions,public.external_wait_currents IN SHARE MODE")
    if conn.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM public.external_wait_versions v "
            "WHERE NOT EXISTS (SELECT 1 FROM public.external_wait_currents c "
            "WHERE c.tenant_id=v.tenant_id AND c.product_id=v.product_id AND c.wait_id=v.wait_id))"
        )
    ):
        raise RuntimeError("Preserve external waits withdrawn by whole-run undo")

    consumed_sql = conn.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'public.revert_subjects_consumed(uuid,uuid,jsonb,uuid[])'::regprocedure)"
        )
    )
    consumed_sql = _replace_all(
        consumed_sql,
        list(reversed(CONSUMED_CHANGES)),
        False,
        "Unexpected revert_subjects_consumed guard",
    )
    conn.exec_driver_sql(consumed_sql, execution_options={"no_parameters": True})

    op.execute(
        "DROP TRIGGER external_wait_current_withdraw_atom ON public.external_wait_currents"
    )
    op.execute("DROP FUNCTION public.require_external_wait_withdraw()")

    protect_sql = conn.scalar(
        text("SELECT pg_get_functiondef('public.protect_external_wait_current()'::regprocedure)")
    )
    protect_sql = _replace_all(
        protect_sql,
        [(PROTECT_OLD, PROTECT_NEW)],
        False,
        "Unexpected protect_external_wait_current guard",
    )
    conn.exec_driver_sql(protect_sql, execution_options={"no_parameters": True})

    op.execute("DROP POLICY external_wait_withdraw ON public.external_wait_currents")
    op.execute("REVOKE DELETE ON public.external_wait_currents FROM pdos_next_app")
    op.execute("DROP FUNCTION public.revert_nested_uuids(jsonb,integer)")
    op.execute("SET LOCAL ROLE NONE")
