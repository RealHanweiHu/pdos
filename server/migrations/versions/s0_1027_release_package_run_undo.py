"""D982: whole-run undo of release packages a 小Pai run assembled.

Same shape as supplier commitments (``s0_1025``) and field feedback (``s0_1026``). A
package series is an append-only chain with one live ``release_package_currents`` pointer.
When the requester confirms ``ai.run.revert`` on a run that started a series and alone
continued it, with no decision, disposition or other reference on any of its versions, the
pointer is deleted; versions and receipts stay as history. The release service then lists
and reads such a series as history only, asking ``release_package_series_live`` rather than
reading the pointer: the pointer row's RLS follows the latest version, so a reader who may see
v1 but not v2 would otherwise mistake a live series for an undone one (agy review, finding 1).

Database guards:
- ``pdos_next_app`` gets ``DELETE`` on ``release_package_currents`` under the installed
  ``release_advance`` predicate (category write plus the read scope).
- ``protect_release_current()`` lets ``DELETE`` through only for an active human acting as
  requester with category write access.
- Deferred ``release_current_withdraw_atom`` checks at commit that a same-transaction
  ``ai.run.revert`` receipt, with its consumed confirmation and reverted run, lists this
  pointer in ``release_package_changes``; that the run wrote every version of the series from
  revision 1 on; that no decision or disposition names a version; and that the receipt is
  not an NPI partial withdrawal.
- ``revert_originals_consumed`` learns ``release.package.assemble`` / ``release_package``,
  ``revert_subjects_consumed`` requires the live pointer, and
  ``m3_evidence_run_revert_atom`` requires the ``release_package_changes`` manifest and that
  each original's pointer is gone.
"""

# Exact SQL fragments are matched against the installed functions on upgrade and downgrade.
# ruff: noqa: E501

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1027"
down_revision = "s0_1026"
branch_labels = depends_on = None

TABLE = "release_package_currents"
RUNTIME = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"

PROTECT = "public.protect_release_current()"
PROTECT_CHANGES = [
    (
        "  END IF;\n END IF;\n RAISE EXCEPTION 'Release Current advances one exact package and epoch'",
        "  END IF;\n"
        " ELSIF TG_OP='DELETE' THEN\n"
        "  IF public.scope_actor()=public.scope_requester()\n"
        "   AND public.category_access(OLD.tenant_id,OLD.category_id,true)\n"
        "   AND EXISTS(SELECT 1 FROM public.principals h WHERE h.tenant_id=OLD.tenant_id\n"
        "    AND h.id=public.scope_requester() AND h.kind='human' AND h.active) THEN RETURN OLD; END IF;\n"
        " END IF;\n RAISE EXCEPTION 'Release Current advances one exact package and epoch'",
    )
]

