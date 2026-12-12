"""P277 D962: named project close, owner handover and model sustaining scope."""

# ruff: noqa: E501 -- replaced SQL fragments also identify the exact preceding definition.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_1005_professional_grants import PREVIOUS_T2
from migrations.versions.s0_1010_stage_gate_risk import NOTIFY
from migrations.versions.s0_1013_dispositions import NOTIFY_SELF
from migrations.versions.s0_1013_dispositions import OLD_OPS as QUALITY_BEFORE_OPS
from migrations.versions.s0_1013_dispositions import OPERATIONS as QUALITY_D961C_OPS

revision = "s0_1014"
down_revision = "s0_1013"
branch_labels = depends_on = None

HOME = "(SELECT h.id FROM public.projects h WHERE h.tenant_id=t AND h.category_id=v.category_id AND h.product_id=v.product_id AND h.trigger_type='sustaining')"
AUTH_PROJECT = f"COALESCE(v.project_id,{HOME})"
G0 = " IF actual.g0_decision_id IS NULL THEN"
HOME_ORIGIN = (
    """
 IF actual.trigger_type='sustaining' THEN
  IF actual.g0_decision_id IS NOT NULL OR actual.trigger_id IS DISTINCT FROM actual.product_id
   OR NOT EXISTS(SELECT FROM products m WHERE m.tenant_id=actual.tenant_id AND m.category_id=actual.category_id
    AND m.id=actual.product_id AND m.owner_id=actual.owner_id AND m.visibility=actual.visibility)
   OR NOT EXISTS(SELECT FROM action_receipts r JOIN principals writer ON writer.tenant_id=r.tenant_id AND writer.id=r.actor_id
    JOIN confirmations c ON c.tenant_id=r.tenant_id AND c.id=r.confirmation_id
    WHERE r.tenant_id=actual.tenant_id AND r.product_id=actual.product_id AND r.category_id=actual.category_id
     AND r.actor_id=r.requester_id AND r.actor_id=scope_actor() AND writer.kind='human' AND writer.active
     AND c.consumed AND c.operation=r.operation AND r.run_id IS NULL AND r.agent_run_id IS NULL
     AND ((r.operation='project.sustaining.open' AND r.subject_id=actual.id AND r.actor_id=actual.owner_id)
      OR (r.operation='project.close' AND r.result->>'sustaining_project_id'=actual.id::text)))
  THEN RAISE EXCEPTION 'Sustaining scope requires its named model-bound receipt' USING ERRCODE='23514'; END IF;
  RETURN NULL;
 END IF;
"""
    + G0
)
# Team audience rows have an immutable (target, owner) identity. Move the existing
# team across the owner change while the original target is still valid for DELETE
# and the new target is valid for INSERT. The deferred guard requires a signed receipt.
HANDOVER = """
CREATE FUNCTION transfer_project_team_owner(t uuid, pid uuid, expected integer, successor uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE p projects;
BEGIN
 SELECT * INTO p FROM projects WHERE tenant_id=t AND id=pid FOR UPDATE;
 IF NOT FOUND OR t IS DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid
  OR p.owner_id IS DISTINCT FROM scope_actor() OR scope_actor() IS DISTINCT FROM scope_requester()
  OR p.status<>'active' OR p.revision<>expected OR p.owner_id=successor
  OR NOT category_access(t,p.category_id,true)
  OR NOT EXISTS(SELECT FROM principals h WHERE h.tenant_id=t AND h.id=p.owner_id AND h.active AND h.kind='human')
  OR NOT EXISTS(SELECT FROM project_members m JOIN principals h ON h.tenant_id=t AND h.id=m.principal_id
    JOIN grants g ON g.tenant_id=t AND g.principal_id=h.id AND g.category_id=p.category_id
    WHERE m.tenant_id=t AND m.project_id=pid AND m.principal_id=successor AND m.left_at IS NULL
     AND h.active AND h.kind='human' AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>now()))
 THEN RAISE EXCEPTION 'Named project transfer requires the current owner and an active successor' USING ERRCODE='23514'; END IF;
 DELETE FROM object_audiences WHERE tenant_id=t AND category_id=p.category_id
  AND object_type='projects' AND subject_id=pid AND owner_id=p.owner_id;
 UPDATE projects SET owner_id=successor,revision=expected+1 WHERE tenant_id=t AND id=pid;
 INSERT INTO object_audiences(id,created_at,tenant_id,category_id,object_type,subject_id,owner_id,principal_id)
 SELECT gen_random_uuid(),statement_timestamp(),t,p.category_id,'projects',pid,successor,m.principal_id FROM project_members m
 WHERE m.tenant_id=t AND m.project_id=pid AND m.left_at IS NULL;
END $$;
REVOKE ALL ON FUNCTION transfer_project_team_owner(uuid,uuid,integer,uuid) FROM PUBLIC,pdos_agent;
GRANT EXECUTE ON FUNCTION transfer_project_team_owner(uuid,uuid,integer,uuid) TO pdos_next_app;
"""
# s0_1013 already extended the s0_1010 self-notice rule; append to its final text.
TRANSFER_NOTICE = NOTIFY_SELF.replace(
    " THEN RETURN NULL;",
    """ AND NOT (p_reason='project.owner.transferred' AND p_category='assigned' AND writer.kind='human'
 AND p_kind='project' AND p_project=p_subject AND EXISTS(SELECT FROM action_receipts r WHERE r.tenant_id=t
 AND r.id::text=p_latest->>'receipt_id' AND r.operation='project.owner.transfer' AND r.subject_id=p_project
 AND r.actor_id=writer.id AND r.result->>'previous_owner_id'=p_recipient::text))
 THEN RETURN NULL;""",
)
QUALITY = "require_quality_change_atom()"
RULE = "assert_knowledge_rule(uuid,uuid)"
PROF = "assert_knowledge_professional(uuid,uuid)"
FIELD = "assert_field_feedback(uuid,uuid)"
FIELD_PROJECT = "v.project_id IS NULL OR EXISTS(SELECT 1 FROM public.project_product_links"
FIELD_HOME = "EXISTS(SELECT FROM public.projects h WHERE h.tenant_id=t AND h.category_id=v.category_id AND h.product_id=v.product_id AND h.id=v.project_id AND h.trigger_type='sustaining')"
FIELD_ORIGIN = """
    IF NEW.operation='quality.issue.from_feedback' AND NOT EXISTS(
     SELECT FROM public.field_feedback_versions f JOIN public.field_feedback_currents c ON c.version_id=f.id
     JOIN public.projects p ON p.tenant_id=f.tenant_id AND p.product_id=f.product_id AND p.id=NEW.project_id
     WHERE f.tenant_id=NEW.tenant_id AND f.product_id=NEW.product_id
      AND f.feedback_id::text=NEW.input_snapshot#>>'{feedback,id}' AND f.revision::text=NEW.input_snapshot#>>'{feedback,revision}'
      AND f.id::text=NEW.issue_snapshot#>>'{field_feedback,version_id}' AND NEW.sources=f.sources
      AND NEW.issue_snapshot->'failures'='[]'::jsonb AND NEW.required_source_read_set @> f.reads
      AND NEW.issue_snapshot#>'{field_feedback,sources}'=f.sources
      AND (f.visibility='category' OR NEW.visibility='private') AND p.status='active'
      AND (p.id=f.project_id OR (p.trigger_type='sustaining' AND (f.project_id IS NULL OR EXISTS(
       SELECT FROM public.projects origin_project WHERE origin_project.id=f.project_id AND origin_project.status='closed'))))
    ) THEN RAISE EXCEPTION 'Field issue needs the actual current model feedback' USING ERRCODE='23514'; END IF;
"""
RECEIPT_FN = "assert_quality_change_receipt(uuid,uuid,uuid,integer,text,text,uuid,text)"
CONFIG = "AND EXISTS(SELECT 1 FROM public.project_product_links link WHERE link.tenant_id=t AND link.category_id=v.category_id AND link.product_id=v.product_id AND link.project_id=v.project_id AND link.definition_id=target.definition_id AND link.definition_revision=target.definition_revision)"
PROCESS = "AND EXISTS(SELECT 1 FROM public.engineering_configurations engineering JOIN public.project_product_links link ON link.tenant_id=engineering.tenant_id AND link.category_id=engineering.category_id AND link.product_id=engineering.product_id AND link.definition_id=engineering.definition_id AND link.definition_revision=engineering.definition_revision\n    WHERE engineering.tenant_id=t AND engineering.category_id=v.category_id AND engineering.product_id=v.product_id AND engineering.id=target.engineering_configuration_id AND engineering.revision=target.engineering_revision AND link.project_id=v.project_id)"
CHANGES = (
    ("m3_project_g0_insert_guard()", G0, HOME_ORIGIN),
    (NOTIFY, NOTIFY_SELF, TRANSFER_NOTICE),
    (RULE, CONFIG, CONFIG.replace("AND EXISTS(", "AND (v.project_id IS NULL OR EXISTS(") + ")"),
    (RULE, PROCESS, PROCESS.replace("AND EXISTS(", "AND (v.project_id IS NULL OR EXISTS(") + ")"),
    (FIELD, FIELD_PROJECT, FIELD_PROJECT.replace("IS NULL OR", "IS NULL OR " + FIELD_HOME + " OR")),
    (QUALITY, "    target := NEW;", "    target := NEW;" + FIELD_ORIGIN),
    (
        QUALITY,
        "NEW.operation<>'quality.issue.create'",
        "NEW.operation NOT IN ('quality.issue.create','quality.issue.from_feedback')",
    ),
    (
        QUALITY,
        "NEW.operation='quality.issue.create'",
        "NEW.operation IN ('quality.issue.create','quality.issue.from_feedback')",
    ),
    (
        RECEIPT_FN,
        "WHEN 'quality.issue.create' THEN 'issue.created'",
        "WHEN 'quality.issue.from_feedback' THEN 'issue.created' WHEN 'quality.issue.create' THEN 'issue.created'",
    ),
)
CHANGES = CHANGES + tuple(
    (PROF, old, old.replace("v.project_id", AUTH_PROJECT))
    for old in (
        "'project_id',v.project_id)",
        "f.project_id=v.project_id",
        "p.project_id=v.project_id",
    )
)
VIS = "visibility IN ('private','category','audience') AND "
# s0_1003 and s0_1013 extend the same CHECK earlier in the chain; build on their final list.
QUALITY_OPERATIONS = QUALITY_BEFORE_OPS + QUALITY_D961C_OPS
CONSTRAINTS = [
    (
        "projects",
        "projects_check",
        VIS + "status = 'active'",
        VIS + "status IN ('active','closed')",
    ),
    (
        "builds",
        "builds_check1",
        VIS + "status = 'planned'",
        VIS + "status IN ('planned','started','completed','cancelled')",
    ),
    (
        "quality_issue_versions",
        "quality_issue_versions_operation_check",
        f"operation IN {QUALITY_OPERATIONS!r}",
        f"operation IN {(*QUALITY_OPERATIONS, 'quality.issue.from_feedback')!r}",
    ),
]
for table, name, tail in (
    (
        "knowledge_rule_versions",
        "knowledge_rule_fixed_scope",
        "candidate_revision>0 AND nature IN ('real','synthetic') AND (valid_until IS NULL OR valid_from<valid_until)",
    ),
    ("knowledge_rule_currents", "knowledge_rule_current_scope", "revision>0"),
    (
        "knowledge_applicability_assessments",
        "knowledge_assessment_fixed_scope",
        "candidate_revision>0 AND jsonb_typeof(body)='object' AND body_sha256 ~ '^[a-f0-9]{64}$'",
    ),
):
    CONSTRAINTS.append(
        (
            table,
            name,
            "product_id IS NOT NULL AND project_id IS NOT NULL AND " + tail,
            "product_id IS NOT NULL AND " + tail,
        )
    )
