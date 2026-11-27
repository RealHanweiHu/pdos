"""Apply P131 body retention, retired vector space collection and correction-card deletion."""

from alembic import op

from migrations.schema_s0_0823 import RUN_GUARD
from migrations.schema_s0_0893 import DELETE_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0952"
down_revision = "s0_0951"
branch_labels = depends_on = None

# Business evidence with a foreign key to the originating run at s0_0950.
# Internal execution ledgers and automatic work-state snapshots are not consumers.
REFERENCES = {
    "action_receipts": "agent_run_id",
    "agent_skill_spot_checks": "run_id",
    "agent_work_products": "run_id",
    "automation_service_attempts": "parent_run_id",
    "automation_trigger_occurrences": "run_id",
    "categories": "created_by_run_id",
    "claims": "run_id",
    "dingtalk_messages": "run_id",
    "dingtalk_summary_deliveries": "run_id",
    "discussion_agent_requests": "run_id",
    "evidence_links": "run_id",
    "knowledge_answer_reviews": "origin_run_id",
    "knowledge_gap_submissions": "run_id",
    "memory_candidates": "run_id",
    "memory_review_items": "run_id",
    "platform_product_links": "run_id",
    "platforms": "run_id",
    "project_context_advances": "run_id",
    "project_plan_adoptions": "run_id",
    "project_planning_withdrawals": "run_id",
    "project_work_derivations": "run_id",
    "proposal_prepared_candidates": "run_id",
    "public_web_snapshots": "registered_by_run_id",
    "scope_note_evidence": "run_id",
    "scope_note_versions": "run_id",
}
NO_REFERENCES = "\n".join(
    f"AND NOT EXISTS (SELECT FROM public.{table} x WHERE x.tenant_id=r.tenant_id "
    f"AND x.{column}=r.id)"
    for table, column in REFERENCES.items()
)
ELIGIBLE = f"""
CREATE FUNCTION public.memory_body_disposable(r public.agent_runs) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT r.state IN ('completed','partial','failed','cancelled') AND r.revert_receipt_id IS NULL
 AND EXISTS (SELECT FROM memory_session_deletions d WHERE d.tenant_id=r.tenant_id
             AND d.session_id=r.session_id AND d.owner_id=r.requester_id)
 {NO_REFERENCES}
 AND NOT EXISTS (SELECT FROM action_receipts a WHERE a.tenant_id=r.tenant_id
                 AND a.subject_type='agent_run' AND a.subject_id=r.id)
 AND NOT EXISTS (SELECT FROM automation_service_attempts a
                 WHERE a.tenant_id=r.tenant_id AND a.run_id=r.id)
 AND NOT EXISTS (SELECT FROM agent_tool_calls k WHERE k.tenant_id=r.tenant_id AND k.run_id=r.id
                 AND k.receipt_id IS NOT NULL)
 AND NOT EXISTS (SELECT FROM skill_revision_candidates k WHERE k.tenant_id=r.tenant_id
                 AND k.sample_run_ids ? r.id::text)
 AND NOT EXISTS (SELECT FROM agent_runs x WHERE x.tenant_id=r.tenant_id AND x.id<>r.id AND (
     x.continued_from_id=r.id OR x.versions#>>'{{work_state_restart,source_run_id}}'=r.id::text
     OR x.versions#>'{{work_state_restart,origin_run_ids}}' ? r.id::text
     OR x.versions->>'draft_discussion_from_id'=r.id::text
     OR x.versions#>'{{memory_usage,episodes}}' ? r.id::text
     OR (x.session_id<>r.session_id
        AND x.versions#>'{{memory_usage,sessions}}' ? r.session_id::text)))
$$
"""

# The stub carries only identifiers needed to preserve outgoing references and an audit marker.
STUB = """
CREATE FUNCTION public.memory_run_stub(v jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
 SELECT jsonb_build_object('body_cleared','session_deleted','memory_usage',
  jsonb_build_object('sessions',coalesce(v#>'{memory_usage,sessions}','[]'::jsonb),
                     'episodes',coalesce(v#>'{memory_usage,episodes}','[]'::jsonb)),
  'version',1) || (SELECT coalesce(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(v)
   WHERE key IN ('draft_discussion_from_id','work_state_restart'))
$$
"""
RUN_EXCEPTION = """
 IF TG_OP='UPDATE' AND current_user='pdos_next_owner' THEN
  IF NEW.goal='[已清除]' AND NEW.result IS NULL
   AND NEW.versions=public.memory_run_stub(OLD.versions)
   AND to_jsonb(NEW)-ARRAY['goal','result','versions']
      =to_jsonb(OLD)-ARRAY['goal','result','versions']
   AND public.memory_body_disposable(OLD) THEN RETURN NEW; END IF;
 END IF;
"""

