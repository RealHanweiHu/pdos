"""D982 / P282: whole-run undo keeps the run's public web snapshots and says so.

A ``public_web_snapshots`` row is an immutable public reference (P120): not even the named
``evidence.source.withdraw`` covers it. A run that registered one used to be refused whole
(``KNOWN_GAPS``), together with every claim, link, knowledge entry or draft it derived. Now
``ai.run.revert`` reverts everything else and keeps the snapshot, listing each one in the
receipt's ``kept_public_snapshots`` manifest (``receipt_id``, ``snapshot_id``,
``reason_code='immutable_public_snapshot'``, a non-empty ``reason``).

Database guards (agy design review):
- ``revert_originals_consumed`` admits ``research.snapshot.register`` receipts bound to the
  run's own registered row (also when the requester adopted the run's snapshot candidate),
  keeps them out of the consumed-target scan (someone citing the kept snapshot later does not
  block the undo), and refuses a run whose only receipts are snapshots: nothing would be
  reverted.
- ``m3_evidence_run_revert_atom`` now also wakes for such runs (a snapshot plus category
  knowledge used to skip the whole atom), requires the manifest to list exactly the run's
  snapshot receipts (and nothing on a run without any), and checks each kept row.
"""

# Exact SQL fragments are matched against the installed functions on upgrade and downgrade.
# ruff: noqa: E501

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1029"
down_revision = "s0_1028"
branch_labels = depends_on = None

ORIGINALS = "public.revert_originals_consumed(uuid,uuid,jsonb,uuid[])"
ORIGINALS_CHANGES = [
    (
        "   OR NOT (rr.actor_id=ar.writer_id OR (rr.actor_id=ar.requester_id AND rr.operation='evidence.claim.record'",
        "   OR NOT (rr.actor_id=ar.writer_id\n"
        "    OR (rr.actor_id=ar.requester_id AND rr.operation='research.snapshot.register'\n"
        "     AND rr.result->>'prepared_by_run_id'=ar.id::text AND rr.confirmation_id IS NOT NULL\n"
        "     AND EXISTS(SELECT 1 FROM confirmations cp WHERE cp.tenant_id=t AND cp.id=rr.confirmation_id\n"
        "      AND cp.actor_id=ar.requester_id AND cp.category_id=c AND cp.operation='research.snapshot.register'\n"
        "      AND cp.consumed AND cp.snapshot->>'registered_by_run_id'=ar.id::text\n"
        "      AND cp.snapshot->>'snapshot_id'=rr.subject_id::text)\n"
        "     AND EXISTS(SELECT 1 FROM agent_run_events ev WHERE ev.tenant_id=t AND ev.run_id=ar.id\n"
        "      AND ev.body->>'type'='snapshot_candidate_adopted' AND ev.body->>'receipt_id'=rr.id::text))\n"
        "    OR (rr.actor_id=ar.requester_id AND rr.operation='evidence.claim.record'",
    ),
    (
        "'field.feedback.create','release.package.assemble')\n",
        "'field.feedback.create','release.package.assemble','research.snapshot.register')\n",
    ),
    (
        "'field.feedback.create','release.package.assemble') AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(targets)",
        "'field.feedback.create','release.package.assemble','research.snapshot.register') AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(targets)",
    ),
    (
        "   OR (rr.operation='release.package.assemble' AND NOT EXISTS(",
        "   OR (rr.operation='research.snapshot.register' AND (rr.subject_type IS DISTINCT FROM 'public_web_snapshot'\n"
        "    OR rr.subject_revision IS DISTINCT FROM 1 OR NOT EXISTS(SELECT 1 FROM public_web_snapshots ws\n"
        "     WHERE ws.tenant_id=t AND ws.category_id=c AND ws.id=rr.subject_id AND ws.receipt_id=rr.id\n"
        "      AND ws.registered_by_run_id=ar.id AND ws.owner_id=ar.requester_id)))\n"
        "   OR (rr.operation='release.package.assemble' AND NOT EXISTS(",
    ),
    (
        " IF (SELECT count(*) FROM action_receipts r WHERE r.id=ANY(own_receipts))<>cardinality(own_receipts) THEN RETURN true; END IF;",
        " IF (SELECT count(*) FROM action_receipts r WHERE r.id=ANY(own_receipts))<>cardinality(own_receipts) THEN RETURN true; END IF;\n"
        " -- P282: kept snapshots alone are nothing to undo.\n"
        " IF NOT EXISTS(SELECT 1 FROM action_receipts r WHERE r.tenant_id=t AND r.id=ANY(own_receipts)\n"
        "   AND r.operation<>'research.snapshot.register') THEN RETURN true; END IF;",
    ),
]

