"""Private facts a G0 definition cites are read by whoever G0 and the team gave it to (P234).

s0_0958 opened the originals a G0 definition cites directly. A specification row
can also cite a fact (Claim) recorded privately for the proposal; such a fact was
readable only by people who can read the proposal, so a project manager named at
G0, and everyone they add, still could not open a definition built on one.
"""
# ruff: noqa: E501

from migrations.schema_s0_0956 import BACKFILL_SQL, DEFINER
from migrations.schema_s0_0958 import G0_SOURCE_SQL as PREVIOUS_G0_SOURCE
from migrations.schema_s0_0958 import OBJECTS as PREVIOUS_OBJECTS

# Every source version a G0 definition stands on: those it cites directly, and those
# behind the active facts its specification rows cite, when the proposal owner
# recorded the fact. Ownership of the source itself is checked by each caller.
CITED_SQL = f"""CREATE FUNCTION public.g0_cited_artifacts(t uuid, definition uuid)
 RETURNS TABLE(artifact uuid) LANGUAGE sql {DEFINER} AS $$
 SELECT s.artifact_id FROM definition_sources s WHERE s.tenant_id=t AND s.definition_id=definition
 UNION
 SELECT k.artifact_id FROM definition_specs sp
  JOIN proposal_decisions d ON d.tenant_id=sp.tenant_id AND d.category_id=sp.category_id
   AND d.created_definition_id=sp.definition_id AND d.outcome='approved'
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(sp.source_refs)='array'
   THEN sp.source_refs ELSE '[]'::jsonb END) e
  JOIN claims k ON k.tenant_id=sp.tenant_id AND k.category_id=sp.category_id AND k.id::text=e->>'id'
  WHERE sp.tenant_id=t AND sp.definition_id=definition AND e->>'type'='claim'
   AND k.status='active' AND k.artifact_id IS NOT NULL AND k.human_owner_id=d.owner_id
   AND (k.proposal_id IS NULL OR k.proposal_id=d.proposal_id)
$$"""

# A private fact is read by whoever was given the G0 definition that cites it: the
# definition's owner or a person holding an audience row on it. No row is written for
# the fact itself, so losing the definition loses the fact with it.
CLAIM_READER_SQL = f"""CREATE FUNCTION public.g0_claim_reader(t uuid, c uuid, sid uuid)
 RETURNS boolean LANGUAGE sql {DEFINER} AS $$
 SELECT EXISTS(SELECT 1 FROM object_audiences a
  JOIN definition_revisions r ON r.tenant_id=a.tenant_id AND r.category_id=a.category_id
   AND r.id=a.subject_id AND r.owner_id=a.owner_id
  JOIN proposal_decisions d ON d.tenant_id=r.tenant_id AND d.category_id=r.category_id
   AND d.id=r.g0_decision_id AND d.outcome='approved' AND d.created_definition_id=r.id
  JOIN claims k ON k.tenant_id=r.tenant_id AND k.category_id=r.category_id AND k.id=sid
   AND k.status='active' AND k.human_owner_id=d.owner_id
   AND (k.proposal_id IS NULL OR k.proposal_id=d.proposal_id)
  JOIN definition_specs sp ON sp.tenant_id=r.tenant_id AND sp.definition_id=r.id
   AND sp.source_refs @> jsonb_build_array(jsonb_build_object('type','claim','id',sid::text))
  WHERE a.tenant_id=t AND a.category_id=c AND a.object_type='definition_revisions'
   AND a.principal_id=scope_requester())
$$"""

_READER = """CREATE OR REPLACE FUNCTION public.m3_claim_reader(t uuid, c uuid, sid uuid)
 RETURNS boolean LANGUAGE sql {definer} AS $$
 SELECT category_access(t,c) AND EXISTS(SELECT 1 FROM claims k WHERE k.tenant_id=t AND k.category_id=c AND k.id=sid
 AND CASE WHEN k.status<>'active' THEN k.human_owner_id=scope_requester() OR EXISTS(
  SELECT 1 FROM object_audiences a WHERE a.tenant_id=t AND a.category_id=c AND a.object_type='claims'
   AND a.subject_id=k.id AND a.owner_id=k.human_owner_id AND a.principal_id=scope_requester())
 WHEN k.privacy='private' AND k.proposal_id IS NOT NULL THEN {private}
 ELSE source_object_audience(t,c,'claims',k.id,k.human_owner_id,k.visibility)
  AND m3_evidence_source_reader(t,c,k.source_kind,coalesce(k.artifact_id,k.snapshot_id)) END)
$$"""
_PROPOSAL = "m3_proposal_reader(t,c,k.proposal_id)"
PREVIOUS_READER = _READER.format(definer=DEFINER, private=_PROPOSAL)
READER = _READER.format(
    definer=DEFINER, private=f"({_PROPOSAL} OR public.g0_claim_reader(t,c,k.id))"
)

_DIRECT = (
    "JOIN definition_sources s ON s.tenant_id=p.tenant_id AND s.definition_id=r.definition_id\n"
    "  JOIN artifact_versions a ON a.tenant_id=p.tenant_id AND a.category_id=p.category_id AND a.id=s.artifact_id"
)
_STANDS_ON = (
    "JOIN g0_cited_artifacts(p.tenant_id,r.definition_id) s ON true\n"
    "  JOIN artifact_versions a ON a.tenant_id=p.tenant_id AND a.category_id=p.category_id AND a.id=s.artifact"
)
assert PREVIOUS_OBJECTS.count(_DIRECT) == 1
OBJECTS = PREVIOUS_OBJECTS.replace(_DIRECT, _STANDS_ON)

_G0_DIRECT = (
    "JOIN definition_sources s ON s.tenant_id=d.tenant_id AND s.definition_id=d.created_definition_id\n"
    "  JOIN artifact_versions a ON a.tenant_id=d.tenant_id AND a.category_id=d.category_id\n"
    "   AND a.id=s.artifact_id AND a.owner_id=d.owner_id"
)
_G0_STANDS_ON = (
    "JOIN g0_cited_artifacts(d.tenant_id,d.created_definition_id) s ON true\n"
    "  JOIN artifact_versions a ON a.tenant_id=d.tenant_id AND a.category_id=d.category_id\n"
    "   AND a.id=s.artifact AND a.owner_id=d.owner_id"
)
assert PREVIOUS_G0_SOURCE.count(_G0_DIRECT) == 1
_REPLACE = ("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
G0_SOURCE = PREVIOUS_G0_SOURCE.replace(_G0_DIRECT, _G0_STANDS_ON).replace(*_REPLACE)

_SIGNATURES = ("g0_cited_artifacts(uuid,uuid)", "g0_claim_reader(uuid,uuid,uuid)")

UP_SQL = [
    CITED_SQL,
    CLAIM_READER_SQL,
    *(f"REVOKE ALL ON FUNCTION public.{name} FROM PUBLIC,pdos_agent" for name in _SIGNATURES),
    # The application asks only whether the requester itself reads one fact this way;
    # the list of sources is reached through definer functions alone.
    f"GRANT EXECUTE ON FUNCTION public.{_SIGNATURES[1]} TO pdos_next_app",
    OBJECTS,
    G0_SOURCE,
    READER,
    # Current members get the sources behind the facts their definition cites.
    BACKFILL_SQL,
]

# Audience rows already written stay, as in s0_0958.
DOWN_SQL = [
    PREVIOUS_READER,
    PREVIOUS_G0_SOURCE.replace(*_REPLACE),
    PREVIOUS_OBJECTS,
    *(f"DROP FUNCTION public.{name}" for name in reversed(_SIGNATURES)),
]
