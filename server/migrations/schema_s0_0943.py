"""s0_0943 品质问题关闭后的经验沉淀预填 (P153; D692; memory design §7.5, §14.6).

``memory_review_items`` gets a fourth source: ``distillation`` with the one kind
``lesson`` on a ``quality_issue``. Such an item is inserted only by
``memory_prefill_issue_lesson``, from a verified outbox event
(``capa.effectiveness_decided`` or ``issue.closed``) whose issue version is
closed, has a named root cause, a decided effectiveness and at least one
original artifact a person uploaded. The assignee is that issue version's
owner. Like the 待复核 flags, the item holds references only (issue, closing
revision, event); the prefilled candidate is computed when its assignee reads
it. Dedupe is per issue and closing revision, so a replayed event or both
events of one closure add nothing. The insert policy is unchanged: neither the
application role nor the AI writer identity can insert such an item.

No model is called and nothing is copied: the function reads only status,
references and owner facts.
"""

# ruff: noqa: E501 -- Reviewed applied SQL literals remain byte-identical.

_OWNER = "SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp"

# The three constraints as s0_0899 created them (restored on downgrade).
OLD_SOURCE = "source IN ('correction','staleness','departure') AND kind IN ('fact','skill','personal','team','object_updated','author_departed') AND ((source='correction') = (kind IN ('fact','skill','personal','team'))) AND ((source='staleness') = (kind='object_updated')) AND ((source='departure') = (kind='author_departed')) AND ((source='correction') = (raised_by IS NOT NULL AND run_id IS NOT NULL AND mark_id IS NOT NULL AND request_key IS NOT NULL))"
OLD_REFS = "(object_kind IS NULL OR object_kind IN ('category','product','proposal','project','proposal_decision')) AND ((object_id IS NULL) = (object_kind IS NULL)) AND (note_kind IS NULL OR note_kind IN ('scope_note','personal_note')) AND ((note_id IS NULL) = (note_kind IS NULL)) AND ((note_id IS NULL) = (note_revision IS NULL)) AND (target_kind IS NULL OR target_kind IN ('skill_package','prompt')) AND ((target_kind IS NULL) = (target_key IS NULL))"
OLD_SHAPE = "(kind<>'skill' OR target_kind IS NOT NULL) AND (kind NOT IN ('personal','team') OR (text IS NOT NULL AND proposed_kind IS NOT NULL)) AND (kind<>'personal' OR (char_length(text) BETWEEN 1 AND 200 AND proposed_kind IN ('convention','background') AND assignee_id=raised_by)) AND (kind<>'team' OR (char_length(text) BETWEEN 1 AND 300 AND scope_kind<>'global' AND proposed_kind IN ('convention','concern','decision_context','observation'))) AND (kind NOT IN ('fact','skill') OR proposed_kind IS NULL) AND (text IS NULL OR char_length(text) BETWEEN 1 AND 300) AND (kind NOT IN ('object_updated','author_departed') OR (note_id IS NOT NULL AND text IS NULL)) AND (kind<>'object_updated' OR (object_id IS NOT NULL AND current_version IS NOT NULL AND event_id IS NOT NULL))"

# The same text the ORM model (pdos_next.agent.memory.m3_models) compiles to.
NEW_SOURCE = "source IN ('correction','staleness','departure','distillation') AND kind IN ('fact','skill','personal','team','object_updated','author_departed','lesson') AND ((source='correction') = (kind IN ('fact','skill','personal','team'))) AND ((source='staleness') = (kind='object_updated')) AND ((source='departure') = (kind='author_departed')) AND ((source='distillation') = (kind='lesson')) AND ((source='correction') = (raised_by IS NOT NULL AND run_id IS NOT NULL AND mark_id IS NOT NULL AND request_key IS NOT NULL))"
NEW_REFS = OLD_REFS.replace("'proposal_decision')", "'proposal_decision','quality_issue')")
NEW_SHAPE = OLD_SHAPE + " AND (kind<>'lesson' OR (object_kind='quality_issue' AND object_id IS NOT NULL AND recorded_version IS NOT NULL AND current_version=recorded_version AND event_id IS NOT NULL AND scope_kind='project' AND raised_by IS NULL AND note_id IS NULL AND target_kind IS NULL AND text IS NULL AND proposed_kind IS NULL))"

CONSTRAINTS = (
    ("memory_review_item_source", OLD_SOURCE, NEW_SOURCE),
    ("memory_review_item_refs", OLD_REFS, NEW_REFS),
    ("memory_review_item_shape", OLD_SHAPE, NEW_SHAPE),
)

_COLUMNS = ("id, tenant_id, created_at, source, kind, assignee_id, raised_by, run_id, mark_id, parent_id, "
            "scope_kind, category_id, scope_id, object_kind, object_id, recorded_version, current_version, "
            "note_kind, note_id, note_revision, target_kind, target_key, target_version, reasons, text, "
            "proposed_kind, event_id, dedupe_key, request_key")

