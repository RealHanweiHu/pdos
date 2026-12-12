"""P278. Named terminal dispositions, condition resolution and check-specific peer signatures."""

# ruff: noqa: E501 -- reversible replacements match the installed SQL verbatim.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0987_owner_task_relief import _replace_fn
from migrations.versions.s0_1014_project_close import T2, _deadline
from migrations.versions.s0_1018_change_signed_decisions import DISPOSITIONS

revision = "s0_1019"
down_revision = "s0_1018"
branch_labels = depends_on = None

# s0_1018 added its two named change dispositions to the same constraint first.
PREVIOUS_T2 = T2 + ("project.owner.transfer", "project.close", *DISPOSITIONS)
NEW_T2 = ("quality.issue.close_no_action", "release.lifecycle.record", "work.stage.condition.resolve")

OWNER = """AND NOT EXISTS(SELECT 1 FROM projects WHERE tenant_id=NEW.tenant_id AND id=NEW.project_id AND owner_id=NEW.actor_id)"""
AUTHORIZED = """AND NOT CASE WHEN NEW.target_kind IN ('release_decision','manufacturing_publication') THEN EXISTS (
        SELECT 1 FROM public.professional_scope_current cur JOIN public.professional_scope_facts f
          ON f.tenant_id=cur.tenant_id AND f.product_id=cur.product_id AND f.project_id=cur.project_id
          AND f.subject_id=cur.subject_id AND f.id=cur.fact_id AND f.revision=cur.fact_revision
        JOIN confirmations c ON c.tenant_id=NEW.tenant_id AND c.id=r.confirmation_id
        JOIN LATERAL jsonb_array_elements(c.snapshot#>'{authority,fact_refs}') ref
          ON f.id::text=ref->>'id' AND f.fact_sha256=ref->>'fact_sha256' AND cur.epoch::text=ref->>'epoch'
        WHERE c.snapshot#>>'{authority,subject_id}'=NEW.actor_id::text
          AND c.snapshot#>>'{authority,operation}'=target.body->>'operation'
          AND c.snapshot#>>'{authority,purpose}'=target.body->>'purpose'
          AND c.snapshot#>'{authority,authorized}'='true'::jsonb
          AND cur.tenant_id=NEW.tenant_id AND cur.category_id=NEW.category_id
          AND cur.project_id=NEW.project_id AND cur.product_id=NEW.product_id AND cur.subject_id=NEW.actor_id
          AND f.role=coalesce(target.body->>'discipline','manufacturing')
          AND f.operations ? (target.body->>'operation')
          AND public.professional_purpose_matches(target.body->>'purpose',f.purposes,f.issuer_key,f.id::text)
          AND f.state='active' AND f.valid_from<=statement_timestamp() AND statement_timestamp()<f.valid_until
        HAVING count(*) FILTER (WHERE f.kind='duty')>0 AND count(*) FILTER (WHERE f.kind='qualification')>0)
      ELSE EXISTS(SELECT 1 FROM projects WHERE tenant_id=NEW.tenant_id AND id=NEW.project_id AND owner_id=NEW.actor_id) END"""

OLD_RESOLUTION = """                IF redline_flag AND (
                    act = 'waive'
                    OR (act = 'close' AND res -> 'satisfied' IS DISTINCT FROM 'true'::jsonb)
                ) THEN
                    RAISE EXCEPTION 'A red-line stage condition cannot be waived or closed while unsatisfied'
                        USING ERRCODE='23514';
                END IF;
            END IF;"""
