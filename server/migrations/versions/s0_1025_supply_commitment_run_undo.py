"""D982: whole-run undo of supplier commitments a 小Pai run created.

Same shape as the external-wait undo (``s0_1001``, ``s0_1017``). Supplier commitments are
an append-only version chain with one live ``supply_commitment_currents`` pointer that
every reader joins. When the requester confirms ``ai.run.revert`` on a run that created a
commitment, and nothing else continued or referenced it, the pointer is deleted. Versions
and action receipts stay as history.

Database guards:
- ``pdos_next_app`` gets ``DELETE`` on ``supply_commitment_currents`` under the same
  category and build visibility predicate as its read and advance policies.
- ``protect_supply_commitment_current()`` lets ``DELETE`` through only for an active human
  acting as requester with category write access.
- Deferred ``supply_commitment_current_withdraw_atom`` checks at commit that a
  same-transaction ``ai.run.revert`` receipt with its consumed confirmation reverted the
  run that wrote every version of the commitment, from revision 1 ``create`` on, and
  lists this pointer in its ``supply_commitment_changes``; an NPI partial withdrawal,
  which keeps foreign results, can never delete one (agy review, finding 1).
- ``revert_originals_consumed`` learns ``supply.commitment.record`` / ``supply_commitment``:
  every version must be the run's own, and no other row may reference the commitment or
  its versions (same nested scan as external waits).
- ``revert_subjects_consumed`` (preflight) also requires the live pointer.
- ``m3_evidence_run_revert_atom`` requires the ``supply_commitment_changes`` manifest and
  that each original version's pointer is actually gone.
"""

# Exact SQL fragments are matched against the installed functions on upgrade and downgrade.
# ruff: noqa: E501

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1025"
down_revision = "s0_1024"
branch_labels = depends_on = None

TABLE = "supply_commitment_currents"
POLICY_PREDICATE = (
    "public.category_access(tenant_id,category_id,true) "
    "AND public.category_access(tenant_id,category_id) "
    "AND EXISTS(SELECT 1 FROM public.builds b "
    f"WHERE b.tenant_id={TABLE}.tenant_id AND b.category_id={TABLE}.category_id "
    f"AND b.product_id={TABLE}.product_id AND b.project_id={TABLE}.project_id "
    f"AND b.id={TABLE}.build_id AND b.owner_id={TABLE}.owner_id "
    f"AND b.visibility={TABLE}.visibility)"
)

PROTECT = "public.protect_supply_commitment_current()"
PROTECT_CHANGES = [
    (
        """ END IF;
 RAISE EXCEPTION 'supply_commitment_currents requires one exact Current CAS' USING ERRCODE='23514';""",
        """ ELSIF TG_OP='DELETE' AND public.scope_actor()=public.scope_requester()
  AND public.category_access(OLD.tenant_id,OLD.category_id,true)
  AND EXISTS(SELECT 1 FROM public.principals h WHERE h.tenant_id=OLD.tenant_id
   AND h.id=public.scope_requester() AND h.kind='human' AND h.active) THEN RETURN OLD;
 END IF;
 RAISE EXCEPTION 'supply_commitment_currents requires one exact Current CAS' USING ERRCODE='23514';""",
    )
]