T2 = PREVIOUS_T2 + (
    "professional.grant.record",
    "professional.grant.revoke",
    "work.stage.risk.cosign",
)


def _deadline(ops):
    return "expires_at IS NOT NULL OR operation IN (" + ",".join(map(repr, ops)) + ")"


CONSTRAINTS.append(
    (
        "confirmations",
        "ck_confirmations_decision_deadline",
        _deadline(T2),
        _deadline(T2 + ("project.owner.transfer", "project.close")),
    )
)

RESPONSE = "assert_field_response(uuid,uuid)"
BEFORE_RESULT = "fixed_result.value->>'project_id' IS DISTINCT FROM v.project_id::text"
AFTER_RESULT = """(fixed_result.value->>'project_id' IS DISTINCT FROM v.project_id::text AND NOT EXISTS(
 SELECT FROM public.projects h WHERE h.tenant_id=t AND h.category_id=v.category_id AND h.product_id=v.product_id
 AND h.id::text=fixed_result.value->>'project_id' AND h.trigger_type='sustaining'
 AND (v.project_id IS NULL OR EXISTS(SELECT FROM public.projects origin WHERE origin.id=v.project_id AND origin.status='closed'))))"""
CHANGES += (
    (
        RESPONSE,
        "IF v.project_id IS NULL OR jsonb_array_length",
        "IF v.product_id IS NULL OR jsonb_array_length",
    ),
    (RESPONSE, BEFORE_RESULT, AFTER_RESULT),
    (
        RESPONSE,
        "p.id=v.project_id AND p.visibility='category'",
        "p.id::text=selected_result->>'project_id' AND p.visibility='category'",
    ),
)