RESOLUTION = """            END IF;

            IF NOT EXISTS (SELECT FROM confirmations c JOIN projects p ON p.id=NEW.project_id AND p.tenant_id=c.tenant_id
                WHERE c.tenant_id=NEW.tenant_id AND c.id=NEW.confirmation_id AND c.actor_id=p.owner_id
                AND c.actor_id=NEW.actor_id AND c.operation=NEW.operation AND c.consumed
                AND c.snapshot->'condition_resolution'=res)
            OR res#>>'{checked,key}' IS DISTINCT FROM cond_key
            OR res#>>'{checked,state}' IS DISTINCT FROM res->>'previous_state'
            OR NOT EXISTS (
                SELECT FROM project_governance_events prev,
                    LATERAL jsonb_array_elements(CASE WHEN cond_key LIKE 'condition:%' THEN prev.body->'conditions'
                                                     ELSE prev.body->'follow_ups' END) prior
                WHERE prev.id=NEW.previous_id AND prev.project_id=NEW.project_id AND prev.tenant_id=NEW.tenant_id
                  AND NOT (prior ? 'resolution') AND prior-'next_stage_id'=entry-ARRAY['resolution','next_stage_id'])
            OR (act='close' AND NOT (
                (res->'satisfied' IS NOT DISTINCT FROM 'true'::jsonb
                 AND coalesce(res->>'previous_state' IN ('READY','READY_WITH_CONDITIONS'),false)
                 AND (cond_key LIKE 'condition:%' OR EXISTS (SELECT FROM work_task_currents t
                    WHERE t.tenant_id=NEW.tenant_id AND t.project_id=NEW.project_id
                    AND t.task_id::text=item_id AND t.state='completed')))
                OR (cond_key LIKE 'follow_up:%' AND EXISTS (SELECT FROM work_task_currents t
                    WHERE t.tenant_id=NEW.tenant_id AND t.project_id=NEW.project_id
                    AND t.task_id::text=item_id AND t.state='cancelled'))))
            OR (act='waive' AND (
                cond_key NOT LIKE 'condition:%' OR coalesce(redline_flag,false)
                OR origin_key IN ('baseline','release_package','configuration_recheck')
                OR NOT coalesce(res->>'previous_state' IN ('READY','UNKNOWN','READY_WITH_CONDITIONS'),false)
                OR EXISTS (SELECT FROM projects p WHERE p.id=NEW.project_id AND p.framework_id IS NOT NULL
                    AND NOT EXISTS (SELECT FROM npi_framework_revisions f,
                        LATERAL jsonb_array_elements(f.document->'outcomes') o
                        WHERE f.id=p.framework_id AND f.tenant_id=p.tenant_id AND o->>'key'=origin_key
                        AND jsonb_typeof(o->'when_any')='array' AND jsonb_array_length(o->'when_any')>0))
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(NEW.body->'stages') st,
                    LATERAL jsonb_array_elements(st->'outcomes') o
                    WHERE st->>'id'=entry->>'source_stage_id' AND NOT coalesce((st->'rules') ? origin_key,false)
                      AND o->>'key'=origin_key
                    AND jsonb_typeof(o->'when_any')='array' AND jsonb_array_length(o->'when_any')>0)))
            THEN RAISE EXCEPTION 'Condition requires satisfied evidence, a cancelled task, or a waivable non-redline outcome; otherwise submit a new stage decision'
                USING ERRCODE='23514'; END IF;"""

OLD_RISK = """  IF gate_check->>'state'='BLOCKED' OR (gate_check->>'state'='UNKNOWN' AND (
    key IN ('eol_test_capability','first_production_release')
    OR gate_check#>>'{ref,redline}'='true'
    OR EXISTS (SELECT FROM jsonb_array_elements(NEW.body->'stages') st,
       LATERAL jsonb_array_elements(st->'outcomes') o WHERE o->>'key'=key AND o->>'redline'='true')
    OR EXISTS (SELECT FROM npi_framework_revisions f, LATERAL jsonb_array_elements(f.document->'outcomes') o
      WHERE f.tenant_id=p.tenant_id AND f.id=p.framework_id AND o->>'redline'='true'
      AND o->>'key'=COALESCE(gate_check#>>'{ref,check_key}', key))
  )) THEN"""
