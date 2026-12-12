"""D967: validate external-wait withdrawal against its original versions and complete receipt."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1017"
down_revision = "s0_1016"
branch_labels = depends_on = None

PREFLIGHT = "public.revert_subjects_consumed"
DEPENDENCIES = "public.revert_originals_consumed"
SIGNATURE = "(uuid,uuid,jsonb,uuid[])"
LIVE_WAIT = """IF NOT EXISTS(SELECT 1 FROM external_wait_currents ew
     WHERE ew.tenant_id=t AND ew.category_id=c AND ew.product_id=ar.product_id
      AND ew.wait_id=(target->>'id')::uuid)
    OR NOT EXISTS(SELECT 1 FROM external_wait_versions wv"""
ORIGINAL_WAIT = "IF NOT EXISTS(SELECT 1 FROM external_wait_versions wv"
SKIP_LINK = "   IF table_name='evidence_links' AND payload->>'reverted_by_receipt_id'"
SKIP_UNDO = """   IF table_name='action_receipts' AND (payload->>'id')::uuid=ar.revert_receipt_id
    THEN CONTINUE; END IF;
"""

# Both phases check the same consumers and provenance of the immutable originals. The
# public preflight additionally requires a live pointer. At commit the atom checks its
# removal and the actual withdrawal manifest instead.
PREFLIGHT_SQL = """
CREATE OR REPLACE FUNCTION public.revert_subjects_consumed(
 t uuid, c uuid, targets jsonb, own_receipts uuid[]) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT CASE WHEN public.revert_originals_consumed(t,c,targets,own_receipts) THEN true
 ELSE EXISTS(SELECT 1 FROM jsonb_array_elements(targets) target
  WHERE target->>'type'='external_wait' AND NOT EXISTS(
   SELECT 1 FROM external_wait_currents ew
   WHERE ew.tenant_id=t AND ew.category_id=c AND ew.wait_id=(target->>'id')::uuid))
 END
$$
"""

# Receipt subjects are version IDs. The dependency scan uses wait identities, and
# external_wait_changes describes the one removed pointer per identity.
TARGET_FILTER = "AND receipt.operation<>'product.definition.item.patch'\n  UNION ALL"
WAIT_TARGETS = """AND receipt.operation NOT IN
    ('product.definition.item.patch','work.external_wait.record')
  UNION ALL SELECT DISTINCT 'external_wait',v.wait_id FROM external_wait_versions v
   JOIN action_receipts receipt ON receipt.tenant_id=v.tenant_id AND receipt.id=v.receipt_id
   WHERE receipt.tenant_id=NEW.tenant_id AND receipt.agent_run_id=NEW.id
    AND receipt.operation='work.external_wait.record' AND receipt.subject_id=v.id
  UNION ALL"""

LOOP = " FOR original IN SELECT receipt.* FROM action_receipts receipt"
WAIT_MANIFEST = """ IF EXISTS(SELECT 1 FROM action_receipts source
    WHERE source.tenant_id=NEW.tenant_id
     AND source.agent_run_id=NEW.id AND source.operation='work.external_wait.record') THEN
  IF jsonb_typeof(r.result->'external_wait_changes') IS DISTINCT FROM 'array'
   OR (SELECT jsonb_agg(value ORDER BY value->>'wait_id')
       FROM jsonb_array_elements(r.result->'external_wait_changes'))
    IS DISTINCT FROM (SELECT jsonb_agg(jsonb_build_object('wait_id',w.wait_id,
       'removed_revision',w.last_rev,'status','withdrawn') ORDER BY w.wait_id::text)
     FROM (SELECT v.wait_id,max(v.revision) last_rev FROM external_wait_versions v
      JOIN action_receipts source ON source.tenant_id=v.tenant_id AND source.id=v.receipt_id
      WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id
       AND source.operation='work.external_wait.record' GROUP BY v.wait_id) w)
   THEN RAISE EXCEPTION 'external wait withdrawal manifest mismatch' USING ERRCODE='23514'; END IF;
 END IF;
"""
CLAIM = "  IF original.subject_type='claim' THEN"
WAIT_EFFECT = """  IF original.operation='work.external_wait.record'
    AND original.subject_type='external_wait' THEN
   IF NOT EXISTS(SELECT 1 FROM external_wait_versions v
    WHERE v.tenant_id=NEW.tenant_id AND v.category_id=NEW.category_id
     AND v.product_id=NEW.product_id AND v.id=original.subject_id
     AND v.revision=original.subject_revision AND v.receipt_id=original.id
     AND NOT EXISTS(SELECT 1 FROM external_wait_currents ew WHERE ew.tenant_id=v.tenant_id
      AND ew.product_id=v.product_id AND ew.wait_id=v.wait_id)) THEN
    RAISE EXCEPTION 'external wait original version was not withdrawn' USING ERRCODE='23514';
   END IF;
  ELSIF original.subject_type='claim' THEN"""

ATOM_CHANGES = [
    (
        "probe_receipt.operation='product.definition.item.patch'",
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record')",
    ),
    (TARGET_FILTER, WAIT_TARGETS),
    ("OR revert_subjects_consumed(NEW.tenant_id", "OR revert_originals_consumed(NEW.tenant_id"),
    (LOOP, WAIT_MANIFEST + LOOP),
    (CLAIM, WAIT_EFFECT),
]


def copy_dependencies(forward):
    conn = op.get_bind()
    source = PREFLIGHT if forward else DEPENDENCIES
    sql = conn.exec_driver_sql(
        "SELECT pg_get_functiondef(%s::regprocedure)", (source + SIGNATURE,)
    ).scalar_one()
    for old, new in [
        (PREFLIGHT + "(", DEPENDENCIES + "("),
        (LIVE_WAIT, ORIGINAL_WAIT),
        (SKIP_LINK, SKIP_UNDO + SKIP_LINK),
    ]:
        if not forward:
            old, new = new, old
        if sql.count(old) != 1:
            raise RuntimeError(f"Unexpected {source} definition at {old[:60]}")
        sql = sql.replace(old, new)
    conn.exec_driver_sql(sql, execution_options={"no_parameters": True})


def upgrade():
    ordinary_owner()
    copy_dependencies(True)
    op.execute(
        f"REVOKE ALL ON FUNCTION {DEPENDENCIES}{SIGNATURE} FROM PUBLIC, pdos_next_app, "
        "pdos_agent, pdos_next_auth, pdos_next_dispatch"
    )
    op.execute(PREFLIGHT_SQL)
    for previous, updated in ATOM_CHANGES:
        _function("public.m3_evidence_run_revert_atom()", previous, updated)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for previous, updated in reversed(ATOM_CHANGES):
        _function("public.m3_evidence_run_revert_atom()", updated, previous)
    copy_dependencies(False)
    op.execute(f"DROP FUNCTION {DEPENDENCIES}{SIGNATURE}")
    op.execute("SET LOCAL ROLE NONE")