WITHDRAW_FUNCTION = """
CREATE FUNCTION public.require_supply_commitment_withdraw() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $supply_commitment_undo$
DECLARE
 r public.action_receipts;
 ar public.agent_runs;
 c public.confirmations;
 v_count integer;
 own_count integer;
 max_rev integer;
 latest_id uuid;
BEGIN
 IF EXISTS(SELECT 1 FROM public.supply_commitment_currents cur
   WHERE cur.tenant_id=OLD.tenant_id AND cur.product_id=OLD.product_id
    AND cur.commitment_id=OLD.commitment_id) THEN
  RAISE EXCEPTION 'Supply commitment withdrawal must remove its Current pointer' USING ERRCODE='23514';
 END IF;
 SELECT * INTO r FROM public.action_receipts
  WHERE tenant_id=OLD.tenant_id AND category_id=OLD.category_id AND product_id=OLD.product_id
   AND operation='ai.run.revert' AND subject_type='agent_run'
   AND actor_id=public.scope_requester() AND requester_id=public.scope_requester()
   AND run_id IS NULL AND agent_run_id IS NULL
   AND xmin::text::bigint=txid_current()%4294967296
   -- The undo must name this very pointer in its own manifest, so no delete can ride
   -- along an undo that kept the commitment (an NPI partial withdrawal declares
   -- foreign results retained and its atom returns before any manifest check).
   AND jsonb_typeof(result->'supply_commitment_changes')='array'
   AND result->'supply_commitment_changes' @> jsonb_build_array(jsonb_build_object(
    'commitment_id',OLD.commitment_id::text,'removed_revision',OLD.revision,'status','withdrawn'))
   AND NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f
    WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)
  ORDER BY created_at DESC LIMIT 1;
 IF r.id IS NULL OR r.confirmation_id IS NULL THEN
  RAISE EXCEPTION 'Supply commitment Current delete requires a same-transaction ai.run.revert receipt that lists it' USING ERRCODE='23514';
 END IF;
 SELECT * INTO c FROM public.confirmations
  WHERE tenant_id=OLD.tenant_id AND id=r.confirmation_id;
 IF c.id IS NULL OR c.consumed IS DISTINCT FROM true
  OR c.operation<>'ai.run.revert' OR c.subject_type<>'agent_run'
  OR c.subject_id<>r.subject_id OR c.actor_id<>r.requester_id THEN
  RAISE EXCEPTION 'Supply commitment withdrawal requires its consumed ai.run.revert confirmation' USING ERRCODE='23514';
 END IF;
 SELECT * INTO ar FROM public.agent_runs
  WHERE tenant_id=OLD.tenant_id AND id=r.subject_id;
 IF ar.id IS NULL OR ar.category_id IS DISTINCT FROM OLD.category_id
  OR ar.product_id IS DISTINCT FROM OLD.product_id
  OR ar.requester_id IS DISTINCT FROM r.requester_id
  OR ar.revert_receipt_id IS DISTINCT FROM r.id
  OR ar.reverted_at IS NULL THEN
  RAISE EXCEPTION 'Supply commitment withdrawal must bind its reverted run' USING ERRCODE='23514';
 END IF;
 SELECT count(*), max(v.revision) INTO v_count, max_rev
  FROM public.supply_commitment_versions v
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
   AND v.commitment_id=OLD.commitment_id;
 SELECT v.id INTO latest_id FROM public.supply_commitment_versions v
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
   AND v.commitment_id=OLD.commitment_id AND v.revision=max_rev;
 SELECT count(*) INTO own_count
  FROM public.supply_commitment_versions v
  JOIN public.action_receipts vr ON vr.tenant_id=v.tenant_id AND vr.id=v.receipt_id
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
   AND v.commitment_id=OLD.commitment_id
   AND vr.operation='supply.commitment.record' AND vr.subject_type='supply_commitment'
   AND vr.subject_id=v.id AND vr.agent_run_id=ar.id
   AND vr.actor_id=ar.writer_id AND vr.requester_id=ar.requester_id
   AND v.actor_id=ar.writer_id AND v.requester_id=ar.requester_id;
 IF v_count<1 OR own_count<>v_count OR max_rev<>OLD.revision OR latest_id IS DISTINCT FROM OLD.version_id
  OR NOT EXISTS(SELECT 1 FROM public.supply_commitment_versions v
   WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
    AND v.commitment_id=OLD.commitment_id AND v.revision=1 AND v.action='create') THEN
  RAISE EXCEPTION 'Supply commitment withdrawal only permits runs that created the commitment with no later versions' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END;
$supply_commitment_undo$
"""