def _install(up):
    for table, name, before, after in CONSTRAINTS:
        op.drop_constraint(name, table)
        op.create_check_constraint(name, table, after if up else before)
    for signature, before, after in CHANGES if up else reversed(CHANGES):
        _function(signature, before if up else after, after if up else before)


# These are identities and watermarks only. The command reads titles through ordinary RLS.
# The deferred comparison also covers non-visible rows, so incomplete reviews cannot close.
OPEN_ITEMS = """
 SELECT 'task', task_id, revision FROM work_task_currents WHERE project_id=p AND state NOT IN ('completed','cancelled')
 UNION ALL SELECT 'wait', wait_id, revision FROM external_wait_currents WHERE project_id=p AND state='open'
 UNION ALL SELECT 'quality_issue', q.issue_id,q.revision FROM quality_current_issues c
 JOIN quality_issue_versions q ON q.id=c.issue_version_id WHERE q.project_id=p AND q.status<>'closed' AND q.issue_snapshot->>'merged_into' IS NULL
 UNION ALL SELECT 'capa',(q.issue_snapshot#>>'{capa,id}')::uuid,q.revision FROM quality_current_issues c
 JOIN quality_issue_versions q ON q.id=c.issue_version_id WHERE q.project_id=p AND q.status<>'closed'
 AND q.issue_snapshot->>'merged_into' IS NULL AND q.issue_snapshot#>>'{capa,id}' IS NOT NULL
 UNION ALL SELECT 'ecn',v.change_id,v.revision FROM change_request_currents c
 JOIN change_request_versions v ON v.id=c.version_id WHERE v.project_id=p AND v.status NOT IN ('closed','withdrawn','voided')
 UNION ALL SELECT 'issue', x.id,1+(SELECT count(*)::int FROM project_tracking_entries e WHERE e.project_id=p AND coalesce(e.issue_id,e.open_item_id)=x.id)
 FROM (SELECT id FROM project_tracking_entries WHERE project_id=p AND kind='issue'
       UNION ALL SELECT id FROM project_open_items WHERE project_id=p AND kind='risk') x
 WHERE coalesce((SELECT e.kind FROM project_tracking_entries e WHERE e.project_id=p
 AND coalesce(e.issue_id,e.open_item_id)=x.id AND e.kind IN ('close','reopen') ORDER BY e.created_at DESC,e.id DESC LIMIT 1),'issue')<>'close'
"""
TRANSITION_GUARD = """
CREATE FUNCTION require_project_lifecycle() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE r action_receipts; op text; item jsonb;
BEGIN
 op := CASE WHEN OLD.owner_id IS DISTINCT FROM NEW.owner_id THEN 'project.owner.transfer' ELSE 'project.close' END;
 SELECT a.* INTO r FROM action_receipts a
 JOIN confirmations c ON c.tenant_id=a.tenant_id AND c.id=a.confirmation_id
 JOIN principals signer ON signer.tenant_id=a.tenant_id AND signer.id=a.actor_id
 WHERE a.tenant_id=NEW.tenant_id AND a.category_id=NEW.category_id AND a.product_id=NEW.product_id
  AND a.subject_id=NEW.id AND a.subject_revision=NEW.revision AND a.subject_type='project'
  AND a.operation=op AND a.actor_id=OLD.owner_id AND a.requester_id=a.actor_id AND a.actor_id=scope_actor()
  AND a.agent_run_id IS NULL AND a.run_id IS NULL AND c.consumed AND c.operation=op AND c.actor_id=a.actor_id
  AND signer.active AND signer.kind='human' AND a.xmin=pg_current_xact_id()::text::xid;
 IF r.id IS NULL OR OLD.status<>'active' OR NEW.revision<>OLD.revision+1 OR length(btrim(r.result->>'reason'))=0 THEN
  RAISE EXCEPTION 'Project change requires current named receipt and revision' USING ERRCODE='23514'; END IF;
 IF op='project.owner.transfer' THEN
  IF NEW.status<>OLD.status OR r.result->>'previous_owner_id' IS DISTINCT FROM OLD.owner_id::text
    OR r.result->>'owner_id' IS DISTINCT FROM NEW.owner_id::text OR NOT EXISTS(
     SELECT FROM principals h JOIN grants g ON g.tenant_id=h.tenant_id AND g.principal_id=h.id
     WHERE h.tenant_id=NEW.tenant_id AND h.id=NEW.owner_id AND h.active AND h.kind='human'
      AND g.category_id=NEW.category_id AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>now()))
  THEN RAISE EXCEPTION 'New owner must be a named active writer' USING ERRCODE='23514'; END IF;
 ELSE
  IF NEW.status<>'closed' OR OLD.trigger_type='sustaining' OR NOT EXISTS(SELECT FROM projects h WHERE
    h.tenant_id=NEW.tenant_id AND h.category_id=NEW.category_id AND h.product_id=NEW.product_id
    AND h.trigger_type='sustaining' AND h.id::text=r.result->>'sustaining_project_id') OR
    EXISTS(SELECT kind,id,revision FROM project_open_close_items(NEW.id)
     EXCEPT SELECT x.kind,x.id,x.revision FROM jsonb_to_recordset(r.result->'dispositions') x(kind text,id uuid,revision int))
    OR jsonb_array_length(r.result->'dispositions')<>(SELECT count(*) FROM project_open_close_items(NEW.id)) THEN
   RAISE EXCEPTION 'Project closure requires all open work to be dispositioned' USING ERRCODE='23514'; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(r.result->'dispositions') LOOP
   IF NOT coalesce(item->>'action' IN ('sustaining','cancel','follow_up')
     AND (item->>'action'<>'cancel' OR length(btrim(coalesce(item->>'reason','')))>0),false)
   OR (item->>'action'='follow_up' AND NOT EXISTS(SELECT FROM grants g JOIN principals h ON h.tenant_id=g.tenant_id AND h.id=g.principal_id
    WHERE g.tenant_id=NEW.tenant_id AND g.category_id=NEW.category_id AND h.id::text=item->>'follow_up_owner_id'
    AND h.active AND h.kind='human' AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>now())))
   THEN RAISE EXCEPTION 'Invalid project close disposition' USING ERRCODE='23514'; END IF;
  END LOOP;
 END IF;
 RETURN NULL;
END $$;
"""
# Existing native versions keep their foreign keys to the original evidence. Only dispositions
# carrying that exact identity can continue to append versions once the project closes.
FENCE = """
CREATE FUNCTION project_closed_work_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE p projects; identity uuid; data jsonb; d jsonb; parent_capa jsonb;
BEGIN
 SELECT * INTO p FROM projects WHERE id=NEW.project_id FOR SHARE;
 IF p.status IS DISTINCT FROM 'closed' THEN RETURN NEW; END IF;
 data := to_jsonb(NEW);
 identity := CASE WHEN TG_TABLE_NAME='project_tracking_entries' THEN coalesce((data->>'issue_id')::uuid,(data->>'open_item_id')::uuid,NEW.id)
             ELSE (data->>TG_ARGV[1])::uuid END;
 SELECT x INTO d FROM action_receipts r, LATERAL jsonb_array_elements(r.result->'dispositions') x
 WHERE r.tenant_id=p.tenant_id AND r.subject_id=p.id AND r.operation='project.close'
 AND x->>'kind'=TG_ARGV[0] AND x->>'id'=identity::text;
 IF d IS NULL OR d->>'action'='cancel' THEN
  RAISE EXCEPTION 'Closed project: use its sustaining container for new work' USING ERRCODE='23514'; END IF;
 IF TG_TABLE_NAME='quality_issue_versions' AND data->>'previous_issue_version_id' IS NOT NULL THEN
  SELECT q.issue_snapshot->'capa' INTO parent_capa FROM quality_issue_versions q
   WHERE q.tenant_id=p.tenant_id AND q.id=(data->>'previous_issue_version_id')::uuid;
  IF parent_capa->>'id' IS NOT NULL AND (data#>'{issue_snapshot,capa}') IS DISTINCT FROM parent_capa
   AND EXISTS(SELECT FROM action_receipts r, LATERAL jsonb_array_elements(r.result->'dispositions') x
    WHERE r.tenant_id=p.tenant_id AND r.subject_id=p.id AND r.operation='project.close'
    AND x->>'kind'='capa' AND x->>'id'=parent_capa->>'id' AND x->>'action'='cancel')
   THEN RAISE EXCEPTION 'Cancelled CAPA cannot be advanced' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
"""
FENCED = (
    ("work_task_versions", "task", "task_id"),
    ("external_wait_versions", "wait", "wait_id"),
    ("change_request_versions", "ecn", "change_id"),
    ("quality_issue_versions", "quality_issue", "issue_id"),
    ("project_tracking_entries", "issue", "id"),
)


