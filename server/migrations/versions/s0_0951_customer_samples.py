"""Bind the customer sample purpose to allocated units and named engineering authorization."""

from alembic import op

from migrations.schema_s0_0783 import SCHEMA_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0949_memory_tool_call_copies import _definition, _run

revision = "s0_0951"
down_revision = "s0_0950"
branch_labels = depends_on = None

TABLE = "external_handoff_authorizations"
COLS = tuple(
    f"{name}_{suffix}"
    for name in ("package", "engineering_decision", "manufacturing_decision")
    for suffix in ("id", "revision")
)
OP = "customer.sample.send"

# INVOKER: every part of the packet must be currently visible when read by the app.
MATERIAL = """
CREATE FUNCTION public.external_sample_material(t uuid,p uuid,j uuid,s uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT jsonb_build_object(
   'allocation',jsonb_build_object('id',a.id,'revision',a.revision),
   'build_id',a.build_id,'quantity',a.unit_count,'unit',l.unit,
   'lot',jsonb_build_object('id',l.id,'revision',l.revision),
   'configuration',jsonb_build_object(
     'definition',jsonb_build_object('id',ec.definition_id,'revision',ec.definition_revision),
     'engineering_configuration',jsonb_build_object('id',ec.id,'revision',ec.revision),
     'manufacturing_configuration',jsonb_build_object('id',ac.actual_manufacturing_configuration_id,
                                                      'revision',ac.actual_manufacturing_revision)),
   'authorizations',auth.refs,'restricted',auth.restricted OR a.visibility<>'category'
     OR ac.visibility<>'category' OR ec.visibility<>'category' OR l.visibility<>'category')
 FROM sample_allocations a JOIN build_lots l ON (l.tenant_id,l.id)=(a.tenant_id,a.lot_id)
 JOIN actual_configurations ac ON (ac.tenant_id,ac.id)=(a.tenant_id,a.actual_configuration_id)
 JOIN engineering_configurations ec
    ON (ec.tenant_id,ec.id)=(ac.tenant_id,ac.actual_engineering_configuration_id)
 CROSS JOIN LATERAL (
   SELECT jsonb_object_agg(d.role,jsonb_build_object('id',d.id,'revision',d.revision)) refs,
          bool_or(d.visibility<>'category') restricted
   FROM build_current_authorizations c JOIN build_authorization_decisions d
     ON (d.tenant_id,d.id,d.revision)=(c.tenant_id,c.decision_id,c.decision_revision)
   WHERE c.tenant_id=t AND c.product_id=p AND c.project_id=j AND c.build_id=a.build_id
     AND d.status='approved' AND (d.valid_until IS NULL OR d.valid_until>statement_timestamp())
   HAVING count(DISTINCT d.role)=2
 ) auth
 WHERE a.tenant_id=t AND a.product_id=p AND a.project_id=j AND a.id=s
$$
"""
SAMPLE_CHECK = """
 IF v.operation='customer.sample.send' THEN
  ref=public.external_sample_material(t,v.product_id,v.project_id,
      (v.body#>>'{declaration,sample_allocation,id}')::uuid);
  IF ref IS NULL OR ref IS DISTINCT FROM v.material_snapshot->'facts'
   OR ref->'allocation' IS DISTINCT FROM v.body#>'{declaration,sample_allocation}'
   OR ref->'configuration' IS DISTINCT FROM v.body#>'{declaration,subject_config}'
   OR (ref->>'quantity')::numeric
      IS DISTINCT FROM (v.body#>>'{declaration,release_scope,quantity}')::numeric
   OR ref->>'unit' IS DISTINCT FROM v.body#>>'{declaration,release_scope,unit}'
   OR jsonb_build_array(ref->'lot') IS DISTINCT FROM v.body#>'{declaration,release_scope,lots}'
   OR (ref->'restricted'='true'::jsonb AND v.visibility<>'private')
   OR v.body->>'operation' IS DISTINCT FROM v.operation THEN
    RAISE EXCEPTION 'Sample authorization requires the allocated units and both start approvals';
  END IF;
 ELSE
  SELECT * INTO STRICT p FROM public.release_packages WHERE tenant_id=t AND id=v.package_id;
 END IF;
"""
RELEASE = "v.operation='integration.handoff.authorize'"
PROTOCOL = [
    "'integration.handoff.authorize','integration.receipt.record'",
    "'customer.sample.send','integration.handoff.authorize','integration.receipt.record'",
]
NAMES = " IN ('customer.sample.send','integration.handoff.authorize')"
MANUAL_CHECK = """
 IF a.operation='customer.sample.send' AND
   (v.actor_id<>v.requester_id OR v.issuer_snapshot->>'key' IS DISTINCT FROM 'internal_named_manual'
    OR v.issuer_snapshot->>'subject_id' IS DISTINCT FROM v.actor_id::text
    OR v.source_basis#>>'{receipt_evidence,verification,nature}'
       IS DISTINCT FROM 'internal_named_manual'
    OR v.source_basis#>>'{receipt_evidence,verification,actor_id}' IS DISTINCT FROM v.actor_id::text
    OR NOT EXISTS(SELECT FROM principals h
       WHERE h.tenant_id=t AND h.id=v.actor_id AND h.active AND h.kind='human'))
 THEN RAISE EXCEPTION 'Sample receipt requires the named internal registrar'; END IF;
"""
PATCHES = {
    "assert_external_handoff_authorization(uuid,uuid)": [
        (
            " SELECT * INTO STRICT p FROM public.release_packages WHERE tenant_id=t "
            "AND id=v.package_id;",
            SAMPLE_CHECK,
        ),
        ("OR ROW(p.category_id", f"OR ({RELEASE} AND (ROW(p.category_id"),
        ("AND cur.revision=p.revision)", "AND cur.revision=p.revision)))"),
        ("OR v.body->>'package_sha256'", f"OR ({RELEASE} AND (v.body->>'package_sha256'"),
        (
            "jsonb_build_object('id',p.id,'revision',p.revision)",
            "jsonb_build_object('id',p.id,'revision',p.revision)))",
        ),
        (
            "OR v.material_snapshot->'package' IS DISTINCT FROM p.body",
            f"OR ({RELEASE} AND v.material_snapshot->'package' IS DISTINCT FROM p.body)",
        ),
        (
            "OR v.material_snapshot->'package_ref' IS DISTINCT "
            "FROM v.body->'declaration'->'package'",
            f"OR ({RELEASE} AND v.material_snapshot->'package_ref' IS DISTINCT "
            "FROM v.body->'declaration'->'package')",
        ),
        ("WHERE role_name IN", f"WHERE ({RELEASE} OR role_name='engineering') AND role_name IN"),
    ],
    "assert_external_delivery_intent(uuid,uuid)": [
        (
            "'manifest','mappings'",
            "'manifest','mappings','sample_allocation','goodjob_customer_number'",
        )
    ],
    "assert_external_handoff_members(uuid,uuid,text)": [
        (
            "event_name='external_handoff.authorized'",
            "event_name=CASE WHEN v.operation='customer.sample.send' "
            "THEN 'customer.sample_send_authorized' ELSE 'external_handoff.authorized' END",
        )
    ],
    "assert_external_receipt(uuid,uuid)": [
        (" position=regexp_match", MANUAL_CHECK + " position=regexp_match")
    ],
    "protect_external_handoff_proof()": [
        (f"{side}.operation='integration.handoff.authorize'", f"{side}.operation{NAMES}")
        for side in ("NEW", "OLD")
    ],
    "require_external_handoff_transition()": [
        ("NEW.operation='integration.handoff.authorize'", "NEW.operation" + NAMES)
    ],
    **{
        f"{name}()": [PROTOCOL]
        for name in (
            "protect_external_handoff_receipt",
            "protect_external_handoff_member",
            "require_external_handoff_member",
        )
    },
}