WITHDRAW_FUNCTION = """
CREATE FUNCTION public.require_release_package_withdraw() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $release_package_undo$
DECLARE
 r public.action_receipts;
 ar public.agent_runs;
 c public.confirmations;
 v_count integer;
 own_count integer;
 max_rev integer;
 latest_id uuid;
BEGIN
 IF EXISTS(SELECT 1 FROM public.release_package_currents cur
   WHERE cur.tenant_id=OLD.tenant_id AND cur.product_id=OLD.product_id
    AND cur.series_id=OLD.series_id) THEN
  RAISE EXCEPTION 'Release package withdrawal must remove its Current pointer' USING ERRCODE='23514';
 END IF;
 SELECT * INTO r FROM public.action_receipts
  WHERE tenant_id=OLD.tenant_id AND category_id=OLD.category_id AND product_id=OLD.product_id
   AND operation='ai.run.revert' AND subject_type='agent_run'
   AND actor_id=public.scope_requester() AND requester_id=public.scope_requester()
   AND run_id IS NULL AND agent_run_id IS NULL
   AND xmin::text::bigint=txid_current()%4294967296
   -- The undo must name this very pointer, and an NPI partial withdrawal (which keeps
   -- foreign results and returns before any manifest check) can never delete one.
   AND jsonb_typeof(result->'release_package_changes')='array'
   AND result->'release_package_changes' @> jsonb_build_array(jsonb_build_object(
    'series_id',OLD.series_id::text,'removed_revision',OLD.revision,'status','withdrawn'))
   AND NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f
    WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)
  ORDER BY created_at DESC LIMIT 1;
 IF r.id IS NULL OR r.confirmation_id IS NULL THEN
  RAISE EXCEPTION 'Release package Current delete requires a same-transaction ai.run.revert receipt that lists it' USING ERRCODE='23514';
 END IF;
 SELECT * INTO c FROM public.confirmations
  WHERE tenant_id=OLD.tenant_id AND id=r.confirmation_id;
 IF c.id IS NULL OR c.consumed IS DISTINCT FROM true
  OR c.operation<>'ai.run.revert' OR c.subject_type<>'agent_run'
  OR c.subject_id<>r.subject_id OR c.actor_id<>r.requester_id THEN
  RAISE EXCEPTION 'Release package withdrawal requires its consumed ai.run.revert confirmation' USING ERRCODE='23514';
 END IF;
 SELECT * INTO ar FROM public.agent_runs
  WHERE tenant_id=OLD.tenant_id AND id=r.subject_id;
 IF ar.id IS NULL OR ar.category_id IS DISTINCT FROM OLD.category_id
  OR ar.product_id IS DISTINCT FROM OLD.product_id
  OR ar.requester_id IS DISTINCT FROM r.requester_id
  OR ar.revert_receipt_id IS DISTINCT FROM r.id
  OR ar.reverted_at IS NULL THEN
  RAISE EXCEPTION 'Release package withdrawal must bind its reverted run' USING ERRCODE='23514';
 END IF;
 SELECT count(*), max(v.revision) INTO v_count, max_rev
  FROM public.release_packages v
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id AND v.series_id=OLD.series_id;
 SELECT v.id INTO latest_id FROM public.release_packages v
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
   AND v.series_id=OLD.series_id AND v.revision=max_rev;
 SELECT count(*) INTO own_count
  FROM public.release_packages v
  JOIN public.action_receipts vr ON vr.tenant_id=v.tenant_id AND vr.id=v.receipt_id
  WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id AND v.series_id=OLD.series_id
   AND vr.operation='release.package.assemble' AND vr.subject_type='release_package'
   AND vr.subject_id=v.id AND vr.agent_run_id=ar.id
   AND vr.actor_id=ar.writer_id AND vr.requester_id=ar.requester_id
   AND v.actor_id=ar.writer_id AND v.requester_id=ar.requester_id;
 IF v_count<1 OR own_count<>v_count OR max_rev<>OLD.revision OR latest_id IS DISTINCT FROM OLD.version_id
  OR NOT EXISTS(SELECT 1 FROM public.release_packages v
   WHERE v.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id
    AND v.series_id=OLD.series_id AND v.revision=1)
  OR EXISTS(SELECT 1 FROM public.release_decisions d JOIN public.release_packages v
    ON v.tenant_id=d.tenant_id AND v.id=d.package_id
   WHERE d.tenant_id=OLD.tenant_id AND v.product_id=OLD.product_id AND v.series_id=OLD.series_id)
  OR EXISTS(SELECT 1 FROM public.release_dispositions x JOIN public.release_packages v
    ON v.tenant_id=x.tenant_id AND v.id=x.target_id
   WHERE x.tenant_id=OLD.tenant_id AND x.target_kind='release_package'
    AND v.product_id=OLD.product_id AND v.series_id=OLD.series_id) THEN
  RAISE EXCEPTION 'Release package withdrawal only permits a run-started series nobody continued or decided' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END;
$release_package_undo$
"""

