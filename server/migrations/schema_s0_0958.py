"""What a G0 definition cites goes with it to the people G0 names and to the team (P231).

A definition is readable only by someone who can also read every source it cites.
G0 opened the model, the definition and the project to the people its decision
names, but left the proposal owner's private customer originals with the owner and
the reviewer. A project manager named at G0 who had not reviewed the proposal could
not open the project, and nobody they added could either.
"""
# ruff: noqa: E501

from migrations.schema_s0_0956 import BACKFILL_SQL, DEFINER, OBJECTS_SQL

_ASSIGNMENT = (
    "owner_id=scope_requester() "
    "OR m3_result_access(tenant_id,category_id,object_type::text,subject_id) "
    "OR m3_review_source_access(tenant_id,category_id,object_type::text,subject_id,owner_id,principal_id) "
    "OR public.project_team_object_access(tenant_id,category_id,object_type::text,subject_id,owner_id,principal_id)"
)
_G0_SOURCE = (
    "public.g0_source_access("
    "tenant_id,category_id,object_type::text,subject_id,owner_id,principal_id)"
)

# The s0_0956 list plus `cited`: the source versions the G0 definition cites and the
# uploaded files behind them, when the proposal owner owns them. A source someone
# else owns is listed too, unshared, so the team page can name it as a gap. A row
# reached both as a task basis and as a cited source is shared if either says so.
OBJECTS = f"""CREATE OR REPLACE FUNCTION public.project_team_objects(t uuid, project uuid)
 RETURNS TABLE(kind text, subject uuid, holder uuid, vis text, shared boolean)
 LANGUAGE sql {DEFINER} AS $$
 WITH p AS (
  SELECT * FROM projects WHERE tenant_id=t AND id=project
 ), links AS (
  SELECT l.* FROM p JOIN project_product_links l ON l.tenant_id=p.tenant_id AND l.project_id=p.id
 ), root AS (
  SELECT l.definition_id, l.variant_id, d.owner_id AS proposer FROM p
  JOIN proposal_decisions d ON d.tenant_id=p.tenant_id AND d.category_id=p.category_id
   AND d.id=p.g0_decision_id AND d.outcome='approved' AND d.created_project_id=p.id
  JOIN links l ON l.product_id=p.product_id
  JOIN definition_revisions r ON r.tenant_id=p.tenant_id AND r.category_id=p.category_id
   AND r.id=l.definition_id AND r.product_id=p.product_id AND r.g0_decision_id=p.g0_decision_id
 ), basis AS (
  SELECT DISTINCT a.id, a.owner_id, a.visibility::text AS vis, a.original_id,
   EXISTS(SELECT 1 FROM work_task_versions w WHERE w.tenant_id=a.tenant_id AND w.project_id=p.id
    AND w.requester_id=a.owner_id AND w.actor_id=a.owner_id
    AND w.source_basis->'artifacts' @> jsonb_build_array(jsonb_build_object('id',a.id::text))) AS shared
  FROM p JOIN work_task_currents c ON c.tenant_id=p.tenant_id AND c.project_id=p.id
  JOIN work_task_versions v ON v.tenant_id=c.tenant_id AND v.id=c.version_id
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(v.source_basis->'artifacts')='array'
   THEN v.source_basis->'artifacts' ELSE '[]'::jsonb END) e
  JOIN artifact_versions a ON a.tenant_id=p.tenant_id AND a.category_id=p.category_id
   AND a.id::text=e->>'id' AND a.product_id=p.product_id
 ), cited AS (
  SELECT DISTINCT a.id, a.owner_id, a.visibility::text AS vis, a.original_id,
   a.owner_id=r.proposer AS shared
  FROM p JOIN root r ON true
  JOIN definition_sources s ON s.tenant_id=p.tenant_id AND s.definition_id=r.definition_id
  JOIN artifact_versions a ON a.tenant_id=p.tenant_id AND a.category_id=p.category_id AND a.id=s.artifact_id
 ), listed AS (
  SELECT 'products'::text AS kind, x.id AS subject, x.owner_id AS holder, x.visibility::text AS vis,
    x.id=(SELECT product_id FROM p) AND EXISTS(SELECT 1 FROM root) AS shared
   FROM links l JOIN products x ON x.tenant_id=l.tenant_id AND x.id=l.product_id
  UNION ALL SELECT 'definition_revisions', x.id, x.owner_id, x.visibility::text,
    EXISTS(SELECT 1 FROM root r WHERE r.definition_id=x.id)
   FROM links l JOIN definition_revisions x ON x.tenant_id=l.tenant_id AND x.id=l.definition_id
  UNION ALL SELECT 'product_variants', x.id, x.owner_id, x.visibility::text,
    EXISTS(SELECT 1 FROM root r WHERE r.variant_id=x.id)
   FROM links l JOIN product_variants x ON x.tenant_id=l.tenant_id AND x.id=l.variant_id
  UNION ALL SELECT 'variant_revisions', x.id, x.owner_id, x.visibility::text,
    EXISTS(SELECT 1 FROM root r WHERE r.variant_id=x.variant_id AND r.definition_id=x.definition_id)
   FROM links l JOIN variant_revisions x ON x.tenant_id=l.tenant_id AND x.variant_id=l.variant_id
    AND x.definition_id=l.definition_id
  UNION ALL SELECT 'artifact_versions', b.id, b.owner_id, b.vis, b.shared FROM basis b
  UNION ALL SELECT 'uploaded_originals', o.id, o.owner_id, o.visibility::text, b.shared AND o.owner_id=b.owner_id
   FROM basis b JOIN p ON true JOIN uploaded_originals o ON o.tenant_id=p.tenant_id
    AND o.category_id=p.category_id AND o.id=b.original_id
  UNION ALL SELECT 'action_receipts', r.id, r.requester_id, r.visibility::text, b.shared AND r.requester_id=b.owner_id
   FROM basis b JOIN p ON true JOIN action_receipts r ON r.tenant_id=p.tenant_id
    AND r.category_id=p.category_id AND r.product_id=p.product_id
    AND r.operation='evidence.artifact.register' AND r.subject_type='artifact' AND r.subject_id=b.id
   WHERE b.original_id IS NULL
  UNION ALL SELECT 'artifact_versions', c.id, c.owner_id, c.vis, c.shared FROM cited c
  UNION ALL SELECT 'uploaded_originals', o.id, o.owner_id, o.visibility::text, c.shared AND o.owner_id=c.owner_id
   FROM cited c JOIN p ON true JOIN uploaded_originals o ON o.tenant_id=p.tenant_id
    AND o.category_id=p.category_id AND o.id=c.original_id
 )
 SELECT kind, subject, holder, vis, bool_or(shared) FROM listed GROUP BY kind, subject, holder, vis
$$"""
PREVIOUS_OBJECTS = OBJECTS_SQL.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)

