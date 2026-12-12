"""P278 second review: current scope, named decisions and certificate continuity."""

# ruff: noqa: E501 -- installed PostgreSQL predicates are replaced verbatim on downgrade.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function
from migrations.versions.s0_0914_npi_automatic import ACTOR_AUTO
from migrations.versions.s0_1010_stage_gate_risk import ACTOR, COSIGN
from migrations.versions.s0_1015_daily_work import ADMIN_MEMBER, ADMIN_POLICIES
from migrations.versions.s0_1018_change_signed_decisions import GUARD, PROOF, SIGNED, TRANSITION

revision = "s0_1021"
down_revision = "s0_1020"
branch_labels = depends_on = None

CATEGORY = "nullif(current_setting('pdos.category_id',true),'')::uuid"
GOV_ADMIN = """operation IN ('work.stage.decide','work.baseline.approve')
       AND category_access(tenant_id,category_id) AND actor_id=scope_actor()
       AND account_administrator() AND EXISTS(SELECT FROM projects p WHERE
       p.id=project_governance_events.project_id
       AND p.product_id=project_governance_events.product_id
       AND p.owner_id=project_governance_events.owner_id
       AND p.visibility=project_governance_events.visibility)"""
GOV_COSIGN = """operation='work.stage.risk.cosign' AND actor_id=scope_actor()
        AND actor_id=scope_requester() AND actor_id<>owner_id AND category_access(tenant_id,category_id)"""

DEPUTY_EVENT = "AND e.actor_id=scope_actor() AND e.xmin=pg_current_xact_id()::text::xid"
DEPUTY_POLICY = """AND (e.actor_id=e.owner_id OR (
          action_receipts.result->>'on_behalf_of'=e.review->>'on_behalf_of'
          AND action_receipts.result->>'reason'=e.review->>'reason'
          AND e.review->>'reason' ~ '[^[:space:]]'))"""
DEPUTY_CHECK = """
 OR (NEW.operation IN ('work.stage.decide','work.baseline.approve') AND NEW.actor_id<>NEW.owner_id
     AND (r.result->>'on_behalf_of' IS DISTINCT FROM NEW.owner_id::text
       OR r.result->>'on_behalf_of' IS DISTINCT FROM NEW.review->>'on_behalf_of'
       OR r.result->>'reason' IS DISTINCT FROM NEW.review->>'reason'
       OR NOT coalesce(r.result->>'reason' ~ '[^[:space:]]',false)))"""

# At registration any eligible member can sign. For a decision each occurrence
# of PEER (existence and the retained signature) compares with the actual decider.
REGISTER = COSIGN.replace("h.id<>p.owner_id AND ", "")
SIGNER = f"(CASE WHEN NEW.operation='work.stage.risk.cosign' THEN NOT COALESCE({REGISTER},false) ELSE {ACTOR_AUTO} END)"
HUMAN_RECEIPT = """AND r.run_id IS NULL AND r.agent_run_id IS NULL
    AND EXISTS(SELECT FROM confirmations c WHERE c.tenant_id=r.tenant_id AND c.id=r.confirmation_id
      AND c.product_id=r.product_id AND c.category_id=r.category_id
      AND c.operation=r.operation AND c.actor_id=r.actor_id AND c.consumed
      AND c.xmin=pg_current_xact_id()::text::xid)"""
BUILD_RECEIPT = "AND r.actor_id=NEW.actor_id AND r.requester_id=NEW.actor_id AND r.operation="
VOID_RECEIPT = "AND r.operation=NEW.operation AND r.actor_id=NEW.writer_id AND r.requester_id=NEW.writer_id\n            WHERE prior.id=NEW.previous_run_version_id"
PUBLISHED = "AND f.body#>>'{change_control,change_request_id}'=prior->>'id'"
CLOCK = "OR NOT category_access(t,c)"
CERT_PROJECT = """
 -- Serialize the selected project's status with closure through the end of this write.
 PERFORM 1 FROM public.projects prj WHERE prj.id=NEW.project_id AND prj.tenant_id=NEW.tenant_id
    AND prj.product_id=NEW.product_id AND prj.status='active' FOR SHARE;
 IF NOT FOUND OR NEW.body->>'project_id' IS DISTINCT FROM NEW.project_id::text THEN
   RAISE EXCEPTION 'certificate requires its confirmed active project' USING ERRCODE='23514';
 END IF;"""