SERIES_LIVE = """
CREATE FUNCTION public.release_package_series_live(t uuid, c uuid, p uuid, s uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $release_series_live$
 SELECT public.category_access(t,c)
  AND EXISTS(SELECT 1 FROM public.release_package_currents cur
   WHERE cur.tenant_id=t AND cur.category_id=c AND cur.product_id=p AND cur.series_id=s)
$release_series_live$
"""

ORIGINALS = "public.revert_originals_consumed(uuid,uuid,jsonb,uuid[])"
ORIGINALS_CHANGES = [
    ("feedback_ids uuid[]='{}';", "feedback_ids uuid[]='{}'; series_ids uuid[]='{}';"),
    (
        "'proposal.item.patch','supply.commitment.record','field.feedback.create')\n",
        "'proposal.item.patch','supply.commitment.record','field.feedback.create','release.package.assemble')\n",
    ),
    (
        "'proposal.item.patch','supply.commitment.record','field.feedback.create') AND NOT EXISTS",
        "'proposal.item.patch','supply.commitment.record','field.feedback.create','release.package.assemble') AND NOT EXISTS",
    ),
    (
        "   OR (rr.operation='field.feedback.create' AND NOT EXISTS(",
        "   OR (rr.operation='release.package.assemble' AND NOT EXISTS(SELECT 1 FROM release_packages pv WHERE pv.tenant_id=t AND pv.category_id=c AND pv.product_id=ar.product_id AND pv.id=rr.subject_id AND pv.receipt_id=rr.id AND EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(v) WHERE v->>'type'='release_package' AND (v->>'id')::uuid=pv.series_id)))\n"
        "   OR (rr.operation='field.feedback.create' AND NOT EXISTS(",
    ),
    (
        "  ELSIF target->>'type'='field_feedback' THEN",
        "  ELSIF target->>'type'='release_package' THEN\n"
        "   -- D982: every version is the run's own from revision 1, and nobody decided on it.\n"
        "   IF NOT EXISTS(SELECT 1 FROM release_packages pv\n"
        "     WHERE pv.tenant_id=t AND pv.category_id=c AND pv.product_id=ar.product_id\n"
        "      AND pv.series_id=(target->>'id')::uuid AND pv.revision=1\n"
        "      AND pv.actor_id=ar.writer_id AND pv.requester_id=ar.requester_id\n"
        "      AND pv.receipt_id=ANY(own_receipts))\n"
        "    OR EXISTS(SELECT 1 FROM release_packages pv\n"
        "     WHERE pv.tenant_id=t AND pv.category_id=c AND pv.product_id=ar.product_id\n"
        "      AND pv.series_id=(target->>'id')::uuid\n"
        "      AND (pv.actor_id IS DISTINCT FROM ar.writer_id OR pv.requester_id IS DISTINCT FROM ar.requester_id\n"
        "       OR NOT pv.receipt_id=ANY(own_receipts)))\n"
        "    OR EXISTS(SELECT 1 FROM release_decisions d JOIN release_packages pv ON pv.tenant_id=d.tenant_id AND pv.id=d.package_id\n"
        "     WHERE d.tenant_id=t AND pv.series_id=(target->>'id')::uuid)\n"
        "    OR EXISTS(SELECT 1 FROM release_dispositions x JOIN release_packages pv ON pv.tenant_id=x.tenant_id AND pv.id=x.target_id\n"
        "     WHERE x.tenant_id=t AND x.target_kind='release_package' AND pv.series_id=(target->>'id')::uuid) THEN RETURN true; END IF;\n"
        "   series_ids=array_append(series_ids,(target->>'id')::uuid);\n"
        "   ids=ids||ARRAY(SELECT pv.id FROM release_packages pv\n"
        "    WHERE pv.tenant_id=t AND pv.category_id=c AND pv.series_id=(target->>'id')::uuid);\n"
        "  ELSIF target->>'type'='field_feedback' THEN",
    ),
    (
        "OR (cardinality(wait_ids)+cardinality(commitment_ids)+cardinality(feedback_ids)>0 AND public.revert_nested_uuids(payload) && ids)",
        "OR (cardinality(wait_ids)+cardinality(commitment_ids)+cardinality(feedback_ids)+cardinality(series_ids)>0 AND public.revert_nested_uuids(payload) && ids)",
    ),
    (
        " IF cardinality(wait_ids)+cardinality(commitment_ids)+cardinality(feedback_ids)>0 THEN\n",
        " IF cardinality(wait_ids)+cardinality(commitment_ids)+cardinality(feedback_ids)+cardinality(series_ids)>0 THEN\n",
    ),
    (
        "    IF table_name='field_feedback_versions' AND (payload->>'feedback_id')::uuid=ANY(feedback_ids) THEN CONTINUE; END IF;",
        "    IF table_name='field_feedback_versions' AND (payload->>'feedback_id')::uuid=ANY(feedback_ids) THEN CONTINUE; END IF;\n"
        "    IF table_name='release_packages' AND (payload->>'series_id')::uuid=ANY(series_ids) THEN CONTINUE; END IF;",
    ),
]

