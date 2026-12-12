"""Protect signed ECNs and their implementation and publication history (P278)."""

import re

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1018"
down_revision = "s0_1017"
branch_labels = depends_on = None

SOLE = "change_no_other_approver(uuid,uuid,uuid,uuid,text,text,timestamptz)"
VIEWS = "professional_scope_facts, professional_scope_current"
SIGNED = "('change.order.void','change.order.rescope')"

# Keep this a caller-RLS read. Project/team/issuer changes take the project row lock.
# Category grants take the per-subject exclusive advisory lock, including first grants.
CANDIDATES = """
CREATE FUNCTION change_no_other_approver(t uuid, product uuid, project uuid, signer uuid,
 discipline_arg text, purpose_arg text, at_time timestamptz) RETURNS boolean
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE owner uuid; category uuid; others uuid[];
BEGIN
 SELECT j.owner_id,j.category_id INTO owner,category FROM projects j
 WHERE j.tenant_id=t AND j.product_id=product AND j.id=project AND j.status='active' FOR SHARE;
 IF NOT FOUND OR nullif(btrim(purpose_arg),'') IS NULL THEN RETURN false; END IF;
 others := ARRAY(SELECT candidate FROM (
   SELECT owner AS candidate
   UNION SELECT m.principal_id FROM project_members m WHERE m.tenant_id=t
     AND m.project_id=project AND m.left_at IS NULL
 ) members WHERE candidate<>signer ORDER BY candidate);
 PERFORM pg_advisory_xact_lock_shared(hashtextextended(
   'professional-grant:' || category || ':' || candidate,0))
 FROM unnest(others) candidate ORDER BY candidate;
 RETURN NOT EXISTS (
   SELECT c.subject_id FROM professional_scope_current c
   JOIN professional_scope_facts f ON f.id=c.fact_id AND f.revision=c.fact_revision
     AND (f.tenant_id,f.product_id,f.project_id,f.subject_id,f.series_id,f.kind)=
         (c.tenant_id,c.product_id,c.project_id,c.subject_id,c.series_id,c.kind)
   JOIN principals p ON p.tenant_id=t AND p.id=c.subject_id AND p.kind='human' AND p.active
   JOIN grants g ON g.tenant_id=t AND g.category_id=category AND g.principal_id=p.id
     AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>at_time)
   WHERE c.tenant_id=t AND c.product_id=product AND c.project_id=project
     AND c.subject_id=ANY(others) AND f.state='active' AND f.role=discipline_arg
     AND f.valid_from<=at_time AND f.valid_until>at_time AND f.operations ? 'change.order.approve'
     AND professional_purpose_matches(purpose_arg,f.purposes,f.issuer_key,f.id::text)
   GROUP BY c.subject_id HAVING bool_or(c.kind='duty') AND bool_or(c.kind='qualification')
 );
END $$;
"""

SIGNOFF = """
 IF operation IN ('change.order.void','change.order.rescope','change.order.reassess') AND EXISTS(
   SELECT FROM public.definition_signoffs f WHERE f.operation='product.definition.publish'
   AND f.tenant_id=(prior#>>'{scope,tenant_id}')::uuid
   AND f.product_id=(prior#>>'{scope,product_id}')::uuid
   AND f.project_id=(prior#>>'{scope,project_id}')::uuid
   AND f.body#>>'{change_control,change_request_id}'=prior->>'id'
   AND f.body#>>'{change_control,order_id}'=ord->>'id'
 ) THEN RETURN '{"error":"DEFINITION_ALREADY_PUBLISHED"}'; END IF;
 IF operation='change.order.void' AND jsonb_array_length(ord->'implementations')>0 THEN
   RETURN '{"error":"IMPLEMENTATION_RECORDED"}'; END IF;
 IF operation='change.order.reassess' AND jsonb_array_length(ord->'approvals')>0 THEN
   RETURN '{"error":"APPROVAL_ALREADY_RECORDED"}'; END IF;
"""

TRANSITION = "change_lifecycle_transition(jsonb,text,jsonb,timestamptz,timestamptz)"
MARK = " CASE operation"
GUARD = "require_change_lifecycle()"
AUTH = "AND p.id IN (prior.owner_id,j.owner_id)"
AUTHORITY = f"""AND (p.id=j.owner_id OR CASE WHEN NEW.operation IN {SIGNED} THEN
       EXISTS(SELECT FROM jsonb_array_elements(prior.request_snapshot#>'{{orders,-1,approvals}}') a
              WHERE a->>'actor_id'=p.id::text)
       ELSE p.id=prior.owner_id END)"""
EXPIRY = "AND expires_at>NEW.created_at"
PROOF = f"AND (expires_at>NEW.created_at OR (expires_at IS NULL AND NEW.operation IN {SIGNED}))"
ATOM = "require_change_order_atom()"
PRIOR = "(atom->'approval_snapshot'->'self_approved') IS DISTINCT FROM 'true'::jsonb"
SOLE_CHECK = (
    PRIOR
    + """
        OR NOT public.change_no_other_approver(NEW.tenant_id,NEW.product_id,NEW.project_id,
          NEW.actor_id,atom->>'discipline',(SELECT o.policy_snapshot->>'purpose'
          FROM change_order_records o WHERE o.tenant_id=NEW.tenant_id
          AND o.product_id=NEW.product_id
          AND o.project_id=NEW.project_id AND o.change_id=NEW.change_id
          AND o.id=(atom->>'order_record_id')::uuid
          AND o.order_id::text=order_body->>'id'),NEW.created_at)"""
)

CHANGES = (
    (ATOM, PRIOR, SOLE_CHECK),
    (TRANSITION, MARK, SIGNOFF + MARK),
    (GUARD, AUTH, AUTHORITY),
    (GUARD, EXPIRY, PROOF),
)
DEADLINE = "ck_confirmations_decision_deadline"
DISPOSITIONS = ("change.order.void", "change.order.rescope")


def deadline(up):
    # Preserve the installed T2 roster, including intervening P278 migrations.
    expression = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='confirmations'::regclass AND conname=%s",
            (DEADLINE,),
        )
        .scalar_one()
    )
    operations = re.findall(r"'([^']+)'", expression)
    if (
        not all(re.fullmatch(r"[a-z0-9_]+(?:\.[a-z0-9_]+)+", name) for name in operations)
        or "change.order.approve" not in operations
        or len(set(operations)) != len(operations)
        or any((op_name in operations) == up for op_name in DISPOSITIONS)
    ):
        raise RuntimeError("Unexpected named ECN deadline constraint")
    roster = (
        operations + list(DISPOSITIONS)
        if up
        else [name for name in operations if name not in DISPOSITIONS]
    )
    op.drop_constraint(DEADLINE, "confirmations")
    op.create_check_constraint(
        DEADLINE,
        "confirmations",
        "expires_at IS NOT NULL OR operation IN (" + ",".join(map(repr, roster)) + ")",
    )


def upgrade():
    ordinary_owner()
    op.execute(CANDIDATES)
    op.execute(f"REVOKE ALL ON FUNCTION {SOLE} FROM PUBLIC, pdos_agent")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SOLE} TO pdos_next_app")
    op.execute(f"GRANT SELECT ON {VIEWS} TO pdos_next_app")
    for signature, before, after in CHANGES:
        _function(signature, before, after)
    deadline(True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    deadline(False)
    for signature, before, after in reversed(CHANGES):
        _function(signature, after, before)
    op.execute(f"REVOKE SELECT ON {VIEWS} FROM pdos_next_app")
    op.execute(f"DROP FUNCTION {SOLE}")
    op.execute("SET LOCAL ROLE NONE")