ORIGINALS = "public.revert_originals_consumed(uuid,uuid,jsonb,uuid[])"
ORIGINALS_CHANGES = [
    ("wait_ids uuid[]='{}';", "wait_ids uuid[]='{}'; commitment_ids uuid[]='{}';"),
    (
        "'category.knowledge.add','work.external_wait.record','proposal.item.patch')",
        "'category.knowledge.add','work.external_wait.record','proposal.item.patch','supply.commitment.record')",
    ),
    (
        "(rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch') AND NOT EXISTS",
        "(rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record') AND NOT EXISTS",
    ),
    (
        "   OR (rr.operation='product.definition.item.patch' AND (NOT EXISTS(",
        "   OR (rr.operation='supply.commitment.record' AND NOT EXISTS(SELECT 1 FROM supply_commitment_versions sv WHERE sv.tenant_id=t AND sv.category_id=c AND sv.product_id=ar.product_id AND sv.id=rr.subject_id AND sv.receipt_id=rr.id AND EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(v) WHERE v->>'type'='supply_commitment' AND (v->>'id')::uuid=sv.commitment_id)))\n"
        "   OR (rr.operation='product.definition.item.patch' AND (NOT EXISTS(",
    ),
    (
        "  ELSIF target->>'type'='proposal_item' THEN",
        "  ELSIF target->>'type'='supply_commitment' THEN\n"
        "   -- D982: every version is the run's own, from revision 1 create on.\n"
        "   IF NOT EXISTS(SELECT 1 FROM supply_commitment_versions sv\n"
        "     WHERE sv.tenant_id=t AND sv.category_id=c AND sv.product_id=ar.product_id\n"
        "      AND sv.commitment_id=(target->>'id')::uuid AND sv.revision=1 AND sv.action='create'\n"
        "      AND sv.actor_id=ar.writer_id AND sv.requester_id=ar.requester_id\n"
        "      AND sv.receipt_id=ANY(own_receipts))\n"
        "    OR EXISTS(SELECT 1 FROM supply_commitment_versions sv\n"
        "     WHERE sv.tenant_id=t AND sv.category_id=c AND sv.product_id=ar.product_id\n"
        "      AND sv.commitment_id=(target->>'id')::uuid\n"
        "      AND (sv.actor_id IS DISTINCT FROM ar.writer_id OR sv.requester_id IS DISTINCT FROM ar.requester_id\n"
        "       OR NOT sv.receipt_id=ANY(own_receipts))) THEN RETURN true; END IF;\n"
        "   commitment_ids=array_append(commitment_ids,(target->>'id')::uuid);\n"
        "   ids=ids||ARRAY(SELECT sv.id FROM supply_commitment_versions sv\n"
        "    WHERE sv.tenant_id=t AND sv.category_id=c AND sv.product_id=ar.product_id\n"
        "     AND sv.commitment_id=(target->>'id')::uuid);\n"
        "  ELSIF target->>'type'='proposal_item' THEN",
    ),
    (
        "OR (cardinality(wait_ids)>0 AND public.revert_nested_uuids(payload) && ids)",
        "OR (cardinality(wait_ids)+cardinality(commitment_ids)>0 AND public.revert_nested_uuids(payload) && ids)",
    ),
    (
        " IF cardinality(wait_ids)>0 THEN\n  FOREACH table_name IN ARRAY wait_tables LOOP",
        " IF cardinality(wait_ids)+cardinality(commitment_ids)>0 THEN\n  FOREACH table_name IN ARRAY wait_tables LOOP",
    ),
    (
        "    IF table_name='external_wait_versions' AND (payload->>'wait_id')::uuid=ANY(wait_ids) THEN CONTINUE; END IF;",
        "    IF table_name='external_wait_versions' AND (payload->>'wait_id')::uuid=ANY(wait_ids) THEN CONTINUE; END IF;\n"
        "    IF table_name='supply_commitment_versions' AND (payload->>'commitment_id')::uuid=ANY(commitment_ids) THEN CONTINUE; END IF;",
    ),
]

PREFLIGHT = "public.revert_subjects_consumed(uuid,uuid,jsonb,uuid[])"
PREFLIGHT_CHANGES = [
    (
        "  WHERE target->>'type'='external_wait' AND NOT EXISTS(\n"
        "   SELECT 1 FROM external_wait_currents ew\n"
        "   WHERE ew.tenant_id=t AND ew.category_id=c AND ew.wait_id=(target->>'id')::uuid))",
        "  WHERE (target->>'type'='external_wait' AND NOT EXISTS(\n"
        "   SELECT 1 FROM external_wait_currents ew\n"
        "   WHERE ew.tenant_id=t AND ew.category_id=c AND ew.wait_id=(target->>'id')::uuid))\n"
        "  OR (target->>'type'='supply_commitment' AND NOT EXISTS(\n"
        "   SELECT 1 FROM supply_commitment_currents sc\n"
        "   WHERE sc.tenant_id=t AND sc.category_id=c AND sc.commitment_id=(target->>'id')::uuid)))",
    )
]

