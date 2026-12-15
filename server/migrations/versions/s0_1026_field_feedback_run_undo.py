"""D982: whole-run undo of field feedback a 小Pai run created.

Same shape as supplier commitments (``s0_1025``). 小Pai writes only revision 1
(``field.feedback.create``); location, actions and follow-up links are confirmed steps a
named person takes. When the requester confirms ``ai.run.revert`` on a run that created
feedback nobody continued or referenced, its ``field_feedback_currents`` pointer is
deleted; versions and receipts stay as history. Field feedback can be category-level, so
every product comparison here is ``IS NOT DISTINCT FROM``.

Database guards:
- ``pdos_next_app`` gets ``DELETE`` on ``field_feedback_currents`` under the installed
  ``field_advance`` predicate (category write plus the read scope).
- ``protect_field_current()`` lets ``DELETE`` through only for an active human acting as
  requester with category write access.
- Deferred ``field_current_withdraw_atom`` checks at commit that a same-transaction
  ``ai.run.revert`` receipt, with its consumed confirmation and reverted run, lists this
  pointer in ``field_feedback_changes``; that the run wrote revision 1 and nothing else
  exists for the feedback (no later version, no response); and that the receipt is not an
  NPI partial withdrawal.
- ``revert_originals_consumed`` learns ``field.feedback.create`` / ``field_feedback``,
  ``revert_subjects_consumed`` requires the live pointer, and
  ``m3_evidence_run_revert_atom`` requires the ``field_feedback_changes`` manifest and that
  each original's pointer is gone.
"""

# Exact SQL fragments are matched against the installed functions on upgrade and downgrade.
# ruff: noqa: E501

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1026"
down_revision = "s0_1025"
branch_labels = depends_on = None

TABLE = "field_feedback_currents"
RUNTIME = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"

PROTECT = "public.protect_field_current()"
PROTECT_CHANGES = [
    (
        " THEN RETURN NEW; END IF;\n RAISE EXCEPTION 'Field Current requires an exact single-step location CAS'",
        " THEN RETURN NEW;\n"
        " ELSIF TG_OP='DELETE' AND public.scope_actor()=public.scope_requester()\n"
        "  AND public.category_access(OLD.tenant_id,OLD.category_id,true)\n"
        "  AND EXISTS(SELECT 1 FROM public.principals h WHERE h.tenant_id=OLD.tenant_id\n"
        "   AND h.id=public.scope_requester() AND h.kind='human' AND h.active) THEN RETURN OLD;\n"
        " END IF;\n RAISE EXCEPTION 'Field Current requires an exact single-step location CAS'",
    )
]