# 品质问题关闭 → 预填知识候选 (P153): references only, for the issue owner, once per closure.
PREFILL_SQL = f"""
CREATE FUNCTION public.memory_prefill_issue_lesson(t uuid, event uuid) RETURNS integer
 LANGUAGE plpgsql {_OWNER} AS $m3$
DECLARE ev_type text; subject uuid; rev integer; v public.quality_issue_versions%ROWTYPE;
 category uuid; added integer;
BEGIN
 IF NOT public.memory_system_rule_enabled(t, 'distill_issue_closed') THEN RETURN 0; END IF;
 SELECT o.type, o.subject_id, o.subject_revision INTO ev_type, subject, rev
  FROM public.outbox_events o WHERE o.tenant_id=t AND o.id=event;
 IF ev_type IS NULL OR ev_type NOT IN ('capa.effectiveness_decided','issue.closed') THEN RETURN 0; END IF;
 SELECT q.* INTO v FROM public.quality_issue_versions q
  WHERE q.tenant_id=t AND q.id=subject AND q.revision=rev;
 -- Closed, with a named root cause and a decided effectiveness; an ineffective or
 -- extended decision leaves the issue open, so it never reaches this point.
 IF v.id IS NULL OR v.status<>'closed' OR v.issue_snapshot->>'status' IS DISTINCT FROM 'closed'
  OR jsonb_typeof(v.issue_snapshot->'root_cause') IS DISTINCT FROM 'object'
  OR jsonb_typeof(v.issue_snapshot->'closure') IS DISTINCT FROM 'object'
  OR coalesce(v.issue_snapshot#>>'{{capa,effectiveness,result}}', '') NOT IN ('effective','ineffective')
  OR jsonb_typeof(v.issue_snapshot->'merged_into') IS DISTINCT FROM 'null' THEN
  RETURN 0;
 END IF;
 -- At least one original artifact a person uploaded (T25, T26): 小Pai output is no root source.
 IF NOT EXISTS(
  SELECT 1 FROM jsonb_path_query(v.issue_snapshot, 'lax $.** ? (@.kind == "artifact")') r(ref)
  JOIN public.artifact_versions a ON a.tenant_id=t AND a.id::text=r.ref->>'id'
  JOIN public.principals p ON p.tenant_id=t AND p.id=a.owner_id AND p.kind='human') THEN
  RETURN 0;
 END IF;
 SELECT x.category_id INTO category FROM public.products x WHERE x.tenant_id=t AND x.id=v.product_id;
 IF category IS NULL THEN RETURN 0; END IF;
 INSERT INTO public.memory_review_items({_COLUMNS})
 SELECT gen_random_uuid(), t, now(), 'distillation', 'lesson', v.owner_id, NULL, NULL, NULL, NULL,
  'project', category, v.project_id, 'quality_issue', v.issue_id, v.revision, v.revision,
  NULL, NULL, NULL, NULL, NULL, NULL, '[]'::jsonb, NULL, NULL, event,
  encode(sha256(convert_to(concat_ws(':', 'lesson', 'quality_issue', v.issue_id, v.revision), 'UTF8')), 'hex'),
  NULL
 WHERE EXISTS(SELECT 1 FROM public.principals p WHERE p.tenant_id=t AND p.id=v.owner_id
  AND p.kind='human' AND p.active)
 ON CONFLICT (tenant_id, dedupe_key) DO NOTHING;
 GET DIAGNOSTICS added = ROW_COUNT;
 RETURN added;
END
$m3$
"""

SIGNATURE = "memory_prefill_issue_lesson(uuid,uuid)"

SCHEMA_SQL = (
    *(statement for name, _old, new in CONSTRAINTS for statement in (
        f"ALTER TABLE public.memory_review_items DROP CONSTRAINT {name}",
        f"ALTER TABLE public.memory_review_items ADD CONSTRAINT {name} CHECK ({new})",
    )),
    PREFILL_SQL,
    f"REVOKE ALL ON FUNCTION public.{SIGNATURE} FROM PUBLIC",
    f"GRANT EXECUTE ON FUNCTION public.{SIGNATURE} TO pdos_next_app",
)

DOWNGRADE_SQL = (
    """DO $$ BEGIN IF EXISTS(SELECT 1 FROM public.memory_review_items WHERE source='distillation') THEN
     RAISE EXCEPTION 'Memory lesson prefill requires s0_0943'; END IF; END $$""",
    f"DROP FUNCTION public.{SIGNATURE}",
    *(statement for name, old, _new in CONSTRAINTS for statement in (
        f"ALTER TABLE public.memory_review_items DROP CONSTRAINT {name}",
        f"ALTER TABLE public.memory_review_items ADD CONSTRAINT {name} CHECK ({old})",
    )),
)
