# ruff: noqa: E501 -- complete guard SQL.
"""D982: whole-run undo of 小Pai's proposal item patches.

``proposal_revert`` appends one compensating version per item the run touched (removed,
or an exact copy of the version before the run) and one proposal revision, all under
the confirming person's ``ai.run.revert`` receipt. These guards accept exactly that:

* ``m3_atom_guard``: compensation versions and the revision bound to the run's revert.
* ``revert_originals_consumed``: proposal receipts and ``proposal_item`` targets, with
  the same blocking facts as the Python preflight (later versions, foreign evidence on
  the restored or run versions, a submission since the run, references to created items).
* ``m3_evidence_link_atom``: a run's link may target an item its undo compensated.
* ``m3_evidence_run_revert_atom``: proposal runs are checked, with a complete manifest.
"""

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1022"
down_revision = "s0_1021"
branch_labels = depends_on = None

ATOM = "public.m3_atom_guard()"
CONSUMED = "public.revert_originals_consumed(uuid,uuid,jsonb,uuid[])"
LINK = "public.m3_evidence_link_atom()"
RUN = "public.m3_evidence_run_revert_atom()"

ATOM_DECLARE = (
    "DECLARE r action_receipts; p proposals; sub proposal_submissions; "
    "d proposal_decisions; frozen jsonb;"
)
ATOM_ANCHOR = (
    " SELECT * INTO STRICT p FROM proposals WHERE tenant_id=NEW.tenant_id AND id=NEW.proposal_id;\n"
)
ATOM_REVERT = """ IF r.operation='ai.run.revert' AND TG_TABLE_NAME IN ('proposal_item_versions','proposal_revisions') THEN
  SELECT * INTO STRICT undo_run FROM agent_runs WHERE tenant_id=NEW.tenant_id AND id=r.subject_id;
  IF r.subject_type IS DISTINCT FROM 'agent_run' OR r.category_id IS DISTINCT FROM NEW.category_id
   OR r.actor_id IS DISTINCT FROM scope_actor() OR r.requester_id IS DISTINCT FROM scope_requester()
   OR r.actor_id IS DISTINCT FROM r.requester_id OR r.agent_run_id IS NOT NULL OR r.run_id IS NOT NULL
   OR undo_run.proposal_id IS DISTINCT FROM NEW.proposal_id OR undo_run.revert_receipt_id IS DISTINCT FROM r.id
   OR undo_run.requester_id IS DISTINCT FROM r.requester_id
   OR p.owner_id IS DISTINCT FROM r.requester_id OR p.status NOT IN ('draft','returned') THEN
   RAISE EXCEPTION 'M3 proposal run revert identity' USING ERRCODE='23514'; END IF;
  PERFORM m3_evidence_revert_confirmation(NEW.tenant_id,NEW.category_id,r.id);
  IF TG_TABLE_NAME='proposal_item_versions' THEN
   SELECT min(v.version),max(v.version) INTO undo_first,undo_last FROM proposal_item_versions v
    JOIN action_receipts o ON o.tenant_id=v.tenant_id AND o.id=v.receipt_id
    WHERE v.tenant_id=NEW.tenant_id AND v.item_id=NEW.item_id AND o.agent_run_id=undo_run.id
     AND o.operation='proposal.item.patch';
   SELECT * INTO undo_latest FROM proposal_item_versions WHERE tenant_id=NEW.tenant_id
    AND item_id=NEW.item_id AND version=undo_last;
   SELECT * INTO undo_base FROM proposal_item_versions WHERE tenant_id=NEW.tenant_id
    AND item_id=NEW.item_id AND version=undo_first-1;
   IF undo_first IS NULL OR NEW.version IS DISTINCT FROM undo_last+1
    OR EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.item_id=NEW.item_id
     AND v.version BETWEEN undo_first AND undo_last AND NOT (EXISTS(SELECT 1 FROM action_receipts o
      WHERE o.tenant_id=v.tenant_id AND o.id=v.receipt_id AND o.agent_run_id=undo_run.id
       AND o.operation='proposal.item.patch' AND o.actor_id=undo_run.writer_id)
      AND v.origin='ai_draft' AND v.confirmed_by IS NULL AND v.writer_id=undo_run.writer_id
      AND v.run_id=undo_run.id))
    OR EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.item_id=NEW.item_id
     AND v.version>NEW.version)
    OR NEW.origin IS DISTINCT FROM 'human' OR NEW.writer_id IS DISTINCT FROM r.actor_id OR NEW.run_id IS NOT NULL
    OR NEW.confirmed_by IS NOT NULL OR NEW.prepared_candidate_id IS NOT NULL
    OR NOT EXISTS(SELECT 1 FROM proposal_items i WHERE i.tenant_id=NEW.tenant_id AND i.id=NEW.item_id
     AND i.proposal_id=NEW.proposal_id AND i.current_version=NEW.version AND i.removed=NEW.removed)
    OR (undo_first=1 AND (NOT NEW.removed OR NEW.source_refs IS DISTINCT FROM '[]'::jsonb
     OR NEW.kind IS DISTINCT FROM undo_latest.kind OR NEW.content IS DISTINCT FROM undo_latest.content))
    OR (undo_first>1 AND (undo_base.id IS NULL OR NEW.removed IS DISTINCT FROM undo_base.removed
     OR NEW.kind IS DISTINCT FROM undo_base.kind OR NEW.content IS DISTINCT FROM undo_base.content
     OR NEW.source_refs IS DISTINCT FROM undo_base.source_refs)) THEN
    RAISE EXCEPTION 'M3 proposal run revert compensation' USING ERRCODE='23514'; END IF;
  ELSIF NEW.actor_id IS DISTINCT FROM r.actor_id OR NEW.run_id IS NOT NULL OR NEW.revision IS DISTINCT FROM p.revision
   OR jsonb_typeof(NEW.changed_items) IS DISTINCT FROM 'array'
   OR NOT EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.receipt_id=r.id)
   OR NOT EXISTS(SELECT 1 FROM action_receipts o WHERE o.tenant_id=NEW.tenant_id AND o.agent_run_id=undo_run.id
    AND o.operation='proposal.item.patch')
   OR (SELECT count(*) FROM proposal_revisions x WHERE x.tenant_id=NEW.tenant_id AND x.receipt_id=r.id)<>1
   OR NOT EXISTS(SELECT 1 FROM proposal_revisions prior WHERE prior.tenant_id=NEW.tenant_id
    AND prior.proposal_id=NEW.proposal_id AND prior.revision=NEW.revision-1)
   OR (SELECT coalesce(jsonb_agg(value ORDER BY value->>'item_id'),'[]'::jsonb) FROM jsonb_array_elements(NEW.changed_items))
    IS DISTINCT FROM (SELECT coalesce(jsonb_agg(jsonb_build_object('item_id',v.item_id,'version',v.version)
     ORDER BY v.item_id::text),'[]'::jsonb) FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.receipt_id=r.id) THEN
   RAISE EXCEPTION 'M3 proposal run revert revision' USING ERRCODE='23514'; END IF;
  IF TG_TABLE_NAME='proposal_revisions' THEN
   -- Recount sources from the compensated document, as the evidence-link undo does.
   DELETE FROM proposal_sources WHERE tenant_id=NEW.tenant_id AND proposal_id=p.id;
   INSERT INTO proposal_sources(id,tenant_id,category_id,proposal_id,source_type,source_id,source_version,privacy,ref_count,created_at)
   SELECT gen_random_uuid(),NEW.tenant_id,NEW.category_id,p.id,source_type,source_id,source_version,privacy,ref_count,statement_timestamp()
    FROM m3_evidence_proposal_roots(NEW.tenant_id,NEW.category_id,p.id);
   UPDATE proposals SET private_source_count=(SELECT count(*) FROM proposal_sources ps WHERE ps.tenant_id=NEW.tenant_id AND ps.proposal_id=p.id AND ps.privacy='private'),
    effective_visibility=CASE WHEN EXISTS(SELECT 1 FROM proposal_sources ps WHERE ps.tenant_id=NEW.tenant_id AND ps.proposal_id=p.id AND ps.privacy='private') THEN 'private' ELSE visibility END
    WHERE tenant_id=NEW.tenant_id AND id=p.id;
  END IF;
  RETURN NULL;
 END IF;
"""
ATOM_CHANGES = [
    (
        ATOM_DECLARE,
        ATOM_DECLARE + " undo_run agent_runs; undo_first integer; undo_last integer;"
        " undo_latest proposal_item_versions; undo_base proposal_item_versions;",
    ),
    (ATOM_ANCHOR, ATOM_ANCHOR + ATOM_REVERT),
]