WITHDRAW_FUNCTION = """
CREATE FUNCTION public.require_field_feedback_withdraw() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $field_feedback_undo$
DECLARE
 r public.action_receipts;
 ar public.agent_runs;
 c public.confirmations;
BEGIN
 IF EXISTS(SELECT 1 FROM public.field_feedback_currents cur
   WHERE cur.tenant_id=OLD.tenant_id AND cur.category_id=OLD.category_id
    AND cur.feedback_id=OLD.feedback_id) THEN
  RAISE EXCEPTION 'Field feedback withdrawal must remove its Current pointer' USING ERRCODE='23514';
 END IF;
 SELECT * INTO r FROM public.action_receipts
  WHERE tenant_id=OLD.tenant_id AND category_id=OLD.category_id
   AND product_id IS NOT DISTINCT FROM OLD.product_id
   AND operation='ai.run.revert' AND subject_type='agent_run'
   AND actor_id=public.scope_requester() AND requester_id=public.scope_requester()
   AND run_id IS NULL AND agent_run_id IS NULL
   AND xmin::text::bigint=txid_current()%4294967296
   -- The undo must name this very pointer, and an NPI partial withdrawal (which keeps
   -- foreign results and returns before any manifest check) can never delete one.
   AND jsonb_typeof(result->'field_feedback_changes')='array'
   AND result->'field_feedback_changes' @> jsonb_build_array(jsonb_build_object(
    'feedback_id',OLD.feedback_id::text,'removed_revision',OLD.revision,'status','withdrawn'))
   AND NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f
    WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)
  ORDER BY created_at DESC LIMIT 1;
 IF r.id IS NULL OR r.confirmation_id IS NULL THEN
  RAISE EXCEPTION 'Field feedback Current delete requires a same-transaction ai.run.revert receipt that lists it' USING ERRCODE='23514';
 END IF;
 SELECT * INTO c FROM public.confirmations
  WHERE tenant_id=OLD.tenant_id AND id=r.confirmation_id;
 IF c.id IS NULL OR c.consumed IS DISTINCT FROM true
  OR c.operation<>'ai.run.revert' OR c.subject_type<>'agent_run'
  OR c.subject_id<>r.subject_id OR c.actor_id<>r.requester_id THEN
  RAISE EXCEPTION 'Field feedback withdrawal requires its consumed ai.run.revert confirmation' USING ERRCODE='23514';
 END IF;
 SELECT * INTO ar FROM public.agent_runs
  WHERE tenant_id=OLD.tenant_id AND id=r.subject_id;
 IF ar.id IS NULL OR ar.category_id IS DISTINCT FROM OLD.category_id
  OR ar.product_id IS DISTINCT FROM OLD.product_id
  OR ar.requester_id IS DISTINCT FROM r.requester_id
  OR ar.revert_receipt_id IS DISTINCT FROM r.id
  OR ar.reverted_at IS NULL THEN
  RAISE EXCEPTION 'Field feedback withdrawal must bind its reverted run' USING ERRCODE='23514';
 END IF;
 IF OLD.revision<>1
  OR NOT EXISTS(SELECT 1 FROM public.field_feedback_versions v
   JOIN public.action_receipts vr ON vr.tenant_id=v.tenant_id AND vr.id=v.receipt_id
   WHERE v.tenant_id=OLD.tenant_id AND v.category_id=OLD.category_id
    AND v.feedback_id=OLD.feedback_id AND v.id=OLD.version_id AND v.revision=1
    AND v.operation='field.feedback.create'
    AND v.actor_id=ar.writer_id AND v.requester_id=ar.requester_id
    AND vr.operation='field.feedback.create' AND vr.subject_type='field_feedback'
    AND vr.subject_id=v.id AND vr.agent_run_id=ar.id
    AND vr.actor_id=ar.writer_id AND vr.requester_id=ar.requester_id)
  OR EXISTS(SELECT 1 FROM public.field_feedback_versions v
   WHERE v.tenant_id=OLD.tenant_id AND v.category_id=OLD.category_id
    AND v.feedback_id=OLD.feedback_id AND v.revision>1)
  OR EXISTS(SELECT 1 FROM public.field_response_records x
   WHERE x.tenant_id=OLD.tenant_id AND x.category_id=OLD.category_id
    AND x.feedback_id=OLD.feedback_id) THEN
  RAISE EXCEPTION 'Field feedback withdrawal only permits a run-created feedback nobody continued' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END;
$field_feedback_undo$
"""