FENCED += tuple(
    (table, "ecn", "change_id")
    for table in (
        "change_graph_captures",
        "controlled_change_selection_facts",
        "change_order_records",
        "change_approval_records",
        "change_implementation_captures",
        "change_implementation_records",
        "change_completion_records",
    )
)
FENCED += tuple(
    (table, "capa", "capa_id")
    for table in (
        "capa_verification_rule_facts",
        "capa_observation_facts",
        "capa_named_verification_reviews",
        "capa_remediation_links",
        "capa_verification_evidence",
    )
)


WORK_TABLES = (
    "work_task_versions",
    "work_task_currents",
    "external_wait_versions",
    "external_wait_currents",
)
HISTORY = """
CREATE FUNCTION project_was_transferred(t uuid,project uuid,previous_owner uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT t=nullif(current_setting('pdos.tenant_id',true),'')::uuid AND EXISTS(
 SELECT FROM action_receipts r WHERE r.tenant_id=t AND r.operation='project.owner.transfer'
 AND r.subject_id=project AND r.actor_id=previous_owner AND r.result->>'previous_owner_id'=previous_owner::text)
$$;"""
TASK_ATOM = "assert_work_task(uuid,uuid)"
WORK_ATOM = "assert_work_management_write(uuid,uuid,text)"
OWNER = "(SELECT project.owner_id FROM public.projects project WHERE project.tenant_id=t AND project.id=v.project_id)"
OLD_BINDING = "IF ROW(p.category_id,p.product_id,p.owner_id,p.visibility) IS DISTINCT FROM ROW(v.category_id,v.product_id,v.owner_id,v.visibility)"
NEW_BINDING = """IF ROW(p.category_id,p.product_id,p.visibility) IS DISTINCT FROM ROW(v.category_id,v.product_id,v.visibility)
  OR (p.owner_id<>v.owner_id AND (kind NOT IN ('work_task','external_wait') OR v.revision=1 OR NOT public.project_was_transferred(t,p.id,v.owner_id)))"""