CONSUMED_CHANGES = [
    (
        "     AND e.confirmed_by IS NULL AND e.receipt_id=ANY(own_receipts)) THEN RETURN true; END IF;",
        """     AND e.confirmed_by IS NULL AND e.receipt_id=ANY(own_receipts))
    -- D982: at commit a mixed run's knowledge is already compensated by this undo.
    AND NOT EXISTS(SELECT 1 FROM category_knowledge_current k JOIN category_knowledge_entries e
     ON e.tenant_id=k.tenant_id AND e.id=k.current_entry_id
     JOIN category_knowledge_entries prior ON prior.tenant_id=k.tenant_id
      AND prior.lineage_id=k.lineage_id AND prior.version=k.current_version-1
    WHERE k.tenant_id=t AND k.category_id=c AND k.lineage_id=(target->>'id')::uuid
     AND e.receipt_id=ar.revert_receipt_id AND e.origin='human'
     AND prior.run_id=bound_run_id AND prior.origin='ai_draft' AND prior.writer_id=ar.writer_id
     AND prior.confirmed_by IS NULL AND prior.receipt_id=ANY(own_receipts)) THEN RETURN true; END IF;""",
    ),
    ("'export_audits'];\nBEGIN", "'export_audits']; first_version integer;\nBEGIN"),
    (
        "'category.knowledge.add','work.external_wait.record')\n"
        "   OR (rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record') AND",
        "'category.knowledge.add','work.external_wait.record','proposal.item.patch')\n"
        "   OR (rr.operation='proposal.item.patch' AND (rr.subject_type IS DISTINCT FROM 'proposal'\n"
        "    OR rr.subject_id IS DISTINCT FROM ar.proposal_id\n"
        "    OR NOT EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=t AND v.receipt_id=rr.id)\n"
        "    OR EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=t AND v.receipt_id=rr.id AND\n"
        "     (v.run_id IS DISTINCT FROM ar.id OR v.origin<>'ai_draft' OR v.writer_id IS DISTINCT FROM ar.writer_id\n"
        "      OR v.confirmed_by IS NOT NULL OR v.proposal_id IS DISTINCT FROM ar.proposal_id\n"
        "      OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(targets) x(w) WHERE w->>'type'='proposal_item'\n"
        "       AND w->>'id'=v.item_id::text)))))\n"
        "   OR (rr.operation NOT IN ('product.definition.item.patch','work.external_wait.record',"
        "'proposal.item.patch') AND",
    ),
    (
        "  ELSIF target->>'type'='definition_spec' THEN",
        """  ELSIF target->>'type'='proposal_item' THEN
   -- D982: the run's item versions; the receipt subject is the proposal, not the item.
   SELECT min(v.version) INTO first_version FROM proposal_item_versions v WHERE v.tenant_id=t
    AND v.category_id=c AND v.item_id=(target->>'id')::uuid AND v.receipt_id=ANY(own_receipts);
   IF first_version IS NULL OR NOT EXISTS(SELECT 1 FROM proposal_items i JOIN proposals p
     ON p.tenant_id=i.tenant_id AND p.id=i.proposal_id
     WHERE i.tenant_id=t AND i.category_id=c AND i.id=(target->>'id')::uuid AND p.id=ar.proposal_id
      AND p.owner_id=scope_requester() AND p.status IN ('draft','returned'))
    OR EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=t AND v.item_id=(target->>'id')::uuid
     AND v.version>=first_version AND NOT coalesce(v.receipt_id=ANY(own_receipts)
      OR v.receipt_id=ar.revert_receipt_id,false))
    OR EXISTS(SELECT 1 FROM evidence_links l WHERE l.tenant_id=t AND l.category_id=c
     AND l.target_type='proposal_item' AND l.target_id=(target->>'id')::uuid
     AND l.target_version>=first_version-1 AND l.reverted_by_receipt_id IS NULL
     AND NOT coalesce(l.receipt_id=ANY(own_receipts),false))
    OR EXISTS(SELECT 1 FROM proposal_submissions ps WHERE ps.tenant_id=t AND ps.proposal_id=ar.proposal_id
     AND ps.revision>=(SELECT min(o.subject_revision) FROM action_receipts o
      WHERE o.tenant_id=t AND o.id=ANY(own_receipts) AND o.operation='proposal.item.patch')) THEN RETURN true; END IF;
   ids=ids||ARRAY(SELECT v.id FROM proposal_item_versions v WHERE v.tenant_id=t
    AND v.item_id=(target->>'id')::uuid AND v.receipt_id=ANY(own_receipts));
   -- Only an item the run created can be referenced as the run's result.
   IF first_version=1 THEN ids=array_append(ids,(target->>'id')::uuid); END IF;
   CONTINUE;
  ELSIF target->>'type'='definition_spec' THEN""",
    ),
]

