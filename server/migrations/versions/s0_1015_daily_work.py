"""P277 D963: named tenant administrator deputies and shared cost entries."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0977_one_issue_list import GRANTED, VISIBLE
from migrations.versions.s0_1010_stage_gate_risk import ACTOR

revision = "s0_1015"
down_revision = "s0_1014"
branch_labels = depends_on = None

DEPUTY = """NEW.operation IN ('work.stage.decide','work.baseline.approve')
    AND NEW.confirmation_id IS NOT NULL AND account_administrator()
    AND NEW.actor_id=scope_actor() AND NEW.review->>'on_behalf_of'=p.owner_id::text
    AND length(btrim(NEW.review->>'reason'))>=3"""
REVIEWER = (
    "(x.owner_id<>sub.reviewer_id OR g.product_manager) AND sub.reviewer_id=scope_requester()"
    "\n AND g.product_manager"
)
REVIEW_AUTHORITY = f"""(({REVIEWER}) OR (account_administrator()
 AND x.owner_id<>scope_actor() AND m3_proposal_reader(t,c,p)))"""
SIGNER = "NEW.decided_by<>sub.reviewer_id"
SUBSTITUTE = f"""({SIGNER} AND NOT COALESCE((account_administrator()
   AND NEW.decided_by=scope_actor() AND NEW.owner_id<>scope_actor()
   AND r.agent_run_id IS NULL AND r.result->>'on_behalf_of'=sub.reviewer_id::text
   AND NEW.signer_grant_snapshot->>'on_behalf_of'=sub.reviewer_id::text
   AND length(btrim(NEW.rationale))>0 AND r.result->>'reason'=NEW.rationale),false))"""
TRACKING = """kind='cost' AND EXISTS (
    SELECT FROM project_members m JOIN project_member_roles r ON r.member_id=m.id
    WHERE m.tenant_id=project_tracking_entries.tenant_id
    AND m.project_id=project_tracking_entries.project_id AND m.principal_id=scope_actor()
    AND m.left_at IS NULL AND r.role_key IN ('procurement_supply','process_factory',
    'manufacturing','product_manager','finance','cost'))"""
FK = "proposal_decisions_tenant_id_submission_id_owner_id_decide_fkey"
TABLE = "proposal_decisions"
ADMIN_MEMBER = "account_administrator() AND category_access(tenant_id,category_id)"
# Named oversight is independent of ordinary product editing. Limit supporting writes
# to this administrator's scoped confirmation and the same transaction's receipt.
APPROVAL = "operation IN ('work.stage.decide','work.baseline.approve')"
MEMBERSHIP = "operation IN ('category.member.grant','category.member.revoke')"
CONFIRM = f"""{ADMIN_MEMBER} AND actor_id=scope_actor() AND {APPROVAL}
    AND product_id IS NOT NULL AND subject_type='product' AND subject_id=product_id
    AND snapshot->>'operation'=operation
    AND EXISTS(SELECT FROM projects p WHERE p.id::text=snapshot->>'project_id'
      AND p.tenant_id=confirmations.tenant_id AND p.category_id=confirmations.category_id
      AND p.product_id=confirmations.product_id)"""
RECEIPT = f"""{ADMIN_MEMBER} AND requester_id=scope_actor() AND actor_id=requester_id
    AND run_id IS NULL AND agent_run_id IS NULL AND (
      ({MEMBERSHIP} AND subject_type='category' AND subject_id=category_id
       AND product_id IS NULL AND result->>'decided_by'=actor_id::text
       AND result->>'decision'='批准' AND result->>'tier'='T2')
      OR ({APPROVAL} AND subject_type='project_governance' AND EXISTS(
        SELECT FROM confirmations c JOIN project_governance_events e ON e.confirmation_id=c.id
        WHERE c.id=action_receipts.confirmation_id AND c.consumed AND c.actor_id=scope_actor()
        AND c.operation=action_receipts.operation AND c.tenant_id=action_receipts.tenant_id
        AND c.product_id=action_receipts.product_id AND c.category_id=action_receipts.category_id
        AND e.id=action_receipts.subject_id AND e.revision=action_receipts.subject_revision
        AND e.actor_id=scope_actor() AND e.xmin=pg_current_xact_id()::text::xid)))"""
EVENTS = """(('category.member.grant','category.member_granted'),
 ('category.member.revoke','category.member_revoked'),('work.stage.decide','stage.decided'),
 ('work.baseline.approve','baseline.approved'))"""
ADMIN_POLICIES = {
    "confirmations": [
        ("preview", f"FOR INSERT TO pdos_next_app WITH CHECK ({CONFIRM} AND NOT consumed)"),
        (
            "consume",
            f"FOR UPDATE TO pdos_next_app USING ({CONFIRM} AND NOT consumed) "
            f"WITH CHECK ({CONFIRM} AND consumed)",
        ),
    ],
    "action_receipts": [("receipt", f"FOR INSERT TO pdos_next_app WITH CHECK ({RECEIPT})")],
}
for table, operation_check in (
    ("audit_entries", "r.operation=audit_entries.operation"),
    (
        "outbox_events",
        f"(r.operation,outbox_events.type) IN {EVENTS} "
        "AND r.subject_id=outbox_events.subject_id "
        "AND r.subject_revision=outbox_events.subject_revision",
    ),
):
    ADMIN_POLICIES[table] = [
        (
            "event",
            f"""FOR INSERT TO pdos_next_app WITH CHECK (
       actor_id=scope_actor() AND {ADMIN_MEMBER} AND EXISTS(
       SELECT FROM action_receipts r WHERE r.id=receipt_id AND r.tenant_id={table}.tenant_id
       AND r.category_id={table}.category_id AND r.actor_id=scope_actor()
       AND r.requester_id=scope_requester() AND r.xmin=pg_current_xact_id()::text::xid
       AND r.operation IN ('category.member.grant','category.member.revoke',
        'work.stage.decide','work.baseline.approve') AND {operation_check}))""",
        )
    ]
CLOCK = "UPDATE products SET lifecycle_epoch=lifecycle_epoch+1 WHERE id=p AND tenant_id=t;"
APPROVAL_CLOCK = f"""IF TG_TABLE_NAME IN ('project_governance_events','action_receipts')
 AND TG_OP IN ('INSERT','UPDATE')
 AND payload->>'operation' IN ('work.stage.decide','work.baseline.approve')
 AND NOT category_access(t,c,true) AND account_administrator()
 THEN PERFORM advance_approval_clock(t,c,p,(payload->>'confirmation_id')::uuid);
 ELSE {CLOCK} END IF;"""
FUNCTIONS = [
    ("lifecycle_reference_gate()", CLOCK, APPROVAL_CLOCK),
    ("guard_project_governance_append()", ACTOR, f"({ACTOR} AND NOT COALESCE(({DEPUTY}),false))"),
    (
        "m3_reviewer(uuid,uuid,uuid)",
        "AND g.principal_id=sub.reviewer_id",
        "AND g.principal_id=scope_requester()",
    ),
    ("m3_reviewer(uuid,uuid,uuid)", REVIEWER, REVIEW_AUTHORITY),
    ("m3_atom_guard()", SIGNER, SUBSTITUTE),
    (
        "m3_g0_derivation_assert(uuid,uuid,uuid)",
        "AND grant_row.product_manager AND",
        "AND (grant_row.product_manager OR account_administrator()) AND",
    ),
]
# Downstream proofs consult the immutable named decision, including after an administrator leaves.
for signature, submission, comparison in (
    ("m3_g0_derivation_assert(uuid,uuid,uuid)", "submission", " IS DISTINCT FROM "),
    (
        "m3_g0_product_source_proven(uuid,uuid,uuid,uuid,uuid,integer,integer,text,boolean)",
        "submission",
        " IS DISTINCT FROM ",
    ),
    ("lifecycle_reference_gate()", "signed_submission", "="),
    ("m3_variant_lifecycle_atom()", "signed_submission", "="),
):
    FUNCTIONS.append(
        (
            signature,
            submission + ".reviewer_id" + comparison + "decision.decided_by",
            submission
            + ".reviewer_id::text"
            + comparison
            + "coalesce(decision.signer_grant_snapshot->>'on_behalf_of', "
            "decision.decided_by::text)",
        )
    )


def upgrade():
    ordinary_owner()
    # The lifecycle guard already checked pending/withdrawn evidence. Scope its clock
    # increment to the product of the administrator's consumed confirmation.
    op.execute("""CREATE FUNCTION advance_approval_clock(t uuid,c uuid,p uuid,proof uuid)
      RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
      BEGIN
       IF pg_trigger_depth()=0 OR NOT account_administrator() OR NOT category_access(t,c)
          OR NOT EXISTS(SELECT FROM confirmations f WHERE f.id=proof AND f.tenant_id=t
           AND f.category_id=c AND f.product_id=p AND f.subject_type='product' AND f.subject_id=p
           AND f.actor_id=scope_actor() AND f.consumed AND f.xmin=pg_current_xact_id()::text::xid
           AND f.operation IN ('work.stage.decide','work.baseline.approve')) THEN
         RAISE EXCEPTION 'Named approval clock requires confirmation' USING ERRCODE='42501';
       END IF;
       UPDATE products SET lifecycle_epoch=lifecycle_epoch+1 WHERE id=p AND tenant_id=t
        AND category_id=c;
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION advance_approval_clock(uuid,uuid,uuid,uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION advance_approval_clock(uuid,uuid,uuid,uuid) TO pdos_next_app"
    )
    for signature, before, after in FUNCTIONS:
        _function(signature, before, after)
    for table, policies in ADMIN_POLICIES.items():
        for name, policy in policies:
            op.execute(f"CREATE POLICY administrator_{name} ON {table} {policy}")
    op.drop_constraint(FK, TABLE)
    op.create_foreign_key(
        "proposal_decision_signer",
        TABLE,
        "principals",
        ["tenant_id", "decided_by"],
        ["tenant_id", "id"],
    )
    op.execute(f"""CREATE POLICY tracking_cost_role ON project_tracking_entries FOR INSERT
      TO pdos_next_app WITH CHECK ({VISIBLE} AND {GRANTED} AND {TRACKING})""")
    op.execute("""CREATE POLICY governance_administrator ON project_governance_events FOR INSERT
      TO pdos_next_app WITH CHECK(operation IN ('work.stage.decide','work.baseline.approve')
       AND category_access(tenant_id,category_id) AND actor_id=scope_actor()
       AND account_administrator() AND EXISTS(SELECT FROM projects p WHERE
       p.id=project_governance_events.project_id
       AND p.product_id=project_governance_events.product_id
       AND p.owner_id=project_governance_events.owner_id
       AND p.visibility=project_governance_events.visibility))""")
    op.execute(
        "CREATE POLICY member_admin_insert ON grants FOR INSERT TO pdos_next_app "
        f"WITH CHECK ({ADMIN_MEMBER})"
    )
    op.execute(
        "CREATE POLICY member_admin_update ON grants FOR UPDATE TO pdos_next_app "
        f"USING ({ADMIN_MEMBER}) WITH CHECK ({ADMIN_MEMBER})"
    )
    op.execute("""CREATE FUNCTION g0_administrator_eligible(t uuid,c uuid,person uuid)
       RETURNS boolean
       LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
       SELECT category_access(t,c) AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
        AND EXISTS(SELECT FROM tenant_administrators a JOIN principals p ON p.id=a.principal_id
        JOIN grants g ON g.principal_id=p.id AND g.tenant_id=t AND g.category_id=c
        WHERE a.tenant_id=t AND a.principal_id=person AND a.active AND p.active AND p.kind='human'
        AND (g.expires_at IS NULL OR g.expires_at>now()))
       $$""")
    op.execute("REVOKE ALL ON FUNCTION g0_administrator_eligible(uuid,uuid,uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION g0_administrator_eligible(uuid,uuid,uuid) TO pdos_next_app"
    )
    # The deputy can advance the membership revision without acquiring general category UPDATE.
    op.execute("""CREATE FUNCTION admin_member_revision(t uuid,c uuid,expected integer)
      RETURNS integer
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
      DECLARE v integer;
      BEGIN
       IF NOT account_administrator() OR NOT category_access(t,c) OR
        c IS DISTINCT FROM nullif(current_setting('pdos.category_id',true),'')::uuid THEN
        RAISE EXCEPTION 'Named category administrator required' USING ERRCODE='42501'; END IF;
       UPDATE categories SET revision=revision+1 WHERE tenant_id=t AND id=c AND revision=expected
        RETURNING revision INTO STRICT v;
       RETURN v;
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION admin_member_revision(uuid,uuid,integer) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION admin_member_revision(uuid,uuid,integer) TO pdos_next_app"
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for table, policies in ADMIN_POLICIES.items():
        for name, _ in policies:
            op.execute(f"DROP POLICY IF EXISTS administrator_{name} ON {table}")
    op.execute("DROP FUNCTION g0_administrator_eligible(uuid,uuid,uuid)")
    op.execute("DROP FUNCTION admin_member_revision(uuid,uuid,integer)")
    op.execute("DROP POLICY member_admin_update ON grants")
    op.execute("DROP POLICY member_admin_insert ON grants")
    op.execute("DROP POLICY governance_administrator ON project_governance_events")
    op.execute("DROP POLICY tracking_cost_role ON project_tracking_entries")
    op.drop_constraint("proposal_decision_signer", TABLE)
    # Historical deputies stay attributable. Enforce the legacy FK on all future rows.
    op.execute(f"""ALTER TABLE {TABLE} ADD CONSTRAINT {FK}
        FOREIGN KEY(tenant_id,submission_id,owner_id,decided_by)
        REFERENCES proposal_submissions(tenant_id,id,owner_id,reviewer_id) NOT VALID""")
    op.execute(f"""DO $$ BEGIN IF NOT EXISTS (SELECT FROM proposal_decisions d
        JOIN proposal_submissions s ON s.id=d.submission_id WHERE d.decided_by<>s.reviewer_id)
        THEN ALTER TABLE {TABLE} VALIDATE CONSTRAINT {FK}; END IF; END $$""")
    for signature, before, after in reversed(FUNCTIONS):
        _function(signature, after, before)
    op.execute("DROP FUNCTION advance_approval_clock(uuid,uuid,uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