def _pause_project_automation(up):
    for signature, predicate in (
        ("automation_service_start(uuid)", "p.product_id=product.id AND p.id=project_id"),
        ("project_status_cadence(uuid,uuid)", "p.tenant_id=t AND p.id=project"),
    ):
        active = predicate + " AND p.status='active'"
        _function(signature, predicate if up else active, active if up else predicate)


def _transferred_receipts(up):
    signature = "work_receipt_project_visible(uuid,uuid,uuid,text,uuid,integer,uuid,uuid)"
    before = "x.owner_id=project_owner"
    after = "(x.owner_id=project_owner OR public.project_was_transferred(t,x.id,project_owner))"
    _function(signature, before if up else after, after if up else before)


def _owner_guards(up):
    _transferred_receipts(up)
    for name, before, after, count in (
        (WORK_ATOM, OLD_BINDING, NEW_BINDING, 1),
        (TASK_ATOM, "v.actor_id=v.owner_id", "v.actor_id=" + OWNER, 3),
        (TASK_ATOM, "v.requester_id=v.owner_id", "v.requester_id=" + OWNER, 2),
    ):
        _function(name, before if up else after, after if up else before, count)
    for table in (*WORK_TABLES, "project_governance_events", "project_status_updates"):
        read = (
            f"category_access(tenant_id,category_id) AND EXISTS(SELECT FROM projects p WHERE p.id={table}.project_id "
            f"AND p.category_id={table}.category_id AND p.tenant_id={table}.tenant_id AND p.product_id={table}.product_id "
            f"AND p.visibility={table}.visibility AND project_was_transferred(p.tenant_id,p.id,{table}.owner_id))"
        )
        write = f"category_access(tenant_id,category_id,true) AND ({read})"
        commands = {"read": f"FOR SELECT TO pdos_next_app USING ({read})"}
        if table in WORK_TABLES:
            commands["write"] = f"FOR INSERT TO pdos_next_app WITH CHECK ({write})"
            if table.endswith("currents"):
                commands["advance"] = (
                    f"FOR UPDATE TO pdos_next_app USING ({write}) WITH CHECK ({write})"
                )
        for key, clause in commands.items():
            op.execute(
                f"CREATE POLICY transferred_{key} ON {table} {clause}"
                if up
                else f"DROP POLICY transferred_{key} ON {table}"
            )


