"""Named disposition and recovery of immutable change versions (P277 D961a)."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1011"
down_revision = "s0_1010"
branch_labels = depends_on = None

OPERATIONS = (
    "change.request.withdraw",
    "change.order.void",
    "change.order.reassess",
    "change.verification.retry",
    "change.order.rescope",
    "change.order.renew",
)
EVENTS = (
    "change.request_withdrawn",
    "change.order_voided",
    "change.impact_reopened",
    "change.verification_reopened",
    "change.order_rescoped",
    "change.order_renewal_requested",
)
FORMAL = (
    "change.order.prepare",
    "change.order.approve",
    "change.implementation.record",
    "change.effectivity.record",
    "change.verification.record",
    "change.close",
)
STATES = ("draft", "analysis", "review", "approved", "implementing", "verifying", "closed")
EVENT_FUNCTION = "public.assert_quality_change_receipt(uuid,uuid,uuid,integer,text,text,uuid,text)"
EVENT_MARK = "WHEN 'change.request.create' THEN 'change.requested'"
EVENT_CASES = EVENT_MARK + "".join(
    f"\n    WHEN '{operation}' THEN '{event}'"
    for operation, event in zip(OPERATIONS, EVENTS, strict=True)
)
DEFINITION = "public.definition_change_project(uuid,uuid,uuid,uuid)"
ACTIVE = "v.status<>'closed'"
OPEN = "v.status NOT IN ('closed','withdrawn','voided')"
DEFINITION_ORDER = "public.definition_change_order(uuid,uuid,uuid,uuid,uuid,integer)"
SPEC_INTENT = "WHERE item #>> '{intent,kind}'='new_definition_revision'"
ACTIVE_SPEC_INTENT = (
    SPEC_INTENT
    + """
     AND NOT coalesce((v.request_snapshot#>'{orders,-1,excluded_units}'->(item->>'id'))
       ? ('object:spec:' || base::text || ':' || base_rev::text || ':'),false)"""
)


def values(items):
    return "(" + ",".join(f"'{v}'" for v in items) + ")"


def constraints(adding):
    states = STATES + (("withdrawn", "voided") if adding else ())
    formal = FORMAL + (OPERATIONS if adding else ())
    expressions = {
        "check": f"visibility IN ('private','category','audience') AND status IN {values(states)}",
        "operation_check": "operation IN "
        + values(("change.request.create", "change.impact.compute", *formal)),
        "check3": f"operation IN {values(formal)} OR "
        "COALESCE(request_snapshot->'orders'='[]'::jsonb,false)",
    }
    for suffix, expression in expressions.items():
        name = "change_request_versions_" + suffix
        op.execute(
            f"ALTER TABLE change_request_versions DROP CONSTRAINT {name}, "
            f"ADD CONSTRAINT {name} CHECK ({expression})"
        )


# Preview and the deferred write guard use the same deterministic transition.
# Only successive versions change; previous decisions retain their original signed content.
TRANSITION = """
CREATE FUNCTION change_lifecycle_transition(
 prior jsonb, operation text, material jsonb, reviewed_at timestamptz, policy_until timestamptz)
RETURNS jsonb LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public AS $$
DECLARE
 state text := prior->>'status';
 orders jsonb := prior->'orders';
 ord jsonb := orders->-1;
 item jsonb;
 removed jsonb := material->'exclude_units';
 excluded jsonb := coalesce(ord->'excluded_units','{}'::jsonb);
 item_key text := material->>'item_id';
 remaining integer;
 adopted integer;
BEGIN
 IF state IN ('closed','withdrawn','voided') THEN
     RETURN '{"error":"INVALID_STATE"}'; END IF;
 IF operation IN ('change.request.withdraw','change.order.void') AND
   EXISTS(SELECT FROM jsonb_array_elements(prior->'renewals') r WHERE r->'had_effectivity'='true')
 THEN RETURN '{"error":"EFFECTIVITY_RECORDED"}'; END IF;
 IF operation IN ('change.request.withdraw','change.order.void','change.order.reassess') AND
   EXISTS(SELECT FROM jsonb_array_elements(orders) o
          WHERE jsonb_array_length(o->'effectivity')>0)
 THEN RETURN '{"error":"EFFECTIVITY_RECORDED"}'; END IF;
 CASE operation
 WHEN 'change.request.withdraw' THEN
   IF ord IS NOT NULL OR state NOT IN ('draft','analysis') THEN
     RETURN '{"error":"INVALID_STATE"}'; END IF;
   RETURN prior || '{"status":"withdrawn"}';
 WHEN 'change.order.void' THEN
   IF ord IS NULL THEN
     RETURN '{"error":"INVALID_STATE"}'; END IF;
   RETURN prior || '{"status":"voided"}';
 WHEN 'change.order.reassess' THEN
   IF ord IS NULL OR state NOT IN ('review','approved') OR
      jsonb_array_length(ord->'implementations')>0 THEN
     RETURN '{"error":"INVALID_STATE"}'; END IF;
   RETURN prior || '{"status":"draft","orders":[],"assessments":[],
                      "needs_recheck":false,"recheck_reasons":[]}';
 WHEN 'change.order.renew' THEN
   IF ord IS NULL OR NOT (coalesce(policy_until<=reviewed_at,false)
     OR coalesce((ord#>>'{plan,expires_at}')::timestamptz<=reviewed_at,false)
     OR EXISTS (SELECT FROM jsonb_array_elements(ord->'approvals') a
                WHERE (a->>'expires_at')::timestamptz<=reviewed_at))
   THEN RETURN '{"error":"RENEWAL_NOT_DUE"}'; END IF;
   RETURN prior || '{"status":"draft","orders":[],"assessments":[],
                      "needs_recheck":false,"recheck_reasons":[]}' ||
    jsonb_build_object('renewals',coalesce(prior->'renewals','[]') ||
        jsonb_build_object('previous_revision',prior->'revision','order_id',ord->'id',
          'had_effectivity',EXISTS(SELECT FROM jsonb_array_elements(orders) o
                                    WHERE jsonb_array_length(o->'effectivity')>0)));
 WHEN 'change.verification.retry' THEN
   IF state<>'verifying' OR ord#>>'{verifications,-1,fact,result}' IS DISTINCT FROM 'fail'
   THEN
     RETURN '{"error":"INVALID_STATE"}'; END IF;
   RETURN jsonb_set(prior,'{orders,-1,verifications}','[]');
 WHEN 'change.order.rescope' THEN
   IF state NOT IN ('approved','implementing') OR ord IS NULL THEN
     RETURN '{"error":"INVALID_STATE"}'; END IF;
   SELECT v INTO item FROM jsonb_array_elements(ord#>'{plan,items}') v WHERE v->>'id'=item_key;
   IF item IS NULL OR jsonb_typeof(removed) IS DISTINCT FROM 'array'
     OR jsonb_array_length(removed)=0
     OR NOT (item#>'{selection,units}' @> removed)
     OR EXISTS (SELECT FROM jsonb_array_elements_text(removed) u GROUP BY u HAVING count(*)>1)
     OR EXISTS (SELECT FROM jsonb_array_elements_text(removed) u WHERE (excluded->item_key) ? u)
     OR EXISTS (SELECT FROM jsonb_array_elements(ord->'effectivity') f
       WHERE f->>'item_id'=item_key AND (f->'covered_units'='[]'::jsonb OR EXISTS(
         SELECT FROM jsonb_array_elements_text(removed) u WHERE f->'covered_units' ? u)))
   THEN RETURN '{"error":"INVALID_EFFECTIVITY_SCOPE"}'; END IF;
   excluded := excluded ||
     jsonb_build_object(item_key,coalesce(excluded->item_key,'[]') || removed);
   WITH live_receipts AS (
     SELECT f FROM jsonb_array_elements(ord->'effectivity') f
     WHERE NOT EXISTS (SELECT FROM jsonb_array_elements(ord->'effectivity') newer
                       WHERE newer->>'reconciles_id'=f->>'id')
   ), units AS (
     SELECT i->>'id' AS item_id,unit
     FROM jsonb_array_elements(ord#>'{plan,items}') i,
          jsonb_array_elements_text(i#>'{selection,units}') unit
     WHERE NOT coalesce((excluded->(i->>'id')) ? unit,false)
   )
   SELECT count(*),count(*) FILTER (WHERE NOT EXISTS (
     SELECT FROM live_receipts WHERE f->>'item_id'=units.item_id AND f->>'stage'='effective'
       AND f->>'outcome'='unknown' AND f->'covered_units'='[]'::jsonb)
     AND 'succeeded'=(SELECT f->>'outcome' FROM live_receipts WHERE f->>'item_id'=units.item_id
       AND f->>'stage'='effective' AND f->'covered_units' ? unit
       ORDER BY (f->>'received_at')::timestamptz DESC,(f->>'occurred_at')::timestamptz DESC,
                f->>'id' DESC LIMIT 1)) INTO remaining,adopted FROM units;
   IF remaining=0 THEN RETURN '{"error":"INVALID_EFFECTIVITY_SCOPE"}'; END IF;
   RETURN jsonb_set(prior,'{orders,-1,excluded_units}',excluded) ||
     jsonb_build_object('status',CASE WHEN remaining=adopted THEN 'verifying' ELSE state END);
 ELSE RETURN '{"error":"INVALID_OPERATION"}';
 END CASE;
END $$;
REVOKE ALL ON FUNCTION change_lifecycle_transition(jsonb,text,jsonb,timestamptz,timestamptz)
 FROM PUBLIC;
GRANT EXECUTE ON FUNCTION change_lifecycle_transition(jsonb,text,jsonb,timestamptz,timestamptz)
 TO pdos_next_app;
"""

GUARD = """
CREATE FUNCTION require_change_lifecycle() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,public AS $$
DECLARE
 prior change_request_versions;
 proof confirmations;
 receipt action_receipts;
 fact jsonb;
 excluded jsonb;
 history jsonb := NEW.request_snapshot->'history'->-1;
 material jsonb;
 expected jsonb;
BEGIN
 IF NEW.previous_version_id IS NULL THEN
   IF NEW.operation IN __OPERATIONS__ OR NEW.status IN ('withdrawn','voided')
      OR NEW.request_snapshot ? 'renewals' THEN
     RAISE EXCEPTION 'disposition requires an existing change' USING ERRCODE='23514'; END IF;
   RETURN NULL;
 END IF;
 SELECT * INTO STRICT prior FROM change_request_versions WHERE tenant_id=NEW.tenant_id
   AND id=NEW.previous_version_id;
 IF prior.status IN ('withdrawn','voided') THEN
   RAISE EXCEPTION 'terminal change' USING ERRCODE='23514'; END IF;
 IF NEW.operation NOT IN __OPERATIONS__ THEN
   IF NEW.status IN ('withdrawn','voided')
      OR (prior.request_snapshot->'renewals') IS DISTINCT FROM (NEW.request_snapshot->'renewals')
      OR (prior.request_snapshot#>>'{orders,-1,id}' = NEW.request_snapshot#>>'{orders,-1,id}'
          AND prior.request_snapshot#>'{orders,-1,excluded_units}' IS DISTINCT FROM
              NEW.request_snapshot#>'{orders,-1,excluded_units}')
   THEN RAISE EXCEPTION 'invalid change disposition' USING ERRCODE='23514'; END IF;
   IF NEW.operation='change.effectivity.record' THEN
     fact := NEW.request_snapshot#>'{orders,-1,effectivity,-1}';
     excluded := prior.request_snapshot#>'{orders,-1,excluded_units}'->(fact->>'item_id');
     IF (excluded IS NOT NULL AND fact->'covered_units'='[]'::jsonb) OR
        EXISTS(SELECT FROM jsonb_array_elements_text(fact->'covered_units') u WHERE excluded ? u)
     THEN RAISE EXCEPTION 'excluded effectivity scope' USING ERRCODE='23514'; END IF;
   ELSIF NEW.operation='change.implementation.record' THEN
     fact := NEW.request_snapshot#>'{orders,-1,implementations,-1}';
     excluded := prior.request_snapshot#>'{orders,-1,excluded_units}'->(fact->>'item_id');
     IF EXISTS(SELECT FROM jsonb_array_elements(prior.request_snapshot#>'{orders,-1,plan,items}') i
       WHERE i->>'id'=fact->>'item_id' AND excluded @> (i#>'{selection,units}'))
     THEN RAISE EXCEPTION 'excluded implementation item' USING ERRCODE='23514'; END IF;
   END IF;
   RETURN NULL;
 END IF;
 SELECT * INTO STRICT receipt FROM action_receipts WHERE tenant_id=NEW.tenant_id AND
   product_id=NEW.product_id AND subject_id=NEW.id AND operation=NEW.operation;
 SELECT * INTO STRICT proof FROM confirmations WHERE id=receipt.confirmation_id AND
   tenant_id=NEW.tenant_id AND category_id=NEW.category_id AND product_id=NEW.product_id
   AND operation=NEW.operation AND actor_id=receipt.actor_id AND consumed
   AND xmin=pg_current_xact_id()::text::xid AND subject_id=NEW.product_id
   AND expires_at>NEW.created_at;
 material := proof.snapshot->'material';
 expected := change_lifecycle_transition(
   prior.request_snapshot,NEW.operation,material,NEW.created_at,
   (SELECT (o.policy_snapshot->>'valid_until')::timestamptz FROM change_order_records o
    WHERE NEW.operation='change.order.renew' AND o.tenant_id=NEW.tenant_id
      AND o.product_id=NEW.product_id
      AND o.project_id=NEW.project_id AND o.change_id=NEW.change_id
      AND o.order_id::text=prior.request_snapshot#>>'{orders,-1,id}'));
 IF receipt.actor_id IS DISTINCT FROM scope_actor()
    OR receipt.actor_id IS DISTINCT FROM scope_requester()
    OR receipt.command_id::text IS DISTINCT FROM proof.snapshot->>'command_id'
    OR receipt.run_id IS NOT NULL OR receipt.agent_run_id IS NOT NULL
    OR (NEW.category_id,NEW.product_id,NEW.project_id,NEW.change_id,NEW.owner_id,NEW.visibility)
       IS DISTINCT FROM
       (prior.category_id,prior.product_id,prior.project_id,prior.change_id,prior.owner_id,
        prior.visibility)
    OR (NEW.sources,NEW.required_source_read_set,NEW.source_basis) IS DISTINCT FROM
       (prior.sources,prior.required_source_read_set,prior.source_basis)
    OR NOT EXISTS (SELECT FROM principals p JOIN projects j ON j.tenant_id=p.tenant_id
      WHERE p.tenant_id=NEW.tenant_id AND p.id=receipt.actor_id AND p.active AND p.kind='human'
      AND j.product_id=NEW.product_id AND j.id=NEW.project_id AND j.status='active'
      AND p.id IN (prior.owner_id,j.owner_id))
    OR proof.snapshot->>'operation' IS DISTINCT FROM NEW.operation
    OR proof.snapshot->>'before' IS DISTINCT FROM prior.status
    OR proof.snapshot->>'after' IS DISTINCT FROM NEW.status
    OR proof.snapshot->>'previous_version_id' IS DISTINCT FROM prior.id::text
    OR material->>'change_id' IS DISTINCT FROM NEW.change_id::text
    OR material->>'expected_change_revision' IS DISTINCT FROM prior.revision::text
    OR material->>'visibility' IS DISTINCT FROM prior.visibility
    OR NOT coalesce(material->>'reason' ~ '[^[:space:]]',false)
    OR expected ? 'error'
    OR (expected - ARRAY['history','revision']) IS DISTINCT FROM
       (NEW.request_snapshot - ARRAY['history','revision'])
    OR NEW.request_snapshot->'history' IS DISTINCT FROM
       (prior.request_snapshot->'history' || jsonb_build_array(history))
    OR history->>'command_id' IS DISTINCT FROM receipt.command_id::text
    OR history->>'operation' IS DISTINCT FROM NEW.operation
    OR history->>'actor_id' IS DISTINCT FROM receipt.actor_id::text
    OR (history->>'at')::timestamptz IS DISTINCT FROM NEW.created_at
    OR history->>'from_state' IS DISTINCT FROM prior.status
    OR history->>'to_state' IS DISTINCT FROM NEW.status
    OR history->>'note' IS DISTINCT FROM material->>'reason'
 THEN RAISE EXCEPTION 'change lifecycle proof or transition mismatch' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION require_change_lifecycle() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER named_change_lifecycle AFTER INSERT ON change_request_versions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION require_change_lifecycle();
"""


def upgrade():
    ordinary_owner()
    constraints(True)
    _function(EVENT_FUNCTION, EVENT_MARK, EVENT_CASES)
    _function(DEFINITION, ACTIVE, OPEN)
    _function(DEFINITION_ORDER, SPEC_INTENT, ACTIVE_SPEC_INTENT)
    op.get_bind().exec_driver_sql(TRANSITION, execution_options={"no_parameters": True})
    op.execute(GUARD.replace("__OPERATIONS__", values(OPERATIONS)))
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP TRIGGER named_change_lifecycle ON change_request_versions")
    op.execute("DROP FUNCTION require_change_lifecycle()")
    op.execute(
        "DROP FUNCTION change_lifecycle_transition(jsonb,text,jsonb,timestamptz,timestamptz)"
    )
    _function(DEFINITION_ORDER, ACTIVE_SPEC_INTENT, SPEC_INTENT)
    _function(DEFINITION, OPEN, ACTIVE)
    _function(EVENT_FUNCTION, EVENT_CASES, EVENT_MARK)
    constraints(False)
    op.execute("SET LOCAL ROLE NONE")
