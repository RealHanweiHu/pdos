"""Project members read what their project was approved to build and what its tasks cite (P229).

Until now joining a private project brought the model and definition only when the
project owner owned them. A project whose owner is not the proposal owner (the
ordinary case: a product manager proposes, a project manager runs it) left its
members able to open the project row and nothing under it, and a task whose basis
was registered by one member could not be accepted by another.
"""
# ruff: noqa: E501

from migrations.schema_s0_0859 import GUARD_SQL, UPSTREAM_SQL

DEFINER = "STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp"
OLD_TYPES = ("products", "definition_revisions", "product_variants", "variant_revisions")
NEW_TYPES = (*OLD_TYPES, "artifact_versions", "uploaded_originals", "action_receipts")

# Everything a project hangs on, each marked `shared` when the team may read it
# whoever owns it:
# - the G0 root: the project's own model, and the definition (with its variant) the
#   approved decision created for it. Models linked later are listed but not shared;
# - the basis of a current task, with the uploaded file behind it or, for text
#   registered directly, the registration receipt that proves where it came from,
#   once the owner of that basis has personally put it on a task of this project.
OBJECTS_SQL = f"""CREATE FUNCTION public.project_team_objects(t uuid, project uuid)
 RETURNS TABLE(kind text, subject uuid, holder uuid, vis text, shared boolean)
 LANGUAGE sql {DEFINER} AS $$
 WITH p AS (
  SELECT * FROM projects WHERE tenant_id=t AND id=project
 ), links AS (
  SELECT l.* FROM p JOIN project_product_links l ON l.tenant_id=p.tenant_id AND l.project_id=p.id
 ), root AS (
  SELECT l.definition_id, l.variant_id FROM p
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
 )
 SELECT 'products'::text, x.id, x.owner_id, x.visibility::text,
   x.id=(SELECT product_id FROM p) AND EXISTS(SELECT 1 FROM root)
  FROM links l JOIN products x ON x.tenant_id=l.tenant_id AND x.id=l.product_id
 UNION SELECT 'definition_revisions', x.id, x.owner_id, x.visibility::text,
   EXISTS(SELECT 1 FROM root r WHERE r.definition_id=x.id)
  FROM links l JOIN definition_revisions x ON x.tenant_id=l.tenant_id AND x.id=l.definition_id
 UNION SELECT 'product_variants', x.id, x.owner_id, x.visibility::text,
   EXISTS(SELECT 1 FROM root r WHERE r.variant_id=x.id)
  FROM links l JOIN product_variants x ON x.tenant_id=l.tenant_id AND x.id=l.variant_id
 UNION SELECT 'variant_revisions', x.id, x.owner_id, x.visibility::text,
   EXISTS(SELECT 1 FROM root r WHERE r.variant_id=x.variant_id AND r.definition_id=x.definition_id)
  FROM links l JOIN variant_revisions x ON x.tenant_id=l.tenant_id AND x.variant_id=l.variant_id
   AND x.definition_id=l.definition_id
 UNION SELECT 'artifact_versions', b.id, b.owner_id, b.vis, b.shared FROM basis b
 UNION SELECT 'uploaded_originals', o.id, o.owner_id, o.visibility::text, b.shared AND o.owner_id=b.owner_id
  FROM basis b JOIN p ON true JOIN uploaded_originals o ON o.tenant_id=p.tenant_id
   AND o.category_id=p.category_id AND o.id=b.original_id
 UNION SELECT 'action_receipts', r.id, r.requester_id, r.visibility::text, b.shared AND r.requester_id=b.owner_id
  FROM basis b JOIN p ON true JOIN action_receipts r ON r.tenant_id=p.tenant_id
   AND r.category_id=p.category_id AND r.product_id=p.product_id
   AND r.operation='evidence.artifact.register' AND r.subject_type='artifact' AND r.subject_id=b.id
  WHERE b.original_id IS NULL
$$"""

SHARED_SQL = f"""CREATE FUNCTION public.project_team_object(t uuid, project uuid, typ text, sid uuid, own uuid)
 RETURNS boolean LANGUAGE sql {DEFINER} AS $$
 SELECT EXISTS(SELECT 1 FROM project_team_objects(t,project) o
  WHERE o.kind=typ AND o.subject=sid AND o.holder=own AND o.shared)
$$"""

