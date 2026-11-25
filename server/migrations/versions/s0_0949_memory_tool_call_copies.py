"""Clear deleted personal note cards, alias expansions and derived pages in closed Runs."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0949"
down_revision = "s0_0948"
branch_labels = depends_on = None

TOOLS = ("memory.search", "assistant.search", "result.read")
_TOOLS_SQL = ",".join(f"'{name}'" for name in TOOLS)
_OPEN = "'queued','running','waiting_input'"
_RUNTIME_ROLES = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"

ENTRIES = """
CREATE FUNCTION public.memory_cleared_entries(entries jsonb,gone text[],card boolean)
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path TO pg_catalog, public, pg_temp
AS $memory$
 SELECT coalesce(jsonb_agg(CASE
   WHEN jsonb_typeof(e)='object' AND e->>'note_id'=ANY(gone)
   THEN CASE WHEN card THEN jsonb_build_object('kind','note') ELSE '{}'::jsonb END
    || jsonb_build_object('note_id',e->'note_id','revision',e->'revision',
       'cleared','note_deleted')
   ELSE e END ORDER BY n),'[]'::jsonb)
 FROM jsonb_array_elements(entries) WITH ORDINALITY AS x(e,n);
$memory$
"""

CLEARED = f"""
CREATE FUNCTION public.memory_tool_call_cleared(t uuid,run uuid,tool_name text,value jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path TO pg_catalog, public, pg_temp AS $memory$
DECLARE
 gone text[];
 cleared jsonb := value;
 parent public.agent_tool_calls%ROWTYPE;
BEGIN
 IF jsonb_typeof(value) IS DISTINCT FROM 'object' OR tool_name IS NULL
  OR tool_name NOT IN ({_TOOLS_SQL}) THEN
  RETURN value;
 END IF;
 -- The notes this Run's requester has deleted. An open Run still reads its own
 -- ledger rows by digest, so nothing is cleared until it has closed.
 SELECT coalesce(array_agg(d.note_id::text),'{{}}') INTO gone
  FROM public.agent_runs r
  JOIN public.memory_note_deletions d ON d.tenant_id=r.tenant_id AND d.owner_id=r.requester_id
  WHERE r.tenant_id=t AND r.id=run AND r.state NOT IN ({_OPEN});
 IF cardinality(gone)=0 THEN RETURN value; END IF;
 IF tool_name='result.read' THEN
  -- A page is a slice of its parent's serialized result. Once the parent has been
  -- cleared, or would be, the slice goes as a whole.
  IF coalesce(value->>'result_handle','') !~
    '^result:[a-f0-9]{{8}}(-[a-f0-9]{{4}}){{3}}-[a-f0-9]{{12}}:[a-f0-9]{{64}}$' THEN
   RETURN value;
  END IF;
  SELECT * INTO parent FROM public.agent_tool_calls p
   WHERE p.tenant_id=t AND p.run_id=run AND p.state='completed'
    AND p.id=substr(value->>'result_handle',8,36)::uuid
    AND p.tool IN ('memory.search','assistant.search');
  IF parent.id IS NULL THEN RETURN value; END IF;
  -- Stubs retain note IDs, so every derived page can be identified even
  -- when a parent was redacted earlier. Only this requester's tombstones count.
  IF jsonb_path_query_array(parent.result, '$.notes[*].note_id') ?| gone
   OR jsonb_path_query_array(parent.result, '$.retrieval.alias_expansion[*].note_id') ?| gone
   OR jsonb_path_query_array(parent.result, '$.personal_alias_expansion.applied[*].note_id') ?| gone
  THEN
   RETURN value || jsonb_build_object('preview','','cleared','note_deleted');
  END IF;
  RETURN value;
 END IF;
 IF tool_name='memory.search' THEN
  IF jsonb_typeof(value->'notes')='array' THEN
   cleared := jsonb_set(cleared,'{{notes}}',
    public.memory_cleared_entries(value->'notes',gone,true));
  END IF;
  IF jsonb_typeof(value#>'{{retrieval,alias_expansion}}')='array' THEN
   cleared := jsonb_set(cleared,'{{retrieval,alias_expansion}}',
    public.memory_cleared_entries(value#>'{{retrieval,alias_expansion}}',gone,false));
  END IF;
 ELSIF jsonb_typeof(value#>'{{personal_alias_expansion,applied}}')='array' THEN
  cleared := jsonb_set(cleared,'{{personal_alias_expansion,applied}}',
   public.memory_cleared_entries(value#>'{{personal_alias_expansion,applied}}',gone,false));
  -- The tokenizer merged the original query and all aliases; its lists no
  -- longer identify which note contributed each term, removed word or code.
  IF jsonb_typeof(value->'query_trace')='object' AND
   jsonb_path_query_array(value,'$.personal_alias_expansion.applied[*].note_id') ?| gone THEN
   cleared := jsonb_set(cleared,'{{query_trace}}',(value->'query_trace') ||
    '{{"terms":[],"removed":[],"codes":[],"families":[]}}'::jsonb);
  END IF;
 END IF;
 RETURN cleared;
END;
$memory$
"""

CLEARING = f"""
CREATE FUNCTION public.memory_tool_call_clearing(
 o public.agent_tool_calls,n public.agent_tool_calls)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path TO pg_catalog, public, pg_temp AS $memory$
 -- True only for the one change a completed row may still take: nothing but
 -- ``result`` differs, and the new ``result`` is the cleared form of the old one.
 SELECT coalesce(pg_trigger_depth()>0
  AND o.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
  AND o.state='completed' AND o.tool IN ({_TOOLS_SQL})
  AND n.result IS DISTINCT FROM o.result
  AND (to_jsonb(n)-'result')=(to_jsonb(o)-'result')
  AND n.result=public.memory_tool_call_cleared(o.tenant_id,o.run_id,o.tool,o.result),false);
$memory$
"""

CLEAR = f"""
CREATE FUNCTION public.memory_clear_tool_call_copies(t uuid,batch integer)
RETURNS TABLE(calls integer,note_cards integer,alias_expansions integer,result_pages integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, public, pg_temp AS $memory$
DECLARE
 c public.agent_tool_calls%ROWTYPE;
 cleared jsonb;
 pages integer;
BEGIN
 IF t IS NULL OR t IS DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid
  OR batch IS NULL OR batch NOT BETWEEN 1 AND 200 THEN
  RAISE EXCEPTION 'Clearing note copies requires the current tenant and a bounded batch'
   USING ERRCODE='42501';
 END IF;
 calls := 0; note_cards := 0; alias_expansions := 0; result_pages := 0;
 FOR c IN
  SELECT k.* FROM public.agent_tool_calls k
  JOIN public.agent_runs r ON r.tenant_id=k.tenant_id AND r.id=k.run_id
  WHERE k.tenant_id=t AND k.state='completed'
   AND k.tool IN ('memory.search','assistant.search')
   AND r.state NOT IN ({_OPEN})
   AND EXISTS(SELECT 1 FROM public.memory_note_deletions d
    WHERE d.tenant_id=r.tenant_id AND d.owner_id=r.requester_id)
   AND (k.result IS DISTINCT FROM
    public.memory_tool_call_cleared(k.tenant_id,k.run_id,k.tool,k.result)
    OR EXISTS(SELECT 1 FROM public.agent_tool_calls p
     WHERE p.tenant_id=k.tenant_id AND p.run_id=k.run_id AND p.tool='result.read'
      AND p.state='completed' AND p.result->>'result_handle' LIKE 'result:'||k.id::text||':%'
      AND p.result IS DISTINCT FROM
       public.memory_tool_call_cleared(p.tenant_id,p.run_id,p.tool,p.result)))
  ORDER BY k.id LIMIT batch FOR UPDATE OF k
 LOOP
  cleared := public.memory_tool_call_cleared(c.tenant_id,c.run_id,c.tool,c.result);
  note_cards := note_cards
   + (SELECT count(*) FROM jsonb_path_query(cleared,'$.notes[*].cleared'))
   - (SELECT count(*) FROM jsonb_path_query(c.result,'$.notes[*].cleared'));
  alias_expansions := alias_expansions
   + (SELECT count(*) FROM jsonb_path_query(cleared,'$.retrieval.alias_expansion[*].cleared'))
   + (SELECT count(*) FROM jsonb_path_query(cleared,
       '$.personal_alias_expansion.applied[*].cleared'))
   - (SELECT count(*) FROM jsonb_path_query(c.result,'$.retrieval.alias_expansion[*].cleared'))
   - (SELECT count(*) FROM jsonb_path_query(c.result,
       '$.personal_alias_expansion.applied[*].cleared'));
  UPDATE public.agent_tool_calls k SET result=cleared
   WHERE k.tenant_id=t AND k.id=c.id AND k.result IS DISTINCT FROM cleared;
  UPDATE public.agent_tool_calls p
   SET result=public.memory_tool_call_cleared(p.tenant_id,p.run_id,p.tool,p.result)
   WHERE p.tenant_id=t AND p.run_id=c.run_id AND p.tool='result.read' AND p.state='completed'
    AND p.result->>'result_handle' LIKE 'result:'||c.id::text||':%'
    AND p.result IS DISTINCT FROM
     public.memory_tool_call_cleared(p.tenant_id,p.run_id,p.tool,p.result);
  GET DIAGNOSTICS pages = ROW_COUNT;
  result_pages := result_pages + pages;
  calls := calls + 1;
 END LOOP;
 RETURN NEXT;
END;
$memory$
"""

_SIGNATURES = (
    "public.memory_clear_tool_call_copies(uuid,integer)",
    "public.memory_tool_call_clearing(public.agent_tool_calls,public.agent_tool_calls)",
    "public.memory_tool_call_cleared(uuid,uuid,text,jsonb)",
    "public.memory_cleared_entries(jsonb,text[],boolean)",
)

FUNCTIONS_SQL = [
    ENTRIES,
    CLEARED,
    CLEARING,
    CLEAR,
    *(f"REVOKE ALL ON FUNCTION {signature} FROM {_RUNTIME_ROLES}" for signature in _SIGNATURES),
    # kernel_call_guard runs as whoever updates the row, so the application role
    # must be able to ask whether a change is this exception.
    f"GRANT EXECUTE ON FUNCTION {_SIGNATURES[1]} TO pdos_next_app",
    # The daily pass runs under the dispatch role, like checkpoint_retention_owners.
    f"GRANT EXECUTE ON FUNCTION {_SIGNATURES[0]} TO pdos_next_dispatch",
]

# The exception is inserted in front of one anchor in each guard as it then stands,
# so whatever later revisions did to the rest of either function is kept.
_EXCEPTION = (
    "/* D484 */ IF TG_OP='UPDATE' THEN IF OLD.state='completed' AND OLD.tool IN "
    f"({_TOOLS_SQL}) THEN IF public.memory_tool_call_clearing(OLD,NEW) "
    "THEN RETURN NEW; END IF; END IF; END IF;\n "
)
GUARDS = {
    "public.kernel_call_guard()": "IF TG_OP='UPDATE' AND (NEW.run_id<>OLD.run_id",
    "public.kernel_read_guard()": "IF NOT (b ? 'read_kind') THEN RETURN NEW; END IF;",
}


def _run(connection, statement):
    connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def _definition(connection, signature):
    definition = connection.exec_driver_sql(
        "SELECT pg_get_functiondef(to_regprocedure(%s))", (signature,)
    ).scalar()
    if definition is None:
        raise RuntimeError(f"Guard not found; nothing was changed: {signature}")
    return definition


def upgrade():
    ordinary_owner()
    connection = op.get_bind()
    patched = {}
    for signature, anchor in GUARDS.items():
        definition = _definition(connection, signature)
        if definition.count(anchor) != 1 or _EXCEPTION in definition:
            raise RuntimeError(f"Guard anchor changed; nothing was changed: {signature}")
        patched[signature] = definition.replace(anchor, _EXCEPTION + anchor, 1)
    for statement in FUNCTIONS_SQL:
        _run(connection, statement)
    for definition in patched.values():
        _run(connection, definition)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    """Rows already cleared stay cleared: the words are gone and cannot be put back."""
    ordinary_owner()
    connection = op.get_bind()
    restored = {}
    for signature in GUARDS:
        definition = _definition(connection, signature)
        if definition.count(_EXCEPTION) != 1:
            raise RuntimeError(f"Guard exception not found; nothing was changed: {signature}")
        restored[signature] = definition.replace(_EXCEPTION, "", 1)
    for definition in restored.values():
        _run(connection, definition)
    for signature in _SIGNATURES:
        _run(connection, f"DROP FUNCTION {signature}")
    op.execute("SET LOCAL ROLE NONE")
