"""D916: a whole-run undo may append the category knowledge version that undoes the run.

`m3_material_atom` binds every knowledge version to the operation of its receipt; a
version written under an `ai.run.revert` receipt was refused. It is now accepted only
when it exactly undoes that run on the lineage:

- the version it follows is the reverted run's own unconfirmed AI draft, and every
  version since the run's first one on the lineage is too (nobody changed it later);
- a withdrawal (the run created the lineage) keeps the prior content, regions and
  references, with a reason;
- a restoration is the version just before the run, copied exactly;
- it is the confirming person's own act (human provenance, checked by the existing
  rule), under the run-undo confirmation consumed in the same transaction.

`revert_subjects_consumed` learns the same operation: a knowledge target must be the
run's own current, unconfirmed AI draft; the run's versions count as consumable ids,
and the lineage's own history (its versions and the receipts that wrote them) is not
counted as a later consumer.
"""

# Exact SQL fragments are matched against the installed function on upgrade and downgrade.
# ruff: noqa: E501
from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0986"
down_revision = "s0_0985"
branch_labels = None
depends_on = None

DECL = " prior category_knowledge_entries;"
CONFIRMED = "  'category.knowledge.withdraw','category.knowledge.promote');"
OPERATION = """  IF r.operation NOT IN ('category.knowledge.add','category.knowledge.withdraw',
   'category.knowledge.promote','category.create')
   OR (NEW.action='withdraw') IS DISTINCT FROM (r.operation='category.knowledge.withdraw') THEN"""
UNDO_OPERATION = """  IF r.operation NOT IN ('category.knowledge.add','category.knowledge.withdraw',
   'category.knowledge.promote','category.create','ai.run.revert')
   OR (r.operation<>'ai.run.revert'
    AND (NEW.action='withdraw') IS DISTINCT FROM (r.operation='category.knowledge.withdraw'))
   OR (r.operation='ai.run.revert' AND NEW.action NOT IN ('withdraw','supersede')) THEN"""
SUBJECT = "  OR (r.operation='category.create' AND r.subject_type='category'"
UNDO_SUBJECT = (
    "  OR (r.operation='ai.run.revert' AND TG_TABLE_NAME='category_knowledge_entries'\n"
    "   AND r.subject_type='agent_run' AND NEW.version>1)\n" + SUBJECT
)
WITHDRAW = "  ELSIF r.operation='category.knowledge.withdraw' THEN"
UNDO = """  ELSIF r.operation='ai.run.revert' THEN
   SELECT * INTO ar FROM agent_runs WHERE tenant_id=NEW.tenant_id AND id=r.subject_id;
   SELECT min(version) INTO first_version FROM category_knowledge_entries
    WHERE tenant_id=NEW.tenant_id AND lineage_id=NEW.lineage_id AND run_id=ar.id;
   SELECT * INTO base FROM category_knowledge_entries WHERE tenant_id=NEW.tenant_id
    AND lineage_id=NEW.lineage_id AND version=first_version-1;
   IF ar.id IS NULL OR first_version IS NULL
    OR (confirmed_item->>'run_id')::uuid IS DISTINCT FROM ar.id
    OR confirmed_proof.subject_type<>'agent_run' OR confirmed_proof.subject_id<>ar.id
    OR ar.category_id IS DISTINCT FROM NEW.category_id OR ar.product_id IS NOT NULL
    OR ar.requester_id<>r.requester_id OR NEW.origin<>'human'
    OR EXISTS(SELECT 1 FROM category_knowledge_entries e WHERE e.tenant_id=NEW.tenant_id
     AND e.lineage_id=NEW.lineage_id AND e.version>=first_version AND e.version<NEW.version
     AND (e.run_id IS DISTINCT FROM ar.id OR e.origin<>'ai_draft' OR e.confirmed_by IS NOT NULL))
    OR (NEW.action='withdraw' AND (
     (base.id IS NOT NULL AND base.action<>'withdraw')
     OR coalesce(length(NEW.withdraw_reason),0)=0
     OR NEW.content IS DISTINCT FROM prior.content OR NEW.regions IS DISTINCT FROM prior.regions
     OR NEW.source_refs IS DISTINCT FROM prior.source_refs))
    OR (NEW.action='supersede' AND (
     base.id IS NULL OR base.action='withdraw' OR NEW.withdraw_reason IS NOT NULL
     OR NEW.content IS DISTINCT FROM base.content OR NEW.regions IS DISTINCT FROM base.regions
     OR NEW.source_refs IS DISTINCT FROM base.source_refs
     OR NEW.answer_sources IS DISTINCT FROM base.answer_sources)) THEN
    RAISE EXCEPTION 'knowledge undo differs from its run or the version before it'
     USING ERRCODE='23514';
   END IF;
"""
CHANGES = [
    (DECL, DECL + " base category_knowledge_entries; first_version integer;"),
    (CONFIRMED, CONFIRMED[:-2] + ",\n  'ai.run.revert');"),
    (OPERATION, UNDO_OPERATION),
    (SUBJECT, UNDO_SUBJECT),
    (WITHDRAW, UNDO + WITHDRAW),
]