ATOM = "public.m3_evidence_run_revert_atom()"
ATOM_CHANGES = [
    (
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch')",
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record')",
    ),
    (
        "receipt.operation NOT IN\n    ('product.definition.item.patch','work.external_wait.record','proposal.item.patch')\n",
        "receipt.operation NOT IN\n    ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record')\n"
        "  UNION ALL SELECT DISTINCT 'supply_commitment',v.commitment_id FROM supply_commitment_versions v\n"
        "   JOIN action_receipts receipt ON receipt.tenant_id=v.tenant_id AND receipt.id=v.receipt_id\n"
        "   WHERE receipt.tenant_id=NEW.tenant_id AND receipt.agent_run_id=NEW.id\n"
        "    AND receipt.operation='supply.commitment.record' AND receipt.subject_id=v.id\n",
    ),
    (
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='proposal.item.patch') THEN",
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='supply.commitment.record') THEN\n"
        "  IF jsonb_typeof(r.result->'supply_commitment_changes') IS DISTINCT FROM 'array'\n"
        "   OR (SELECT jsonb_agg(value ORDER BY value->>'commitment_id')\n"
        "       FROM jsonb_array_elements(r.result->'supply_commitment_changes'))\n"
        "    IS DISTINCT FROM (SELECT jsonb_agg(jsonb_build_object('commitment_id',w.commitment_id,\n"
        "       'removed_revision',w.last_rev,'status','withdrawn') ORDER BY w.commitment_id::text)\n"
        "     FROM (SELECT v.commitment_id,max(v.revision) last_rev FROM supply_commitment_versions v\n"
        "      JOIN action_receipts source ON source.tenant_id=v.tenant_id AND source.id=v.receipt_id\n"
        "      WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id\n"
        "       AND source.operation='supply.commitment.record' GROUP BY v.commitment_id) w)\n"
        "   THEN RAISE EXCEPTION 'supply commitment withdrawal manifest mismatch' USING ERRCODE='23514'; END IF;\n"
        " END IF;\n"
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='proposal.item.patch') THEN",
    ),
    (
        "  ELSIF original.operation='proposal.item.patch' AND original.subject_type='proposal' THEN",
        "  ELSIF original.operation='supply.commitment.record' AND original.subject_type='supply_commitment' THEN\n"
        "   IF NOT EXISTS(SELECT 1 FROM supply_commitment_versions v\n"
        "    WHERE v.tenant_id=NEW.tenant_id AND v.category_id=NEW.category_id\n"
        "     AND v.product_id=NEW.product_id AND v.id=original.subject_id\n"
        "     AND v.revision=original.subject_revision AND v.receipt_id=original.id\n"
        "     AND NOT EXISTS(SELECT 1 FROM supply_commitment_currents sc WHERE sc.tenant_id=v.tenant_id\n"
        "      AND sc.product_id=v.product_id AND sc.commitment_id=v.commitment_id)) THEN\n"
        "    RAISE EXCEPTION 'supply commitment original version was not withdrawn' USING ERRCODE='23514';\n"
        "   END IF;\n"
        "  ELSIF original.operation='proposal.item.patch' AND original.subject_type='proposal' THEN",
    ),
]

RUNTIME = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"


def _apply(signature, changes, forward):
    for old, new in changes if forward else reversed(changes):
        if forward:
            _function(signature, old, new)
        else:
            _function(signature, new, old)


def upgrade():
    ordinary_owner()
    conn = op.get_bind()
    op.execute(f"GRANT DELETE ON public.{TABLE} TO pdos_next_app")
    op.execute(
        f"CREATE POLICY supply_commitment_withdraw ON public.{TABLE} "
        f"FOR DELETE TO pdos_next_app USING({POLICY_PREDICATE})"
    )
    _apply(PROTECT, PROTECT_CHANGES, True)
    conn.exec_driver_sql(WITHDRAW_FUNCTION, execution_options={"no_parameters": True})
    op.execute(f"REVOKE ALL ON FUNCTION public.require_supply_commitment_withdraw() FROM {RUNTIME}")
    op.execute(
        f"CREATE CONSTRAINT TRIGGER supply_commitment_current_withdraw_atom "
        f"AFTER DELETE ON public.{TABLE} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION public.require_supply_commitment_withdraw()"
    )
    _apply(ORIGINALS, ORIGINALS_CHANGES, True)
    _apply(PREFLIGHT, PREFLIGHT_CHANGES, True)
    _apply(ATOM, ATOM_CHANGES, True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    conn = op.get_bind()
    op.execute(
        "LOCK TABLE public.supply_commitment_versions,public.supply_commitment_currents "
        "IN SHARE MODE"
    )
    if conn.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM public.supply_commitment_versions v "
            "WHERE NOT EXISTS(SELECT 1 FROM public.supply_commitment_currents c "
            "WHERE c.tenant_id=v.tenant_id AND c.product_id=v.product_id "
            "AND c.commitment_id=v.commitment_id))"
        )
    ):
        raise RuntimeError("Preserve supply commitments withdrawn by whole-run undo")
    _apply(ATOM, ATOM_CHANGES, False)
    _apply(PREFLIGHT, PREFLIGHT_CHANGES, False)
    _apply(ORIGINALS, ORIGINALS_CHANGES, False)
    op.execute(f"DROP TRIGGER supply_commitment_current_withdraw_atom ON public.{TABLE}")
    op.execute("DROP FUNCTION public.require_supply_commitment_withdraw()")
    _apply(PROTECT, PROTECT_CHANGES, False)
    op.execute(f"DROP POLICY supply_commitment_withdraw ON public.{TABLE}")
    op.execute(f"REVOKE DELETE ON public.{TABLE} FROM pdos_next_app")
    op.execute("SET LOCAL ROLE NONE")