ORIGINALS = "public.revert_originals_consumed(uuid,uuid,jsonb,uuid[])"
ORIGINALS_CHANGES = [
    ("commitment_ids uuid[]='{}';", "commitment_ids uuid[]='{}'; feedback_ids uuid[]='{}';"),
    (
        "'category.knowledge.add','work.external_wait.record','proposal.item.patch','supply.commitment.record')",
        "'category.knowledge.add','work.external_wait.record','proposal.item.patch','supply.commitment.record','field.feedback.create')",
    ),
    (
        "(rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record') AND NOT EXISTS",
        "(rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record','field.feedback.create') AND NOT EXISTS",
    ),
    (
        "   OR (rr.operation='supply.commitment.record' AND NOT EXISTS(",
        "   OR (rr.operation='field.feedback.create' AND NOT EXISTS(SELECT 1 FROM field_feedback_versions fv WHERE fv.tenant_id=t AND fv.category_id=c AND fv.product_id IS NOT DISTINCT FROM ar.product_id AND fv.id=rr.subject_id AND fv.receipt_id=rr.id AND fv.revision=1 AND EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(v) WHERE v->>'type'='field_feedback' AND (v->>'id')::uuid=fv.feedback_id)))\n"
        "   OR (rr.operation='supply.commitment.record' AND NOT EXISTS(",
    ),
    (
        "  ELSIF target->>'type'='supply_commitment' THEN",
        "  ELSIF target->>'type'='field_feedback' THEN\n"
        "   -- D982: the run created revision 1; no later version or response exists.\n"
        "   IF NOT EXISTS(SELECT 1 FROM field_feedback_versions fv\n"
        "     WHERE fv.tenant_id=t AND fv.category_id=c AND fv.product_id IS NOT DISTINCT FROM ar.product_id\n"
        "      AND fv.feedback_id=(target->>'id')::uuid AND fv.revision=1 AND fv.operation='field.feedback.create'\n"
        "      AND fv.actor_id=ar.writer_id AND fv.requester_id=ar.requester_id\n"
        "      AND fv.receipt_id=ANY(own_receipts))\n"
        "    OR EXISTS(SELECT 1 FROM field_feedback_versions fv\n"
        "     WHERE fv.tenant_id=t AND fv.category_id=c AND fv.feedback_id=(target->>'id')::uuid\n"
        "      AND NOT fv.receipt_id=ANY(own_receipts))\n"
        "    OR EXISTS(SELECT 1 FROM field_response_records x\n"
        "     WHERE x.tenant_id=t AND x.category_id=c AND x.feedback_id=(target->>'id')::uuid) THEN RETURN true; END IF;\n"
        "   feedback_ids=array_append(feedback_ids,(target->>'id')::uuid);\n"
        "   ids=ids||ARRAY(SELECT fv.id FROM field_feedback_versions fv\n"
        "    WHERE fv.tenant_id=t AND fv.category_id=c AND fv.feedback_id=(target->>'id')::uuid);\n"
        "  ELSIF target->>'type'='supply_commitment' THEN",
    ),
    (
        "OR (cardinality(wait_ids)+cardinality(commitment_ids)>0 AND public.revert_nested_uuids(payload) && ids)",
        "OR (cardinality(wait_ids)+cardinality(commitment_ids)+cardinality(feedback_ids)>0 AND public.revert_nested_uuids(payload) && ids)",
    ),
    (
        " IF cardinality(wait_ids)+cardinality(commitment_ids)>0 THEN\n",
        " IF cardinality(wait_ids)+cardinality(commitment_ids)+cardinality(feedback_ids)>0 THEN\n",
    ),
    (
        "    IF table_name='supply_commitment_versions' AND (payload->>'commitment_id')::uuid=ANY(commitment_ids) THEN CONTINUE; END IF;",
        "    IF table_name='supply_commitment_versions' AND (payload->>'commitment_id')::uuid=ANY(commitment_ids) THEN CONTINUE; END IF;\n"
        "    IF table_name='field_feedback_versions' AND (payload->>'feedback_id')::uuid=ANY(feedback_ids) THEN CONTINUE; END IF;",
    ),
]

PREFLIGHT = "public.revert_subjects_consumed(uuid,uuid,jsonb,uuid[])"
PREFLIGHT_CHANGES = [
    (
        "sc.commitment_id=(target->>'id')::uuid)))",
        "sc.commitment_id=(target->>'id')::uuid))\n"
        "  OR (target->>'type'='field_feedback' AND NOT EXISTS(\n"
        "   SELECT 1 FROM field_feedback_currents fc\n"
        "   WHERE fc.tenant_id=t AND fc.category_id=c AND fc.feedback_id=(target->>'id')::uuid)))",
    )
]

ATOM = "public.m3_evidence_run_revert_atom()"
ATOM_CHANGES = [
    (
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record')",
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record','field.feedback.create')",
    ),
    (
        "'proposal.item.patch','supply.commitment.record')\n  UNION ALL SELECT DISTINCT 'supply_commitment'",
        "'proposal.item.patch','supply.commitment.record','field.feedback.create')\n"
        "  UNION ALL SELECT DISTINCT 'field_feedback',v.feedback_id FROM field_feedback_versions v\n"
        "   JOIN action_receipts receipt ON receipt.tenant_id=v.tenant_id AND receipt.id=v.receipt_id\n"
        "   WHERE receipt.tenant_id=NEW.tenant_id AND receipt.agent_run_id=NEW.id\n"
        "    AND receipt.operation='field.feedback.create' AND receipt.subject_id=v.id\n"
        "  UNION ALL SELECT DISTINCT 'supply_commitment'",
    ),
    (
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='supply.commitment.record') THEN",
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='field.feedback.create') THEN\n"
        "  IF jsonb_typeof(r.result->'field_feedback_changes') IS DISTINCT FROM 'array'\n"
        "   OR (SELECT jsonb_agg(value ORDER BY value->>'feedback_id')\n"
        "       FROM jsonb_array_elements(r.result->'field_feedback_changes'))\n"
        "    IS DISTINCT FROM (SELECT jsonb_agg(jsonb_build_object('feedback_id',v.feedback_id,\n"
        "       'removed_revision',v.revision,'status','withdrawn') ORDER BY v.feedback_id::text)\n"
        "     FROM field_feedback_versions v\n"
        "      JOIN action_receipts source ON source.tenant_id=v.tenant_id AND source.id=v.receipt_id\n"
        "      WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id\n"
        "       AND source.operation='field.feedback.create')\n"
        "   THEN RAISE EXCEPTION 'field feedback withdrawal manifest mismatch' USING ERRCODE='23514'; END IF;\n"
        " END IF;\n"
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='supply.commitment.record') THEN",
    ),
    (
        "  ELSIF original.operation='supply.commitment.record' AND original.subject_type='supply_commitment' THEN",
        "  ELSIF original.operation='field.feedback.create' AND original.subject_type='field_feedback' THEN\n"
        "   IF NOT EXISTS(SELECT 1 FROM field_feedback_versions v\n"
        "    WHERE v.tenant_id=NEW.tenant_id AND v.category_id=NEW.category_id\n"
        "     AND v.product_id IS NOT DISTINCT FROM NEW.product_id AND v.id=original.subject_id\n"
        "     AND v.revision=original.subject_revision AND v.receipt_id=original.id\n"
        "     AND NOT EXISTS(SELECT 1 FROM field_feedback_currents fc WHERE fc.tenant_id=v.tenant_id\n"
        "      AND fc.category_id=v.category_id AND fc.feedback_id=v.feedback_id)) THEN\n"
        "    RAISE EXCEPTION 'field feedback original version was not withdrawn' USING ERRCODE='23514';\n"
        "   END IF;\n"
        "  ELSIF original.operation='supply.commitment.record' AND original.subject_type='supply_commitment' THEN",
    ),
]