VECTOR = """
CREATE FUNCTION public.memory_vector_disposable(v public.memory_episode_vectors) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT EXISTS (
  SELECT FROM enterprise_embedding_profiles old
  JOIN enterprise_embedding_profile_heads h USING(tenant_id,profile_id)
  WHERE old.tenant_id=v.tenant_id AND old.id=v.profile_version_id AND h.revision>old.revision
  AND EXISTS (SELECT FROM enterprise_embedding_profiles successor
     WHERE successor.tenant_id=old.tenant_id
    AND successor.profile_id=old.profile_id AND successor.revision>old.revision
    AND successor.revision<=h.revision AND successor.created_at<=now()-interval '30 days')
  AND EXISTS (
   SELECT FROM enterprise_embedding_profiles p JOIN enterprise_embedding_profile_heads n
    USING(tenant_id,profile_id,revision)
   WHERE p.tenant_id=v.tenant_id AND p.enabled AND n.enabled
    AND p.budget_revision>old.budget_revision
       AND p.metadata_json->'data_categories' ? 'owner_session'
    AND EXISTS (SELECT FROM memory_episode_vectors m WHERE m.tenant_id=v.tenant_id
      AND m.owner_id=v.owner_id AND m.episode_id=v.episode_id AND m.profile_version_id=p.id)
    AND NOT EXISTS (
     SELECT FROM memory_episodes e JOIN agent_runs r ON (r.tenant_id,r.id)=(e.tenant_id,e.run_id)
     WHERE e.tenant_id=v.tenant_id AND e.owner_id=v.owner_id AND e.created_at<=p.created_at
     AND NOT r.private_context AND (p.metadata_json->'data_categories' ? 'customer'
       OR (NOT r.data_categories ? 'customer' AND r.customer_identities='[]'::jsonb))
     AND (p.metadata_json->'data_categories' ? 'customer_original'
        OR NOT r.data_categories ? 'customer_original')
     AND NOT EXISTS (SELECT FROM memory_episode_vectors m WHERE m.tenant_id=v.tenant_id
       AND m.owner_id=v.owner_id AND m.episode_id=e.id AND m.profile_version_id=p.id))))
$$
"""
VECTOR_GUARD = """
CREATE FUNCTION public.memory_vector_purge_guard() RETURNS trigger LANGUAGE plpgsql AS $$
 BEGIN
 IF TG_OP='DELETE' THEN
  IF EXISTS (SELECT FROM public.memory_session_deletions d WHERE d.tenant_id=OLD.tenant_id
     AND d.session_id=OLD.session_id AND d.owner_id=OLD.owner_id) THEN RETURN OLD; END IF;
  IF current_user='pdos_next_owner' THEN
   IF public.memory_vector_disposable(OLD) THEN RETURN OLD; END IF;
  END IF;
 END IF;
 RAISE EXCEPTION 'Kernel evidence is append-only';
 END $$
"""
# Non-adopted pending items have no decision FK. Decided items retain linkage only.
CARD_GUARD = """
CREATE FUNCTION public.memory_review_privacy_guard() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public,pg_temp AS $$
 DECLARE item memory_review_items; sid uuid;
 BEGIN
 IF TG_OP='INSERT' THEN item=NEW; ELSE item=OLD; END IF;
 IF item.run_id IS NOT NULL AND item.kind IN ('personal','team') THEN
  SELECT r.session_id INTO STRICT sid FROM agent_runs r WHERE r.tenant_id=item.tenant_id
     AND r.id=item.run_id;
  PERFORM pg_advisory_xact_lock_shared(
     hashtextextended('memory-session-delete:'||item.tenant_id||':'||sid,0));
  IF EXISTS (SELECT FROM memory_session_deletions d WHERE d.tenant_id=item.tenant_id
     AND d.session_id=sid) THEN
   IF TG_OP='DELETE' AND NOT EXISTS (SELECT FROM memory_review_decisions x
      WHERE x.tenant_id=item.tenant_id
    AND x.item_id=item.id) THEN RETURN OLD; END IF;
   IF TG_OP='UPDATE' AND NEW.text='[已清除]' AND to_jsonb(NEW)-'text'=to_jsonb(OLD)-'text'
    AND EXISTS (SELECT FROM memory_review_decisions x WHERE x.tenant_id=item.tenant_id
       AND x.item_id=item.id)
    THEN RETURN NEW; END IF;
   RAISE EXCEPTION 'Deleted session cannot create a correction card';
  END IF;
 END IF;
 IF TG_OP='INSERT' THEN RETURN NEW; END IF;
 RAISE EXCEPTION 'Kernel evidence is append-only';
 END $$
"""
CARD_CLEAN = """
 PERFORM 1 FROM public.memory_review_items i JOIN public.agent_runs r
    ON (r.tenant_id,r.id)=(i.tenant_id,i.run_id)
  WHERE i.tenant_id=t AND r.session_id=sid AND i.kind IN ('personal','team')
     ORDER BY i.id FOR UPDATE OF i;
 DELETE FROM public.memory_review_items i USING public.agent_runs r
    WHERE (r.tenant_id,r.id)=(i.tenant_id,i.run_id)
  AND i.tenant_id=t AND r.session_id=sid AND i.kind IN ('personal','team')
  AND NOT EXISTS (SELECT FROM public.memory_review_decisions d WHERE d.tenant_id=t
     AND d.item_id=i.id);
 UPDATE public.memory_review_items i SET text='[已清除]' FROM public.agent_runs r
  WHERE (r.tenant_id,r.id)=(i.tenant_id,i.run_id) AND i.tenant_id=t AND r.session_id=sid
   AND i.kind IN ('personal','team') AND i.text IS DISTINCT FROM '[已清除]';
"""
# Only the final model answer, questions, steering and original words are erased.
# Execution bindings, billing, source references and committed business evidence stay immutable.
CHILDREN = {
    "agent_run_inputs": ("answers", "{}"),
    "agent_run_events": ("body", '{"type":"body_cleared"}'),
}