LINK_CHANGES = [
    (
        "AND NOT item.removed AND item.current_version=NEW.target_version"
        " AND proposal.owner_id=r.requester_id",
        "AND ((NOT item.removed AND item.current_version=NEW.target_version)\n"
        "       OR EXISTS(SELECT 1 FROM proposal_item_versions compensation WHERE compensation.tenant_id=item.tenant_id\n"
        "        AND compensation.item_id=item.id AND compensation.version=item.current_version\n"
        "        AND compensation.receipt_id=r.id AND compensation.version>NEW.target_version\n"
        "        AND compensation.xmin=(SELECT x.xmin FROM action_receipts x WHERE x.tenant_id=NEW.tenant_id AND x.id=r.id)))"
        " AND proposal.owner_id=r.requester_id",
    )
]

RUN_CHANGES = [
    (
        "  SELECT receipt.subject_type typ,receipt.subject_id id FROM action_receipts receipt",
        "  SELECT DISTINCT receipt.subject_type typ,receipt.subject_id id FROM action_receipts receipt",
    ),
    (
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record')",
        "probe_receipt.operation IN ('product.definition.item.patch','work.external_wait.record',"
        "'proposal.item.patch')",
    ),
    (
        "receipt.operation NOT IN\n    ('product.definition.item.patch','work.external_wait.record')",
        "receipt.operation NOT IN\n    ('product.definition.item.patch','work.external_wait.record',"
        "'proposal.item.patch')",
    ),
    (
        "  UNION ALL SELECT 'definition_spec',spec.id",
        "  UNION ALL SELECT DISTINCT 'proposal_item',v.item_id FROM proposal_item_versions v\n"
        "   JOIN action_receipts receipt ON receipt.tenant_id=v.tenant_id AND receipt.id=v.receipt_id\n"
        "   WHERE receipt.tenant_id=NEW.tenant_id AND receipt.agent_run_id=NEW.id\n"
        "    AND receipt.operation='proposal.item.patch'\n"
        "  UNION ALL SELECT 'definition_spec',spec.id",
    ),
    (
        " FOR original IN SELECT receipt.* FROM action_receipts receipt",
        """ IF EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id
    AND source.agent_run_id=NEW.id AND source.operation='proposal.item.patch') THEN
  IF r.result->'proposal_item_changes' IS DISTINCT FROM (SELECT jsonb_build_object(
     'proposal_id',NEW.proposal_id::text,
     'revision',(SELECT x.revision FROM proposal_revisions x WHERE x.tenant_id=NEW.tenant_id AND x.receipt_id=r.id),
     'items',coalesce(jsonb_agg(jsonb_build_object('item_id',v.item_id::text,'version',v.version,
       'restored_version',(SELECT CASE WHEN min(w.version)=1 THEN NULL ELSE min(w.version)-1 END
        FROM proposal_item_versions w JOIN action_receipts source ON source.tenant_id=w.tenant_id AND source.id=w.receipt_id
        WHERE w.tenant_id=v.tenant_id AND w.item_id=v.item_id AND source.agent_run_id=NEW.id
         AND source.operation='proposal.item.patch'),
       'removed',v.removed) ORDER BY v.item_id::text),'[]'::jsonb))
     FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.receipt_id=r.id)
   OR (SELECT count(*) FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.receipt_id=r.id)
    IS DISTINCT FROM (SELECT count(DISTINCT v.item_id) FROM proposal_item_versions v
     JOIN action_receipts source ON source.tenant_id=v.tenant_id AND source.id=v.receipt_id
     WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id AND source.operation='proposal.item.patch')
   OR (SELECT count(*) FROM proposal_revisions x WHERE x.tenant_id=NEW.tenant_id AND x.receipt_id=r.id)<>1 THEN
   RAISE EXCEPTION 'proposal item undo manifest mismatch' USING ERRCODE='23514'; END IF;
 END IF;
 FOR original IN SELECT receipt.* FROM action_receipts receipt""",
    ),
    (
        "  ELSIF original.subject_type='claim' THEN",
        """  ELSIF original.operation='proposal.item.patch' AND original.subject_type='proposal' THEN
   IF EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.receipt_id=original.id
    AND NOT EXISTS(SELECT 1 FROM proposal_item_versions compensation JOIN proposal_items item
      ON item.tenant_id=compensation.tenant_id AND item.id=compensation.item_id
      AND item.current_version=compensation.version AND item.removed=compensation.removed
     WHERE compensation.tenant_id=v.tenant_id AND compensation.item_id=v.item_id
      AND compensation.receipt_id=r.id AND compensation.xmin=rx)) THEN
    RAISE EXCEPTION 'proposal item original version was not compensated' USING ERRCODE='23514';
   END IF;
  ELSIF original.operation='category.knowledge.add' AND original.subject_type='category_knowledge' THEN
   -- A proposal run may also add category knowledge; knowledge_revert compensates it.
   IF NOT EXISTS(SELECT 1 FROM category_knowledge_current k JOIN category_knowledge_entries e
     ON e.tenant_id=k.tenant_id AND e.id=k.current_entry_id
    WHERE k.tenant_id=NEW.tenant_id AND k.lineage_id=original.subject_id
     AND e.receipt_id=r.id AND e.xmin=rx) THEN
    RAISE EXCEPTION 'category knowledge original version was not compensated' USING ERRCODE='23514';
   END IF;
  ELSIF original.subject_type='claim' THEN""",
    ),
]

CHANGES = [
    (ATOM, ATOM_CHANGES),
    (CONSUMED, CONSUMED_CHANGES),
    (LINK, LINK_CHANGES),
    (RUN, RUN_CHANGES),
]


def upgrade():
    ordinary_owner()
    for signature, changes in CHANGES:
        for previous, updated in changes:
            _function(signature, previous, updated)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    op.execute("LOCK TABLE action_receipts,proposal_item_versions IN SHARE MODE")
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS (SELECT FROM proposal_item_versions v JOIN action_receipts r"
            " ON r.tenant_id=v.tenant_id AND r.id=v.receipt_id WHERE r.operation='ai.run.revert')"
        )
    ):
        raise RuntimeError("Preserve proposal item versions written by whole-run undo")
    ordinary_owner()
    for signature, changes in reversed(CHANGES):
        for previous, updated in reversed(changes):
            _function(signature, updated, previous)
    op.execute("SET LOCAL ROLE NONE")
