"""Named stage evidence, scoped risk cosignatures and assignee reminders (P277)."""
# ruff: noqa: E501 -- complete SQL trigger predicates.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0914_npi_automatic import ACTOR_AUTO
from migrations.versions.s0_1005_professional_grants import PREVIOUS_T2

revision = "s0_1010"
down_revision = "s0_1009"
branch_labels = depends_on = None

NOTIFY = "notification_emit(uuid,uuid,text,text,boolean,uuid,text,uuid,uuid,jsonb,integer)"
SKIP = "IF p_recipient=scope_actor() OR p_recipient=scope_requester() THEN RETURN NULL; END IF;"
REMIND = """IF (p_recipient=scope_actor() OR p_recipient=scope_requester())
 AND NOT (p_reason='stage.condition.assigned' AND p_category='assigned' AND writer.kind='human'
          AND p_kind='project' AND p_project=p_subject AND EXISTS (
           SELECT 1 FROM project_governance_events e
           CROSS JOIN LATERAL jsonb_array_elements(e.review->'conditions') c
           WHERE e.tenant_id=t AND e.project_id=p_project AND e.operation='work.stage.decide'
           AND e.actor_id=scope_actor() AND e.review->>'outcome'='approved'
           AND e.receipt_id::text=p_latest->>'receipt_id' AND c->>'owner_id'=p_recipient::text
           AND c->>'check_key'=p_latest->>'check_key'))
 THEN RETURN NULL; END IF;"""
PEER = """EXISTS (SELECT 1 FROM project_members m
    JOIN principals h ON h.tenant_id=m.tenant_id AND h.id=m.principal_id
    JOIN grants g ON g.tenant_id=h.tenant_id AND g.principal_id=h.id
    WHERE m.tenant_id=p.tenant_id AND m.project_id=p.id AND m.left_at IS NULL
    AND h.id<>p.owner_id AND h.kind='human' AND h.active
    AND g.category_id=p.category_id AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>now())
    AND notification_subject_open(p.tenant_id,h.id,'project',p.id,p.id)"""
COSIGN = f"""(NEW.operation='work.stage.risk.cosign' AND NEW.confirmation_id IS NOT NULL
    AND NEW.actor_id=scope_actor() AND scope_actor()=scope_requester()
    AND NEW.body IS NOT DISTINCT FROM previous.body
    AND NEW.review->>'review_id'=previous.body#>>'{{review,id}}'
    AND {PEER} AND h.id=NEW.actor_id))"""
ACTOR = f"({ACTOR_AUTO} AND NOT COALESCE({COSIGN},false))"
RULE = """
CREATE FUNCTION require_stage_gate_risk() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE p projects; gate_check jsonb; item jsonb; risk jsonb; key text;
BEGIN
 SELECT * INTO STRICT p FROM projects WHERE id=NEW.project_id AND tenant_id=NEW.tenant_id;
 FOR gate_check IN SELECT value FROM jsonb_array_elements(NEW.review#>'{gate,checks}') LOOP
  key := gate_check->>'key';
  IF gate_check->>'state'='BLOCKED' OR (gate_check->>'state'='UNKNOWN' AND (
    key IN ('eol_test_capability','first_production_release')
    OR gate_check#>>'{ref,redline}'='true'
    OR EXISTS (SELECT FROM jsonb_array_elements(NEW.body->'stages') st,
       LATERAL jsonb_array_elements(st->'outcomes') o WHERE o->>'key'=key AND o->>'redline'='true')
    OR EXISTS (SELECT FROM npi_framework_revisions f, LATERAL jsonb_array_elements(f.document->'outcomes') o
      WHERE f.tenant_id=p.tenant_id AND f.id=p.framework_id AND o->>'redline'='true'
      AND o->>'key'=COALESCE(gate_check#>>'{ref,check_key}', key))
  )) THEN
    SELECT c INTO item FROM jsonb_array_elements(NEW.review->'conditions') c WHERE c->>'check_key'=key;
    risk := item->'risk_acceptance';
    IF risk->>'actor_id' IS DISTINCT FROM NEW.actor_id::text
       OR length(btrim(coalesce(risk->>'reason',''))) < 3
       OR NOT EXISTS (SELECT FROM jsonb_array_elements(coalesce(NEW.body->'conditions','[]') ||
             coalesce(NEW.body->'follow_ups','[]')) c
          WHERE c->'risk_acceptance'=risk||jsonb_build_object('receipt_id',NEW.receipt_id::text)
          AND key IN (c->>'check_key','condition:'||(c->>'id'),'follow_up:'||(c#>>'{task,id}')))
       OR (__PEER__) AND NOT EXISTS (
         SELECT FROM project_governance_events signed
         WHERE signed.tenant_id=p.tenant_id AND signed.project_id=p.id AND signed.actor_id<>NEW.actor_id
         AND signed.operation='work.stage.risk.cosign' AND signed.receipt_id::text=risk#>>'{cosignature,receipt_id}'
         AND signed.actor_id::text=risk#>>'{cosignature,actor_id}'
         AND signed.review->>'check_key'=key AND signed.review->>'review_id'=NEW.review#>>'{submitted_review,id}'
         AND signed.review->>'gate_digest'=NEW.review->>'risk_basis_digest'
         AND __SIGNED_PEER__)
    THEN RAISE EXCEPTION 'Named risk acceptance required for %',key USING ERRCODE='23514'; END IF;
  END IF;
 END LOOP;
 RETURN NEW;
END $$;
""".replace("__PEER__", PEER + ")").replace("__SIGNED_PEER__", PEER + " AND h.id=signed.actor_id)")


def deadline(include):
    operations = PREVIOUS_T2 + ("professional.grant.record", "professional.grant.revoke")
    if include:
        operations += ("work.stage.risk.cosign",)
    op.drop_constraint("ck_confirmations_decision_deadline", "confirmations")
    op.create_check_constraint(
        "ck_confirmations_decision_deadline",
        "confirmations",
        "expires_at IS NOT NULL OR operation IN (" + ",".join(map(repr, operations)) + ")",
    )


def upgrade():
    ordinary_owner()
    deadline(True)
    _function(NOTIFY, SKIP, REMIND)
    _function("guard_project_governance_append()", ACTOR_AUTO, ACTOR)
    op.execute("""CREATE POLICY governance_cosign ON project_governance_events FOR INSERT
        TO pdos_next_app WITH CHECK(operation='work.stage.risk.cosign'
        AND actor_id=scope_actor() AND actor_id=scope_requester() AND actor_id<>owner_id
        AND category_access(tenant_id,category_id))""")
    op.execute(RULE)
    op.execute("REVOKE ALL ON FUNCTION require_stage_gate_risk() FROM PUBLIC")
    op.execute("""CREATE TRIGGER named_gate_risk BEFORE INSERT ON project_governance_events
      FOR EACH ROW WHEN (NEW.operation='work.stage.decide' AND NEW.review->>'outcome'='approved')
      EXECUTE FUNCTION require_stage_gate_risk()""")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP TRIGGER named_gate_risk ON project_governance_events")
    op.execute("DROP FUNCTION require_stage_gate_risk()")
    op.execute("DROP POLICY governance_cosign ON project_governance_events")
    _function("guard_project_governance_append()", ACTOR, ACTOR_AUTO)
    _function(NOTIFY, REMIND, SKIP)
    deadline(False)
    op.execute("SET LOCAL ROLE NONE")