CHILD_GUARD = """
CREATE FUNCTION public.memory_run_child_purge_guard() RETURNS trigger LANGUAGE plpgsql AS $$
 BEGIN
 IF current_user='pdos_next_owner' AND TG_OP='UPDATE' THEN
  IF to_jsonb(NEW)-TG_ARGV[0]=to_jsonb(OLD)-TG_ARGV[0]
   AND to_jsonb(NEW)->TG_ARGV[0]=TG_ARGV[1]::jsonb AND EXISTS(
    SELECT FROM public.agent_runs r WHERE (r.tenant_id,r.id)=(OLD.tenant_id,OLD.run_id)
    AND public.memory_body_disposable(r)) THEN RETURN NEW; END IF;
 END IF;
 RAISE EXCEPTION 'Kernel evidence is append-only';
 END $$
"""
MODEL_EXCEPTION = """
 IF TG_OP='UPDATE' AND current_user='pdos_next_owner' AND OLD.tool='model' THEN
  IF to_jsonb(NEW)-'result'=to_jsonb(OLD)-'result' AND NEW.result='{"body_cleared":true}'::jsonb
   AND EXISTS(SELECT FROM public.agent_runs r WHERE (r.tenant_id,r.id)=(OLD.tenant_id,OLD.run_id)
      AND public.memory_body_disposable(r)) THEN RETURN NEW; END IF;
 END IF;
"""

CLEAR = """
CREATE FUNCTION public.memory_purge_private_data(t uuid,batch integer)
RETURNS TABLE(runs integer,vectors integer) LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,public,pg_temp AS $$
 DECLARE ids uuid[];
 BEGIN
 IF t IS NULL OR t IS DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid
 OR batch IS NULL OR batch NOT BETWEEN 1 AND 200
    THEN RAISE EXCEPTION 'Invalid retention scope'; END IF;
 SELECT array_agg(id) INTO ids FROM (SELECT r.id FROM memory_session_deletions d JOIN agent_runs r
  ON (r.tenant_id,r.session_id)=(d.tenant_id,d.session_id) WHERE d.tenant_id=t
  AND r.versions->>'body_cleared' IS DISTINCT FROM 'session_deleted'
  AND memory_body_disposable(r) ORDER BY d.created_at,r.id LIMIT batch FOR UPDATE OF r) selected;
 UPDATE agent_run_inputs SET answers='{}'::jsonb WHERE tenant_id=t AND run_id=ANY(ids);
 UPDATE agent_run_events SET body=jsonb_build_object('type','body_cleared')
  WHERE tenant_id=t AND run_id=ANY(ids);
 UPDATE agent_tool_calls SET result='{"body_cleared":true}' WHERE tenant_id=t AND run_id=ANY(ids)
  AND tool='model' AND result IS NOT NULL;
 UPDATE agent_runs r SET goal='[已清除]',result=NULL,versions=memory_run_stub(r.versions)
 WHERE r.tenant_id=t AND r.id=ANY(ids);
 GET DIAGNOSTICS runs = ROW_COUNT;
 WITH eligible AS (SELECT v.id FROM memory_episode_vectors v WHERE v.tenant_id=t
  AND memory_vector_disposable(v) ORDER BY v.id LIMIT batch FOR UPDATE)
 DELETE FROM memory_episode_vectors v USING eligible WHERE v.tenant_id=t AND v.id=eligible.id;
 GET DIAGNOSTICS vectors = ROW_COUNT;
 RETURN NEXT;
 END $$
"""