# Who may write such an audience row: the project owner, in person, for a current
# member of a project that is not already open to the whole category.
ACCESS_SQL = f"""CREATE FUNCTION public.project_team_object_access(t uuid, c uuid, typ text, sid uuid, own uuid, person uuid)
 RETURNS boolean LANGUAGE sql {DEFINER} AS $$
 SELECT scope_actor()=scope_requester() AND category_access(t,c,true) AND EXISTS(
  SELECT 1 FROM projects p JOIN project_members m ON m.tenant_id=p.tenant_id AND m.project_id=p.id
   AND m.principal_id=person AND m.left_at IS NULL
  WHERE p.tenant_id=t AND p.category_id=c AND p.owner_id=scope_actor() AND p.visibility<>'category'
   AND project_team_object(t,p.id,typ,sid,own))
$$"""

# As one person sees them: open (category or own), audience (already granted),
# addable (owned by the project owner, or shared with the team) or blocked.
UPSTREAM = f"""CREATE OR REPLACE FUNCTION public.project_upstream(t uuid, project uuid, person uuid)
 RETURNS TABLE(object_type text, subject_id uuid, owner_id uuid, state text)
 LANGUAGE sql {DEFINER} AS $$
 WITH scope AS (
  SELECT p.tenant_id, p.category_id, p.owner_id AS project_owner FROM projects p
  WHERE p.tenant_id=t AND p.id=project AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
   AND scope_actor()=scope_requester()
   AND (p.owner_id=scope_actor() OR EXISTS(SELECT 1 FROM project_members m WHERE m.tenant_id=t
    AND m.project_id=project AND m.principal_id=scope_actor() AND m.left_at IS NULL))
 )
 SELECT o.kind, o.subject, o.holder, CASE
  WHEN o.vis='category' OR o.holder=person THEN 'open'
  WHEN EXISTS(SELECT 1 FROM object_audiences a WHERE a.tenant_id=s.tenant_id AND a.category_id=s.category_id
   AND a.object_type=o.kind AND a.subject_id=o.subject AND a.owner_id=o.holder AND a.principal_id=person) THEN 'audience'
  WHEN o.holder=s.project_owner OR o.shared THEN 'addable'
  ELSE 'blocked' END
 FROM scope s CROSS JOIN LATERAL project_team_objects(t,project) o
$$"""
PREVIOUS_UPSTREAM = UPSTREAM_SQL.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)

(_PREVIOUS_GUARD,) = (sql for sql in GUARD_SQL if "guard_project_member_audience()" in sql)
_OWNER_ONLY = "AND p.owner_id=NEW.owner_id AND p.owner_id=scope_actor()))"
_OWNER_OR_SHARED = (
    "AND p.owner_id=scope_actor() AND (p.owner_id=NEW.owner_id OR project_team_object("
    "NEW.tenant_id,p.id,NEW.object_type::text,NEW.subject_id,NEW.owner_id))))"
)
assert _PREVIOUS_GUARD.count(_OWNER_ONLY) == 1
PREVIOUS_GUARD = _PREVIOUS_GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
GUARD = PREVIOUS_GUARD.replace(_OWNER_ONLY, _OWNER_OR_SHARED)

_ASSIGNMENT = (
    "owner_id=scope_requester() "
    "OR m3_result_access(tenant_id,category_id,object_type::text,subject_id) "
    "OR m3_review_source_access(tenant_id,category_id,object_type::text,subject_id,owner_id,principal_id)"
)
_TEAM = (
    "public.project_team_object_access("
    "tenant_id,category_id,object_type::text,subject_id,owner_id,principal_id)"
)


def _types(names):
    listed = ",".join(f"'{name}'" for name in names)
    return (
        "ALTER TABLE public.project_member_audiences DROP CONSTRAINT project_member_audience_type, "
        f"ADD CONSTRAINT project_member_audience_type CHECK (object_type IN ({listed}))"
    )