OPERATIONS = "'evidence.link.create','product.definition.item.patch')"
DEPENDENCY_DECL = " bound_run_id uuid; rr action_receipts; ar agent_runs;"
DEFINITION_TARGET = "  ELSIF target->>'type'='definition_spec' THEN"
KNOWLEDGE_TARGET = """  ELSIF target->>'type'='category_knowledge' THEN
   IF NOT EXISTS(SELECT 1 FROM category_knowledge_current k JOIN category_knowledge_entries e
     ON e.tenant_id=k.tenant_id AND e.id=k.current_entry_id
    WHERE k.tenant_id=t AND k.category_id=c AND k.lineage_id=(target->>'id')::uuid
     AND e.run_id=bound_run_id AND e.origin='ai_draft' AND e.writer_id=ar.writer_id
     AND e.confirmed_by IS NULL AND e.receipt_id=ANY(own_receipts)) THEN RETURN true; END IF;
   lineages=array_append(lineages,(target->>'id')::uuid);
   ids=ids||ARRAY(SELECT e.id FROM category_knowledge_entries e WHERE e.tenant_id=t
    AND e.lineage_id=(target->>'id')::uuid AND e.run_id=bound_run_id);
"""
SCAN = " FOREACH table_name IN ARRAY tables LOOP"
HISTORY = """ history=ARRAY(SELECT e.receipt_id FROM category_knowledge_entries e WHERE e.tenant_id=t
  AND e.lineage_id=ANY(lineages) AND e.receipt_id IS NOT NULL);
"""
LINK_SKIP = "   IF table_name='evidence_links' AND payload->>'reverted_by_receipt_id' IS NOT NULL THEN CONTINUE; END IF;"
HISTORY_SKIP = """
   IF table_name='category_knowledge_entries' AND (payload->>'lineage_id')::uuid=ANY(lineages) THEN CONTINUE; END IF;
   IF (payload->>'id')::uuid=ANY(history) OR (payload->>'receipt_id')::uuid=ANY(history) THEN CONTINUE; END IF;"""
DEPENDENCY_CHANGES = [
    (DEPENDENCY_DECL, DEPENDENCY_DECL + " lineages uuid[]='{}'; history uuid[]='{}';"),
    (OPERATIONS, OPERATIONS[:-1] + ",'category.knowledge.add')"),
    (DEFINITION_TARGET, KNOWLEDGE_TARGET + DEFINITION_TARGET),
    (SCAN, HISTORY + SCAN),
    (LINK_SKIP, LINK_SKIP + HISTORY_SKIP),
]


def replace_all(sql, changes, forward, message):
    for old, new in changes:
        if not forward:
            old, new = new, old
        if sql.count(old) != 1:
            raise RuntimeError(message)
        sql = sql.replace(old, new)
    return sql


def install(forward):
    ordinary_owner()
    conn = op.get_bind()
    sql = conn.scalar(text("SELECT pg_get_functiondef('public.m3_material_atom()'::regprocedure)"))
    sql = replace_all(sql, CHANGES, forward, "Unexpected material atom guard")
    conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
    sql = conn.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'public.revert_subjects_consumed(uuid,uuid,jsonb,uuid[])'::regprocedure)"
        )
    )
    sql = replace_all(sql, DEPENDENCY_CHANGES, forward, "Unexpected run revert dependency guard")
    conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    install(True)


def downgrade():
    op.execute("LOCK TABLE action_receipts,category_knowledge_entries IN SHARE MODE")
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS (SELECT FROM category_knowledge_entries k JOIN action_receipts r"
            " ON r.tenant_id=k.tenant_id AND r.id=k.receipt_id WHERE r.operation='ai.run.revert')"
        )
    ):
        raise RuntimeError("Preserve knowledge versions written by whole-run undo")
    install(False)