FUNCTIONS = {
    "memory_body_disposable(agent_runs)": ELIGIBLE,
    "memory_run_stub(jsonb)": STUB,
    "memory_run_child_purge_guard()": CHILD_GUARD,
    "memory_vector_disposable(memory_episode_vectors)": VECTOR,
    "memory_vector_purge_guard()": VECTOR_GUARD,
    "memory_review_privacy_guard()": CARD_GUARD.replace(
        "LANGUAGE plpgsql", "LANGUAGE plpgsql SECURITY DEFINER"
    ),
    "memory_purge_private_data(uuid,integer)": CLEAR,
}
PREVIOUS_DELETE = DELETE_SQL.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")


def _sql(statement):
    op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})


def _triggers(install):
    from migrations.versions.s0_0949_memory_tool_call_copies import _definition

    conn = op.get_bind()
    kernel = _definition(conn, "public.kernel_call_guard()")
    # Keep D484's marker adjacent to its own anchor so its independent round trip is exact.
    anchor = "/* D484 */"
    before, after = (
        (anchor, MODEL_EXCEPTION + anchor) if install else (MODEL_EXCEPTION + anchor, anchor)
    )
    if kernel.count(before) != 1:
        raise RuntimeError("Unexpected model call guard")
    _sql(kernel.replace(before, after))
    for table, (col, value) in CHILDREN.items():
        guard = (
            f"memory_run_child_purge_guard('{col}','{value}')"
            if install
            else "kernel_append_only()"
        )
        _sql(f"DROP TRIGGER kernel_append ON {table}")
        _sql(
            f"CREATE TRIGGER kernel_append BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION public.{guard}"
        )
    for table, name, events, previous, new in (
        (
            "memory_episode_vectors",
            "memory_episode_vectors_append_only",
            "UPDATE OR DELETE",
            "memory_session_purge_guard",
            "memory_vector_purge_guard",
        ),
        (
            "memory_review_items",
            "memory_review_items_no_update",
            "UPDATE",
            "kernel_append_only",
            "memory_review_privacy_guard",
        ),
        (
            "memory_review_items",
            "memory_review_items_no_delete",
            "DELETE",
            "kernel_append_only",
            "memory_review_privacy_guard",
        ),
    ):
        _sql(f"DROP TRIGGER {name} ON public.{table}")
        _sql(
            f"CREATE TRIGGER {name} BEFORE {events} ON public.{table} FOR EACH ROW "
            f"EXECUTE FUNCTION public.{new if install else previous}()"
        )


# These forced-RLS tables otherwise hide rows from the non-login function owner.
RETENTION_READS = (
    "agent_work_products",
    "dingtalk_messages",
    "enterprise_embedding_profile_heads",
    "enterprise_embedding_profiles",
)


def upgrade():
    ordinary_owner()
    for table in RETENTION_READS:
        _sql(
            f"CREATE POLICY retention_scan ON public.{table} FOR SELECT TO pdos_next_owner "
            "USING (pg_has_role(session_user,'pdos_next_dispatch','MEMBER') AND tenant_id="
            "nullif(current_setting('pdos.tenant_id',true),'')::uuid)"
        )
    for signature, definition in FUNCTIONS.items():
        _sql(definition)
        _sql(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    _sql("GRANT EXECUTE ON FUNCTION memory_purge_private_data(uuid,integer) TO pdos_next_dispatch")
    _sql(
        RUN_GUARD.replace(
            "DECLARE s agent_sessions; BEGIN", "DECLARE s agent_sessions; BEGIN" + RUN_EXCEPTION
        )
    )
    _sql(PREVIOUS_DELETE.replace(" RETURN done;\nEND;", CARD_CLEAN + " RETURN done;\nEND;"))
    _triggers(True)
    _sql(
        "CREATE TRIGGER memory_review_session_present BEFORE INSERT ON memory_review_items "
        "FOR EACH ROW EXECUTE FUNCTION memory_review_privacy_guard()"
    )
    # Previous deletions predate correction-card cleanup.
    _sql(
        "DO $$ DECLARE t uuid; sid uuid; BEGIN FOR t,sid IN SELECT tenant_id,session_id "
        "FROM memory_session_deletions LOOP " + CARD_CLEAN + " END LOOP; END $$"
    )
    _sql("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for table in RETENTION_READS:
        _sql(f"DROP POLICY retention_scan ON public.{table}")
    _sql("DROP TRIGGER memory_review_session_present ON memory_review_items")
    _triggers(False)
    _sql(PREVIOUS_DELETE)
    _sql(RUN_GUARD)
    for signature in reversed(FUNCTIONS):
        _sql(f"DROP FUNCTION public.{signature}")
    _sql("SET LOCAL ROLE NONE")