# Who may write such an audience row at G0: the named reviewer, in person, inside the
# transaction of their own approving decision, for the project owner and the owners
# of the open items that decision names. Only sources the proposal owner owns.
G0_SOURCE_SQL = f"""CREATE FUNCTION public.g0_source_access(t uuid, c uuid, typ text, sid uuid, own uuid, person uuid)
 RETURNS boolean LANGUAGE sql {DEFINER} AS $$
 SELECT scope_actor()=scope_requester() AND category_access(t,c) AND EXISTS(
  SELECT 1 FROM proposal_decisions d
  JOIN definition_sources s ON s.tenant_id=d.tenant_id AND s.definition_id=d.created_definition_id
  JOIN artifact_versions a ON a.tenant_id=d.tenant_id AND a.category_id=d.category_id
   AND a.id=s.artifact_id AND a.owner_id=d.owner_id
  LEFT JOIN uploaded_originals o ON o.tenant_id=a.tenant_id AND o.category_id=a.category_id
   AND o.id=a.original_id AND o.owner_id=a.owner_id
  WHERE d.tenant_id=t AND d.category_id=c AND d.outcome='approved'
   AND d.decided_by=scope_actor() AND m3_reviewer(t,c,d.proposal_id)
   AND d.xmin::text::bigint=txid_current()%4294967296
   AND (person=d.project_owner_id OR EXISTS(SELECT 1 FROM jsonb_array_elements(
    CASE WHEN jsonb_typeof(d.dispositions)='array' THEN d.dispositions ELSE '[]'::jsonb END) e
    WHERE e->>'owner_id'=person::text))
   AND ((typ='artifact_versions' AND sid=a.id AND own=a.owner_id)
    OR (typ='uploaded_originals' AND sid=o.id AND own=o.owner_id)))
$$"""

_SIGNATURE = "g0_source_access(uuid,uuid,text,uuid,uuid,uuid)"

UP_SQL = [
    OBJECTS,
    G0_SOURCE_SQL,
    f"REVOKE ALL ON FUNCTION public.{_SIGNATURE} FROM PUBLIC,pdos_agent",
    f"GRANT EXECUTE ON FUNCTION public.{_SIGNATURE} TO pdos_next_app",
    "CREATE POLICY g0_definition_source ON public.object_audiences FOR INSERT TO pdos_next_app "
    f"WITH CHECK({_G0_SOURCE})",
    f"ALTER POLICY audience_assignment ON public.object_audiences WITH CHECK({_ASSIGNMENT} OR {_G0_SOURCE})",
    # Current members, the project owner among them, get what a new member now gets.
    BACKFILL_SQL,
]

# Audience rows already written stay: they are of kinds s0_0956 accepts, and its
# release function still withdraws a member's rows when that member leaves.
DOWN_SQL = [
    f"ALTER POLICY audience_assignment ON public.object_audiences WITH CHECK({_ASSIGNMENT})",
    "DROP POLICY g0_definition_source ON public.object_audiences",
    f"DROP FUNCTION public.{_SIGNATURE}",
    PREVIOUS_OBJECTS,
]