CERT_CHECK = " IF NOT EXISTS(SELECT FROM public.confirmations c"
FUNCTIONS = (
    (
        "advance_approval_clock(uuid,uuid,uuid,uuid)",
        CLOCK,
        CLOCK + f" OR c IS DISTINCT FROM {CATEGORY}",
        1,
    ),
    ("guard_project_governance_append()", ACTOR, SIGNER, 1),
    ("require_stage_gate_risk()", "h.id<>p.owner_id", "h.id<>NEW.actor_id", 2),
    (
        "assert_project_governance_receipt()",
        " OR c.operation<>NEW.operation",
        DEPUTY_CHECK + "\n OR c.operation<>NEW.operation",
        1,
    ),
    (
        "require_build_lifecycle_receipt()",
        BUILD_RECEIPT,
        HUMAN_RECEIPT + "\n    " + BUILD_RECEIPT,
        1,
    ),
    (
        "require_test_launch_atom()",
        VOID_RECEIPT,
        VOID_RECEIPT.replace(
            "\n            WHERE", "\n              " + HUMAN_RECEIPT + "\n            WHERE"
        ),
        1,
    ),
    (
        TRANSITION,
        PUBLISHED + "\n   AND f.body#>>'{change_control,order_id}'=ord->>'id'",
        PUBLISHED,
        1,
    ),
    (
        GUARD,
        PROOF,
        f"AND CASE WHEN NEW.operation IN {SIGNED} THEN expires_at IS NULL ELSE expires_at>NEW.created_at END",
        1,
    ),
    (
        "protect_product_certificate_current()",
        "ARRAY['version_id','revision','state']",
        "ARRAY['version_id','revision','state','project_id']",
        2,
    ),
    ("require_product_certificate()", CERT_CHECK, CERT_PROJECT + "\n" + CERT_CHECK, 1),
)


def policies(up):
    member = ADMIN_MEMBER + (f" AND category_id={CATEGORY}" if up else "")
    for table, entries in ADMIN_POLICIES.items():
        for name, previous in entries:
            policy = previous.replace(ADMIN_MEMBER, member)
            if up and table == "action_receipts":
                policy = policy.replace(DEPUTY_EVENT, DEPUTY_EVENT + " " + DEPUTY_POLICY)
            op.execute(f"DROP POLICY administrator_{name} ON {table}")
            op.execute(f"CREATE POLICY administrator_{name} ON {table} {policy}")
    op.execute(f"ALTER POLICY member_admin_insert ON grants WITH CHECK ({member})")
    op.execute(f"ALTER POLICY member_admin_update ON grants USING ({member}) WITH CHECK ({member})")
    admin = GOV_ADMIN + (f" AND category_id={CATEGORY}" if up else "")
    cosign = GOV_COSIGN.replace(" AND actor_id<>owner_id", "") if up else GOV_COSIGN
    op.execute(
        f"ALTER POLICY governance_administrator ON project_governance_events WITH CHECK ({admin})"
    )
    op.execute(f"ALTER POLICY governance_cosign ON project_governance_events WITH CHECK ({cosign})")


VERSIONS = "product_certificate_versions"
CURRENTS = "product_certificate_currents"
BINDING = [
    "tenant_id",
    "category_id",
    "product_id",
    "project_id",
    "market",
    "scheme",
    "owner_id",
    "visibility",
    "record_id",
]
SERIES = [col for col in BINDING if col != "project_id"]
OLD_FK = "product_certificate_versions_tenant_id_category_id_produc_fkey1"
NEW_FK = "certificate_series_predecessor"
SERIES_KEY = "certificate_series_version"
CERT_FUNCTIONS = "protect_product_certificate_current(),require_product_certificate_current(),require_product_certificate()"


def predecessor(name, binding):
    op.create_foreign_key(
        name,
        VERSIONS,
        VERSIONS,
        [*binding, "previous_id", "previous_revision"],
        [*binding, "id", "revision"],
    )


def upgrade():
    ordinary_owner()
    policies(True)
    for signature, before, after, count in FUNCTIONS:
        _function(signature, before, after, count)
    op.drop_constraint(OLD_FK, VERSIONS, type_="foreignkey")
    op.create_unique_constraint(SERIES_KEY, VERSIONS, [*SERIES, "id", "revision"])
    predecessor(NEW_FK, SERIES)
    op.execute(f"GRANT UPDATE(project_id) ON {CURRENTS} TO pdos_next_app")
    op.execute(f"REVOKE ALL ON FUNCTION {CERT_FUNCTIONS} FROM PUBLIC,pdos_agent")
    op.execute("RESET ROLE")


def downgrade():
    ordinary_owner()
    # Reassert the former FK first. Existing cross-project history makes this
    # downgrade incompatible; PostgreSQL then rolls back without changing any rows.
    predecessor(OLD_FK, BINDING)
    op.drop_constraint(NEW_FK, VERSIONS, type_="foreignkey")
    op.drop_constraint(SERIES_KEY, VERSIONS, type_="unique")
    op.execute(f"REVOKE UPDATE(project_id) ON {CURRENTS} FROM pdos_next_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CERT_FUNCTIONS} TO PUBLIC")
    for signature, before, after, count in reversed(FUNCTIONS):
        _function(signature, after, before, count)
    policies(False)
    op.execute("RESET ROLE")