# Members already on a team get what a new member would get. Each row is written as
# its project's owner, the only identity the audience guard accepts for it.
BACKFILL_SQL = """DO $$
DECLARE target record;
BEGIN
 FOR target IN
  SELECT p.tenant_id, p.category_id, p.id AS project_id, p.owner_id AS project_owner,
   m.id AS member_id, m.principal_id, o.kind, o.subject, o.holder
  FROM projects p
  JOIN project_members m ON m.tenant_id=p.tenant_id AND m.project_id=p.id AND m.left_at IS NULL
  CROSS JOIN LATERAL project_team_objects(p.tenant_id,p.id) o
  WHERE p.visibility<>'category' AND o.shared AND o.vis<>'category'
   AND o.holder<>m.principal_id
   AND EXISTS(SELECT 1 FROM principals h WHERE h.tenant_id=p.tenant_id AND h.id=p.owner_id AND h.active)
   AND EXISTS(SELECT 1 FROM grants g WHERE g.tenant_id=p.tenant_id AND g.category_id=p.category_id
    AND g.principal_id=m.principal_id AND (g.expires_at IS NULL OR g.expires_at>statement_timestamp()))
   AND NOT EXISTS(SELECT 1 FROM object_audiences a WHERE a.tenant_id=p.tenant_id AND a.category_id=p.category_id
    AND a.object_type=o.kind AND a.subject_id=o.subject AND a.principal_id=m.principal_id)
   AND NOT EXISTS(SELECT 1 FROM project_member_audiences c WHERE c.tenant_id=p.tenant_id AND c.member_id=m.id
    AND c.object_type=o.kind AND c.subject_id=o.subject)
  ORDER BY p.id, m.id, o.kind
 LOOP
  PERFORM set_config('pdos.actor_id', target.project_owner::text, true);
  INSERT INTO object_audiences (id,tenant_id,created_at,category_id,object_type,subject_id,owner_id,principal_id)
   VALUES (gen_random_uuid(),target.tenant_id,statement_timestamp(),target.category_id,target.kind,target.subject,target.holder,target.principal_id);
  INSERT INTO project_member_audiences (id,tenant_id,created_at,project_id,member_id,object_type,subject_id,owner_id,principal_id,inserted)
   VALUES (gen_random_uuid(),target.tenant_id,statement_timestamp(),target.project_id,target.member_id,target.kind,target.subject,target.holder,target.principal_id,true);
 END LOOP;
 PERFORM set_config('pdos.actor_id', '', true);
END $$"""

_SIGNATURES = (
    "project_team_objects(uuid,uuid)",
    "project_team_object(uuid,uuid,text,uuid,uuid)",
    "project_team_object_access(uuid,uuid,text,uuid,uuid,uuid)",
)

UP_SQL = [
    OBJECTS_SQL,
    SHARED_SQL,
    ACCESS_SQL,
    *(f"REVOKE ALL ON FUNCTION public.{name} FROM PUBLIC,pdos_agent" for name in _SIGNATURES),
    # Only the policy predicate is callable by the application role; the two it is
    # built on are reached through definer functions and triggers.
    f"GRANT EXECUTE ON FUNCTION public.{_SIGNATURES[2]} TO pdos_next_app",
    _types(NEW_TYPES),
    UPSTREAM,
    GUARD,
    "CREATE POLICY project_team_object ON public.object_audiences FOR INSERT TO pdos_next_app "
    f"WITH CHECK({_TEAM})",
    f"ALTER POLICY audience_assignment ON public.object_audiences WITH CHECK({_ASSIGNMENT} OR {_TEAM})",
    BACKFILL_SQL,
]

# Rows of the four original kinds stay: they are named team records, and the unchanged
# release function still withdraws them when their member leaves. Rows of the two new
# kinds would violate the restored constraint, so the migration refuses while any exist.
NEW_KIND_ROWS = (
    "SELECT EXISTS(SELECT 1 FROM public.project_member_audiences "
    "WHERE object_type IN ('artifact_versions','uploaded_originals','action_receipts'))"
)
DOWN_SQL = [
    f"ALTER POLICY audience_assignment ON public.object_audiences WITH CHECK({_ASSIGNMENT})",
    "DROP POLICY project_team_object ON public.object_audiences",
    PREVIOUS_GUARD,
    PREVIOUS_UPSTREAM,
    _types(OLD_TYPES),
    "DROP FUNCTION public.project_team_object_access(uuid,uuid,text,uuid,uuid,uuid)",
    "DROP FUNCTION public.project_team_object(uuid,uuid,text,uuid,uuid)",
    "DROP FUNCTION public.project_team_objects(uuid,uuid)",
]