def _tracking_inventory_policy(up):
    if up:
        op.execute("""
            CREATE POLICY project_close_inventory ON project_tracking_entries
            FOR SELECT TO pdos_next_owner USING (
              tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
              AND EXISTS(SELECT FROM projects p WHERE p.tenant_id=project_tracking_entries.tenant_id
                AND p.category_id=project_tracking_entries.category_id AND p.id=project_tracking_entries.project_id
                AND p.owner_id=scope_actor() AND scope_actor()=scope_requester()))
        """)
    else:
        op.execute("DROP POLICY project_close_inventory ON project_tracking_entries")


def _named_receipt_policy(up):
    if up:
        op.execute("""
            CREATE POLICY project_named_receipt ON action_receipts FOR SELECT TO pdos_next_app
            USING(subject_type='project' AND actor_id=requester_id AND run_id IS NULL
             AND agent_run_id IS NULL AND confirmation_id IS NOT NULL
             AND ((operation='project.owner.transfer' AND result->>'owner_id'=scope_requester()::text)
              OR (operation='project.close' AND result->'dispositions' @>
               jsonb_build_array(jsonb_build_object('action','follow_up','follow_up_owner_id',scope_requester()::text))))
             AND EXISTS(SELECT FROM projects p WHERE p.tenant_id=action_receipts.tenant_id
              AND p.category_id=action_receipts.category_id AND p.product_id=action_receipts.product_id
              AND p.id=action_receipts.subject_id))
        """)
    else:
        op.execute("DROP POLICY project_named_receipt ON action_receipts")