PREFLIGHT = "public.revert_subjects_consumed(uuid,uuid,jsonb,uuid[])"
PREFLIGHT_CHANGES = [
    (
        "fc.feedback_id=(target->>'id')::uuid)))",
        "fc.feedback_id=(target->>'id')::uuid))\n"
        "  OR (target->>'type'='release_package' AND NOT EXISTS(\n"
        "   SELECT 1 FROM release_package_currents rc\n"
        "   WHERE rc.tenant_id=t AND rc.category_id=c AND rc.series_id=(target->>'id')::uuid)))",
    )
]

ATOM = "public.m3_evidence_run_revert_atom()"
ATOM_CHANGES = [
    (
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record','field.feedback.create')",
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record','proposal.item.patch','supply.commitment.record','field.feedback.create','release.package.assemble')",
    ),
    (
        "'proposal.item.patch','supply.commitment.record','field.feedback.create')\n  UNION ALL SELECT DISTINCT 'field_feedback'",
        "'proposal.item.patch','supply.commitment.record','field.feedback.create','release.package.assemble')\n"
        "  UNION ALL SELECT DISTINCT 'release_package',v.series_id FROM release_packages v\n"
        "   JOIN action_receipts receipt ON receipt.tenant_id=v.tenant_id AND receipt.id=v.receipt_id\n"
        "   WHERE receipt.tenant_id=NEW.tenant_id AND receipt.agent_run_id=NEW.id\n"
        "    AND receipt.operation='release.package.assemble' AND receipt.subject_id=v.id\n"
        "  UNION ALL SELECT DISTINCT 'field_feedback'",
    ),
    (
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='field.feedback.create') THEN",
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='release.package.assemble') THEN\n"
        "  IF jsonb_typeof(r.result->'release_package_changes') IS DISTINCT FROM 'array'\n"
        "   OR (SELECT jsonb_agg(value ORDER BY value->>'series_id')\n"
        "       FROM jsonb_array_elements(r.result->'release_package_changes'))\n"
        "    IS DISTINCT FROM (SELECT jsonb_agg(jsonb_build_object('series_id',w.series_id,\n"
        "       'removed_revision',w.last_rev,'status','withdrawn') ORDER BY w.series_id::text)\n"
        "     FROM (SELECT v.series_id,max(v.revision) last_rev FROM release_packages v\n"
        "      JOIN action_receipts source ON source.tenant_id=v.tenant_id AND source.id=v.receipt_id\n"
        "      WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id\n"
        "       AND source.operation='release.package.assemble' GROUP BY v.series_id) w)\n"
        "   THEN RAISE EXCEPTION 'release package withdrawal manifest mismatch' USING ERRCODE='23514'; END IF;\n"
        " END IF;\n"
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='field.feedback.create') THEN",
    ),
    (
        "  ELSIF original.operation='field.feedback.create' AND original.subject_type='field_feedback' THEN",
        "  ELSIF original.operation='release.package.assemble' AND original.subject_type='release_package' THEN\n"
        "   IF NOT EXISTS(SELECT 1 FROM release_packages v\n"
        "    WHERE v.tenant_id=NEW.tenant_id AND v.category_id=NEW.category_id\n"
        "     AND v.product_id=NEW.product_id AND v.id=original.subject_id\n"
        "     AND v.revision=original.subject_revision AND v.receipt_id=original.id\n"
        "     AND NOT EXISTS(SELECT 1 FROM release_package_currents rc WHERE rc.tenant_id=v.tenant_id\n"
        "      AND rc.product_id=v.product_id AND rc.series_id=v.series_id)) THEN\n"
        "    RAISE EXCEPTION 'release package original version was not withdrawn' USING ERRCODE='23514';\n"
        "   END IF;\n"
        "  ELSIF original.operation='field.feedback.create' AND original.subject_type='field_feedback' THEN",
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
            "AND tablename=:t AND policyname='release_advance'"
        ),
        {"t": TABLE},
    )
    if not predicate:
        raise RuntimeError("Unexpected release_package_currents policies")
    op.execute(f"GRANT DELETE ON public.{TABLE} TO pdos_next_app")
    conn.exec_driver_sql(
        f"CREATE POLICY release_withdraw ON public.{TABLE} FOR DELETE TO pdos_next_app "
        f"USING({predicate})",
        execution_options={"no_parameters": True},
    )
    _apply(PROTECT, PROTECT_CHANGES, True)
    conn.exec_driver_sql(SERIES_LIVE, execution_options={"no_parameters": True})
    op.execute(
        "REVOKE ALL ON FUNCTION public.release_package_series_live(uuid,uuid,uuid,uuid) "
        f"FROM {RUNTIME}"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.release_package_series_live(uuid,uuid,uuid,uuid) "
        "TO pdos_next_app"
    )
    conn.exec_driver_sql(WITHDRAW_FUNCTION, execution_options={"no_parameters": True})
    op.execute(f"REVOKE ALL ON FUNCTION public.require_release_package_withdraw() FROM {RUNTIME}")
    op.execute(
        f"CREATE CONSTRAINT TRIGGER release_current_withdraw_atom "
        f"AFTER DELETE ON public.{TABLE} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION public.require_release_package_withdraw()"
    )
    _apply(ORIGINALS, ORIGINALS_CHANGES, True)
    _apply(PREFLIGHT, PREFLIGHT_CHANGES, True)
    _apply(ATOM, ATOM_CHANGES, True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    conn = op.get_bind()
    op.execute("LOCK TABLE public.release_packages,public.release_package_currents IN SHARE MODE")
    if conn.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM public.release_packages v "
            "WHERE NOT EXISTS(SELECT 1 FROM public.release_package_currents c "
            "WHERE c.tenant_id=v.tenant_id AND c.product_id=v.product_id "
            "AND c.series_id=v.series_id))"
        )
    ):
        raise RuntimeError("Preserve release packages withdrawn by whole-run undo")
    _apply(ATOM, ATOM_CHANGES, False)
    _apply(PREFLIGHT, PREFLIGHT_CHANGES, False)
    _apply(ORIGINALS, ORIGINALS_CHANGES, False)
    op.execute(f"DROP TRIGGER release_current_withdraw_atom ON public.{TABLE}")
    op.execute("DROP FUNCTION public.require_release_package_withdraw()")
    op.execute("DROP FUNCTION public.release_package_series_live(uuid,uuid,uuid,uuid)")
    _apply(PROTECT, PROTECT_CHANGES, False)
    op.execute(f"DROP POLICY release_withdraw ON public.{TABLE}")
    op.execute(f"REVOKE DELETE ON public.{TABLE} FROM pdos_next_app")
    op.execute("SET LOCAL ROLE NONE")