KEPT = "CASE WHEN jsonb_typeof(r.result->'kept_public_snapshots')='array' THEN r.result->'kept_public_snapshots' ELSE '[]'::jsonb END"

ATOM = "public.m3_evidence_run_revert_atom()"
ATOM_CHANGES = [
    (
        "'field.feedback.create','release.package.assemble')) THEN RETURN NULL; END IF;",
        "'field.feedback.create','release.package.assemble','research.snapshot.register')) THEN RETURN NULL; END IF;",
    ),
    (
        "'field.feedback.create','release.package.assemble')\n  UNION ALL SELECT DISTINCT 'release_package'",
        "'field.feedback.create','release.package.assemble','research.snapshot.register')\n  UNION ALL SELECT DISTINCT 'release_package'",
    ),
    (
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='release.package.assemble') THEN",
        " -- P282: the manifest lists exactly the run's snapshot receipts as kept, and nothing else.\n"
        " IF (r.result ? 'kept_public_snapshots' AND (jsonb_typeof(r.result->'kept_public_snapshots') IS DISTINCT FROM 'array'\n"
        "    OR NOT EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "     AND source.agent_run_id=NEW.id AND source.operation='research.snapshot.register')))\n"
        f"  OR (SELECT coalesce(jsonb_agg(jsonb_build_object('receipt_id',item->>'receipt_id','snapshot_id',item->>'snapshot_id') ORDER BY item->>'receipt_id' COLLATE \"C\"),'[]'::jsonb)\n"
        f"      FROM jsonb_array_elements({KEPT}) item)\n"
        "    IS DISTINCT FROM (SELECT coalesce(jsonb_agg(jsonb_build_object('receipt_id',source.id::text,'snapshot_id',source.subject_id::text) ORDER BY source.id::text COLLATE \"C\"),'[]'::jsonb)\n"
        "      FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id\n"
        "       AND source.operation='research.snapshot.register')\n"
        f"  OR EXISTS(SELECT 1 FROM jsonb_array_elements({KEPT}) item\n"
        "   WHERE (CASE WHEN jsonb_typeof(item)='object' THEN (SELECT array_agg(k ORDER BY k COLLATE \"C\") FROM jsonb_object_keys(item) k) END)\n"
        "     IS DISTINCT FROM ARRAY['reason','reason_code','receipt_id','snapshot_id']\n"
        "    OR item->>'reason_code' IS DISTINCT FROM 'immutable_public_snapshot'\n"
        "    OR jsonb_typeof(item->'reason') IS DISTINCT FROM 'string'\n"
        "    OR length(btrim(item->>'reason',E' \\t\\n\\r'))=0)\n"
        "  THEN RAISE EXCEPTION 'kept public snapshot manifest mismatch' USING ERRCODE='23514'; END IF;\n"
        " IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id\n"
        "    AND source.agent_run_id=NEW.id AND source.operation='release.package.assemble') THEN",
    ),
    (
        "  ELSIF original.operation='release.package.assemble' AND original.subject_type='release_package' THEN",
        "  ELSIF original.operation='research.snapshot.register' AND original.subject_type='public_web_snapshot' THEN\n"
        "   -- P282: kept as an immutable public reference; it must be the run's own registered row.\n"
        "   IF original.subject_revision IS DISTINCT FROM 1 OR NOT EXISTS(SELECT 1 FROM public_web_snapshots ws\n"
        "    WHERE ws.tenant_id=NEW.tenant_id AND ws.category_id=NEW.category_id AND ws.id=original.subject_id\n"
        "     AND ws.receipt_id=original.id AND ws.registered_by_run_id=NEW.id) THEN\n"
        "    RAISE EXCEPTION 'kept public snapshot record missing' USING ERRCODE='23514';\n"
        "   END IF;\n"
        "  ELSIF original.operation='release.package.assemble' AND original.subject_type='release_package' THEN",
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
    _apply(ORIGINALS, ORIGINALS_CHANGES, True)
    _apply(ATOM, ATOM_CHANGES, True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    conn = op.get_bind()
    op.execute("LOCK TABLE public.action_receipts IN SHARE MODE")
    if conn.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM public.action_receipts WHERE operation='ai.run.revert' "
            "AND result ? 'kept_public_snapshots')"
        )
    ):
        raise RuntimeError("Preserve whole-run undos that kept public web snapshots")
    _apply(ATOM, ATOM_CHANGES, False)
    _apply(ORIGINALS, ORIGINALS_CHANGES, False)
    op.execute("SET LOCAL ROLE NONE")