def upgrade():
    ordinary_owner()
    _named_receipt_policy(True)
    _tracking_inventory_policy(True)
    op.execute(HISTORY)
    op.execute(HANDOVER)
    op.execute(
        "REVOKE ALL ON FUNCTION project_was_transferred(uuid,uuid,uuid) FROM PUBLIC; GRANT EXECUTE ON FUNCTION project_was_transferred(uuid,uuid,uuid) TO pdos_next_app"
    )
    _pause_project_automation(True)
    _owner_guards(True)
    _install(True)
    op.execute(
        "CREATE UNIQUE INDEX project_sustaining_per_model ON projects(tenant_id, product_id) WHERE trigger_type='sustaining'"
    )
    op.execute(
        "CREATE FUNCTION project_open_close_items(p uuid) RETURNS TABLE(kind text,id uuid,revision integer) LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$"
        + OPEN_ITEMS
        + "$$"
    )
    op.execute(TRANSITION_GUARD)
    op.execute(
        "CREATE CONSTRAINT TRIGGER project_lifecycle AFTER UPDATE ON projects DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN(OLD.owner_id IS DISTINCT FROM NEW.owner_id OR OLD.status IS DISTINCT FROM NEW.status) EXECUTE FUNCTION require_project_lifecycle()"
    )
    op.execute(FENCE)
    for table, kind, key in FENCED:
        op.execute(
            f"CREATE TRIGGER project_close_work BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION project_closed_work_guard('{kind}','{key}')"
        )
    op.execute(
        "REVOKE ALL ON FUNCTION project_open_close_items(uuid),require_project_lifecycle(),project_closed_work_guard() FROM PUBLIC,pdos_agent,pdos_next_app"
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _named_receipt_policy(False)
    for table, _, _ in FENCED:
        op.execute(f"DROP TRIGGER project_close_work ON {table}")
    op.execute("DROP TRIGGER project_lifecycle ON projects")
    op.execute(
        "DROP FUNCTION project_closed_work_guard(),require_project_lifecycle(),project_open_close_items(uuid)"
    )
    op.execute("DROP INDEX project_sustaining_per_model")
    _tracking_inventory_policy(False)
    _install(False)
    _pause_project_automation(False)
    _owner_guards(False)
    op.execute("DROP FUNCTION transfer_project_team_owner(uuid,uuid,integer,uuid)")
    op.execute("DROP FUNCTION project_was_transferred(uuid,uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
