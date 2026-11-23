"""Bind applied editorial changes to the exact signed category creation preview."""

# Exact SQL fragments are matched against the installed function on upgrade and downgrade.
# ruff: noqa: E501
from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0940"
down_revision = "s0_0939"
branch_labels = None
depends_on = None

OLD_KEYS = "((payload->'human_edits')-ARRAY['name','purpose'])"
NEW_KEYS = OLD_KEYS.replace("'purpose'", "'purpose','changes'")
OLD_EQUAL = "OR receipt.result->'groups' IS DISTINCT FROM payload->'groups'"
OLD_HASH = "OR receipt.result->>'groups_digest' IS DISTINCT FROM encode(sha256(convert_to(kernel_read_canonical_json(payload->'groups'),'UTF8')),'hex')"
GROUP_KEYS = "OR ((payload->'groups')-ARRAY['knowledge','parameters','snapshot_refs'])<>'{}'::jsonb"
SIGNED_CHECK = GROUP_KEYS + "\n  " + OLD_EQUAL + "\n  " + OLD_HASH + " THEN RETURN false; END IF;"
SHAPE_CHECK = GROUP_KEYS + " THEN RETURN false; END IF;"
ANCHOR = " IF jsonb_typeof(receipt.result->'parameters') IS DISTINCT FROM 'array'"
APPLY = """
 effective_groups=payload->'groups';
 IF payload->'human_edits' ? 'changes' THEN
  IF jsonb_typeof(payload->'human_edits'->'changes') IS DISTINCT FROM 'array' THEN RETURN false; END IF;
  FOR edit IN SELECT jsonb_array_elements(payload->'human_edits'->'changes') LOOP
   g=edit->>'group'; k=edit->>'field';
   IF jsonb_typeof(edit) IS DISTINCT FROM 'object' OR NOT (edit ?& ARRAY['group','index','field','value'])
    OR edit-ARRAY['group','index','field','value'] <> '{}'::jsonb
    OR g NOT IN ('knowledge','parameters') OR jsonb_typeof(edit->'index') IS DISTINCT FROM 'number'
    OR (edit->>'index') !~ '^[0-9]+$'
    OR (edit->>'index')::integer >= jsonb_array_length(effective_groups->g) THEN RETURN false; END IF;
   edit_path=ARRAY[g,edit->>'index'];
   row_kind=CASE WHEN g='parameters' THEN g ELSE effective_groups#>edit_path->>'kind' END;
   IF NOT coalesce(CASE row_kind
    WHEN 'parameters' THEN k IN ('name','unit','standard_condition','method','acceptance_criterion','change_note')
    WHEN 'boundary' THEN k IN ('definition','includes','excludes','criteria_note','classification_rule')
    WHEN 'segment' THEN k IN ('segment','jtbd','channels','regions')
    WHEN 'competitor' THEN k IN ('brand','model')
    WHEN 'voice' THEN k IN ('label','source_platform')
    WHEN 'regulation' THEN k IN ('instrument','region','applicability')
    WHEN 'research_question' THEN k='question'
    WHEN 'verified_answer' THEN k IN ('title','question','answer') END,false) THEN RETURN false; END IF;
   IF k IN ('includes','excludes','jtbd','channels','regions') THEN
    IF jsonb_typeof(edit->'value') IS DISTINCT FROM 'array' THEN RETURN false; END IF;
    IF EXISTS(SELECT FROM jsonb_array_elements(edit->'value') v WHERE jsonb_typeof(v)<>'string') THEN RETURN false; END IF;
   ELSIF jsonb_typeof(edit->'value') NOT IN ('string','null') THEN RETURN false;
   END IF;
   IF k IN ('name','definition','segment','question','answer','title','change_note','label','brand','model','instrument')
    AND nullif(btrim(edit->>'value'),'') IS NULL THEN RETURN false; END IF;
   IF g='knowledge' THEN edit_path=array_append(edit_path,'content'); END IF;
   effective_groups=jsonb_set(effective_groups,array_append(edit_path,k),edit->'value');
  END LOOP;
 END IF;
 IF receipt.result->'groups' IS DISTINCT FROM effective_groups
  OR receipt.result->>'groups_digest' IS DISTINCT FROM encode(sha256(convert_to(kernel_read_canonical_json(effective_groups),'UTF8')),'hex')
 THEN RETURN false; END IF;
"""
DECL = "payload jsonb; body jsonb;"
CHANGES = [
    (
        DECL,
        DECL
        + " effective_groups jsonb; edit jsonb; edit_path text[]; g text; k text; row_kind text;",
    ),
    (OLD_KEYS, NEW_KEYS),
    (SIGNED_CHECK, SHAPE_CHECK),
    (ANCHOR, APPLY + ANCHOR),
]


def install(forward):
    ordinary_owner()
    conn = op.get_bind()
    definition = conn.scalar(
        text(
            "SELECT pg_get_functiondef('public.kernel_category_creation_proven(uuid,uuid)'::regprocedure)"
        )
    )
    for old, new in CHANGES:
        if not forward:
            old, new = new, old
        if definition.count(old) != 1:
            raise RuntimeError("Unexpected category creation proof")
        definition = definition.replace(old, new)
    conn.exec_driver_sql(definition, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def install_atom(forward):
    # The creation proof above authenticates the effective receipt material before
    # this trigger checks the exact version row against its position in that material.
    ordinary_owner()
    conn = op.get_bind()
    sql = conn.scalar(text("SELECT pg_get_functiondef('public.m3_material_atom()'::regprocedure)"))
    for group in ("parameters", "knowledge"):
        old = f"confirmed_item=creation_proof.snapshot->'payload'->'groups'->'{group}'->position_index;"
        new = (
            f"confirmed_item=(CASE WHEN creation_ai AND creation_proof.snapshot->'payload'->'human_edits' ? 'changes' "
            f"THEN r.result->'groups' ELSE creation_proof.snapshot->'payload'->'groups' END)->'{group}'->position_index;"
        )
        if not forward:
            old, new = new, old
        if sql.count(old) != 1:
            raise RuntimeError("Unexpected initial material proof")
        sql = sql.replace(old, new)
    conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    install(True)
    install_atom(True)


def downgrade():
    op.execute("LOCK TABLE action_receipts,category_creation_confirmations IN SHARE MODE")
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS (SELECT FROM category_creation_confirmations WHERE snapshot->'payload'->'human_edits' ? 'changes')"
        )
    ):
        raise RuntimeError("Preserve field-edited category previews and receipts")
    install_atom(False)
    install(False)