def _apply(signature, changes, forward):
    for old, new in changes if forward else reversed(changes):
        if forward:
            _function(signature, old, new)
        else:
            _function(signature, new, old)


def upgrade():
    ordinary_owner()
    conn = op.get_bind()
    # Delete under exactly the scope that may advance the pointer (category write + read).
    predicate = conn.scalar(
        text(
            "SELECT qual FROM pg_policies WHERE schemaname='public' "
            "AND tablename=:t AND policyname='field_advance'"
        ),
        {"t": TABLE},
    )
    if not predicate:
        raise RuntimeError("Unexpected field_feedback_currents policies")
    op.execute(f"GRANT DELETE ON public.{TABLE} TO pdos_next_app")
    conn.exec_driver_sql(
        f"CREATE POLICY field_withdraw ON public.{TABLE} FOR DELETE TO pdos_next_app "
        f"USING({predicate})",
        execution_options={"no_parameters": True},
    )
    _apply(PROTECT, PROTECT_CHANGES, True)
    conn.exec_driver_sql(WITHDRAW_FUNCTION, execution_options={"no_parameters": True})
    op.execute(f"REVOKE ALL ON FUNCTION public.require_field_feedback_withdraw() FROM {RUNTIME}")
    op.execute(
        f"CREATE CONSTRAINT TRIGGER field_current_withdraw_atom "
        f"AFTER DELETE ON public.{TABLE} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION public.require_field_feedback_withdraw()"
    )
    _apply(ORIGINALS, ORIGINALS_CHANGES, True)
    _apply(PREFLIGHT, PREFLIGHT_CHANGES, True)
    _apply(ATOM, ATOM_CHANGES, True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    conn = op.get_bind()
    op.execute(
        "LOCK TABLE public.field_feedback_versions,public.field_feedback_currents IN SHARE MODE"
    )
    if conn.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM public.field_feedback_versions v "
            "WHERE NOT EXISTS(SELECT 1 FROM public.field_feedback_currents c "
            "WHERE c.tenant_id=v.tenant_id AND c.category_id=v.category_id "
            "AND c.feedback_id=v.feedback_id))"
        )
    ):
        raise RuntimeError("Preserve field feedback withdrawn by whole-run undo")
    _apply(ATOM, ATOM_CHANGES, False)
    _apply(PREFLIGHT, PREFLIGHT_CHANGES, False)
    _apply(ORIGINALS, ORIGINALS_CHANGES, False)
    op.execute(f"DROP TRIGGER field_current_withdraw_atom ON public.{TABLE}")
    op.execute("DROP FUNCTION public.require_field_feedback_withdraw()")
    _apply(PROTECT, PROTECT_CHANGES, False)
    op.execute(f"DROP POLICY field_withdraw ON public.{TABLE}")
    op.execute(f"REVOKE DELETE ON public.{TABLE} FROM pdos_next_app")
    op.execute("SET LOCAL ROLE NONE")