def _functions(install):
    conn = op.get_bind()
    for name, changes in PATCHES.items():
        definition = _definition(conn, "public." + name)
        for old, new in changes if install else reversed(changes):
            before, after = (old, new) if install else (new, old)
            if before not in definition:
                raise RuntimeError(f"Unexpected {name} definition at {before}")
            definition = definition.replace(before, after)
        _run(conn, definition)


def _policy(name):
    # Separate sample policy keeps the installed release policy and its prerequisites intact.
    source = next(
        s for s in SCHEMA_SQL if s.startswith(f"CREATE POLICY external_handoff_{name} ON")
    )
    start = source.index("EXISTS(SELECT 1 FROM public.release_packages")
    end = source.index("public.direct_source_set_visible", start)
    return (
        source[:start].replace(f"POLICY external_handoff_{name}", f"POLICY customer_sample_{name}")
        + (
            "operation='customer.sample.send' "
            "AND EXISTS(SELECT FROM public.sample_allocations sa WHERE "
            "sa.tenant_id=external_handoff_authorizations.tenant_id "
            "AND sa.product_id=external_handoff_authorizations.product_id "
            "AND sa.project_id=external_handoff_authorizations.project_id AND sa.id::text="
            "external_handoff_authorizations.body#>>'{declaration,sample_allocation,id}') AND "
        )
        + source[end:]
    )


def upgrade():
    ordinary_owner()
    op.execute(MATERIAL)
    op.execute("REVOKE ALL ON FUNCTION external_sample_material(uuid,uuid,uuid,uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION external_sample_material(uuid,uuid,uuid,uuid) TO pdos_next_app"
    )
    for col in COLS:
        op.alter_column(TABLE, col, nullable=True)
    op.drop_constraint("external_handoff_authorizations_check3", TABLE)
    op.create_check_constraint(
        "external_handoff_operation",
        TABLE,
        "operation IN ('integration.handoff.authorize','customer.sample.send') "
        "AND write_tier='T2' AND status='authorized'",
    )
    refs = "num_nonnulls(" + ",".join(COLS) + ")"
    op.create_check_constraint(
        "external_handoff_release_refs",
        TABLE,
        f"(operation='{OP}' AND purpose='customer_sample' "
        f"AND {refs}=0) OR ({RELEASE.replace('v.', '')} AND {refs}=6)",
    )
    _functions(True)
    for name in ("read", "insert"):
        op.execute(_policy(name))
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    # No history or unconsumed named decisions may silently lose their guards.
    op.execute("""DO $$ BEGIN
        IF EXISTS(SELECT FROM confirmations WHERE operation='customer.sample.send')
        THEN RAISE EXCEPTION 'Customer sample history requires s0_0951'; END IF; END $$""")
    for name in ("read", "insert"):
        op.execute(f"DROP POLICY customer_sample_{name} ON {TABLE}")
    _functions(False)
    for name in ("external_handoff_operation", "external_handoff_release_refs"):
        op.drop_constraint(name, TABLE)
    op.create_check_constraint(
        "external_handoff_authorizations_check3",
        TABLE,
        "operation='integration.handoff.authorize' AND write_tier='T2' AND status='authorized'",
    )
    for col in COLS:
        op.alter_column(TABLE, col, nullable=False)
    op.execute("DROP FUNCTION external_sample_material(uuid,uuid,uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