RISK = """  origin_key := COALESCE(gate_check#>>'{ref,check_key}',key);
  redline := origin_key IN ('eol_test_capability','first_production_release')
    OR COALESCE(gate_check#>>'{ref,redline}'='true',false)
    OR EXISTS (SELECT FROM jsonb_array_elements(NEW.body->'stages') st,
       LATERAL jsonb_array_elements(st->'outcomes') o WHERE o->>'key'=origin_key AND o->>'redline'='true')
    OR EXISTS (SELECT FROM npi_framework_revisions f, LATERAL jsonb_array_elements(f.document->'outcomes') o
      WHERE f.tenant_id=p.tenant_id AND f.id=p.framework_id AND o->>'key'=origin_key AND o->>'redline'='true');
  IF gate_check->>'state'='BLOCKED' OR (gate_check->>'state'='UNKNOWN' AND redline) THEN"""

OLD_PIN = """AND signed.review->>'check_key'=key AND signed.review->>'review_id'=NEW.review#>>'{submitted_review,id}'
         AND signed.review->>'gate_digest'=NEW.review->>'risk_basis_digest'"""
PIN = """AND signed.review->>'review_id'=NEW.review#>>'{submitted_review,id}'
         AND signed.review->>'reason'=risk#>>'{cosignature,reason}'
         AND ((signed.review->'checks'->key->'basis'=gate_check-ARRAY['bindable','suggestion']
               AND signed.review->'checks'->key->>'digest'=risk#>>'{cosignature,check_digest}')
           OR (NOT (signed.review ? 'checks') AND signed.review->>'check_key'=key
               AND signed.review->>'gate_digest'=NEW.review->>'risk_basis_digest'))"""

CHANGES = (
    ("assert_release_disposition()", OWNER, AUTHORIZED),
    ("assert_release_disposition()", "AND c.consumed AND c.operation=r.operation", "AND c.consumed AND c.expires_at IS NULL AND c.operation=r.operation"),
    ("assert_release_disposition()", "target audience and signer or project owner", "target audience and authorized signer"),
    ("require_quality_change_atom()", "AND c.actor_id=NEW.writer_id AND c.consumed)", "AND c.actor_id=NEW.writer_id AND c.consumed AND (NEW.operation<>'quality.issue.close_no_action' OR c.expires_at IS NULL))"),
    ("require_named_condition_resolution()", OLD_RESOLUTION, RESOLUTION),
    ("require_stage_gate_risk()", "risk jsonb; key text;", "risk jsonb; key text; origin_key text; redline boolean;"),
    ("require_stage_gate_risk()", OLD_RISK, RISK),
    ("require_stage_gate_risk()", "OR (EXISTS (SELECT 1 FROM project_members", """OR (redline OR (gate_check->>'state'='BLOCKED' AND origin_key IN (
           'release_package','engineering','manufacturing','test_run','review_metrics',
           'performance_report','reliability_report','software_test_report')))
       AND (EXISTS (SELECT 1 FROM project_members"""),
    ("require_stage_gate_risk()", OLD_PIN, PIN),
)


def _set_deadline(operations):
    name = "ck_confirmations_decision_deadline"
    op.drop_constraint(name, "confirmations")
    op.create_check_constraint(name, "confirmations", _deadline(operations))


def upgrade():
    ordinary_owner()
    for signature, before, after in CHANGES:
        _replace_fn(signature, before, after)
    # Only the existing trigger can invoke this function. The authority views are owner-readable.
    op.execute("ALTER FUNCTION assert_release_disposition() SECURITY DEFINER")
    _set_deadline(PREVIOUS_T2 + NEW_T2)
    op.execute("RESET ROLE")


def downgrade():
    ordinary_owner()
    _set_deadline(PREVIOUS_T2)
    op.execute("ALTER FUNCTION assert_release_disposition() SECURITY INVOKER")
    for signature, before, after in reversed(CHANGES):
        _replace_fn(signature, after, before)
    op.execute("RESET ROLE")

