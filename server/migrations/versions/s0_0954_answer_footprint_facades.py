"""Recognize D792 read facades (workspace.search / workspace.inspect) in answer footprint SQL."""

from alembic import op

from migrations.schema_answer_footprint import SCHEMA_SQL as PREVIOUS_SCHEMA_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0954"
down_revision = "s0_0953"
branch_labels = depends_on = None

UPGRADE_SQL = """
CREATE OR REPLACE FUNCTION public.knowledge_answer_sources_known(origin_id uuid, proof jsonb)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$

DECLARE valid boolean;
BEGIN
 WITH RECURSIVE
 -- Only the actual linked conversation is eligible. Merely sharing an owner or
 -- session is insufficient, and unrelated Runs are never scanned for UUIDs.
 origin AS MATERIALIZED (
  SELECT r.* FROM public.agent_runs r WHERE r.id=origin_id
   AND r.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
 ), lineage(id,path) AS (
  SELECT id,ARRAY[id] FROM origin
  UNION ALL
  SELECT p.id,l.path||p.id FROM lineage l JOIN public.agent_runs child ON child.id=l.id
   JOIN public.agent_runs p ON p.id=child.continued_from_id
   JOIN origin o ON p.tenant_id=o.tenant_id AND p.session_id=o.session_id
    AND p.requester_id=o.requester_id
   WHERE NOT p.id=ANY(l.path)
 ), retained_runs AS MATERIALIZED (
  SELECT r.* FROM public.agent_runs r JOIN lineage l ON l.id=r.id
   WHERE r.reverted_at IS NULL
 ), sealed_reads AS MATERIALIZED (
  -- kernel_read_guard sealed these exact bindings at claim/settle; terminal
  -- guards prohibit changing their results. Recheck the retained identity and
  -- completed model position, rather than trusting a read_kind tag or prose.
  -- D792: also resolve workspace.search / workspace.inspect via the sealed model call arguments.
  SELECT
   c.*,
   r.session_id,
   r.requester_id,
   CASE
    WHEN c.tool='workspace.search'
      AND m.result->'calls'->(c.execution_binding->>'response_index')::integer
        ->'arguments'->>'kind'='enterprise'
      THEN 'assistant.search'
    WHEN c.tool='workspace.inspect'
      AND m.result->'calls'->(c.execution_binding->>'response_index')::integer
        ->'arguments'->>'kind'='assistant_materials'
      THEN 'assistant.materials.read'
    WHEN c.tool='workspace.inspect'
      AND m.result->'calls'->(c.execution_binding->>'response_index')::integer
        ->'arguments'->>'kind'='assistant_citations'
      THEN 'assistant.citations.read'
    WHEN c.tool='workspace.inspect'
      AND m.result->'calls'->(c.execution_binding->>'response_index')::integer
        ->'arguments'->>'kind'='conversation_history'
      THEN 'conversation.history'
    ELSE c.tool
   END AS canon_tool
  FROM retained_runs r
   JOIN public.agent_tool_calls c ON c.tenant_id=r.tenant_id AND c.run_id=r.id
   JOIN public.agent_tool_calls m ON m.tenant_id=r.tenant_id AND m.run_id=r.id
    AND m.id::text=c.execution_binding->>'model_call_id'
   WHERE c.state='completed' AND c.error_code IS NULL AND c.receipt_id IS NULL
    AND (
      c.tool IN (
        'assistant.search','assistant.materials.read',
        'assistant.citations.read','conversation.history'
      )
      OR (
        c.tool='workspace.search'
        AND m.result->'calls'->(c.execution_binding->>'response_index')::integer
          ->'arguments'->>'kind'='enterprise'
      )
      OR (
        c.tool='workspace.inspect'
        AND m.result->'calls'->(c.execution_binding->>'response_index')::integer
          ->'arguments'->>'kind' IN (
            'assistant_materials','assistant_citations','conversation_history'
          )
      )
    )
    AND m.tool='model' AND m.state='completed' AND m.error_code IS NULL
    AND m.receipt_id IS NULL AND m.execution_binding->>'kind'='model'
    AND m.execution_binding->>'isolation'='main'
    AND c.execution_binding=jsonb_build_object(
      'kind','read','read_kind','ordinary/v1','proof_version',1,'graph','xiaopai','step','tools',
      'isolation','main','tenant_id',r.tenant_id,'category_id',r.category_id,
      'run_id',r.id,'session_id',r.session_id,'requester_id',r.requester_id,'writer_id',r.writer_id,
      'product_id',r.product_id,'proposal_id',r.proposal_id,
      'cancel_epoch',r.cancel_epoch-CASE WHEN r.state='cancelled' THEN 1 ELSE 0 END,
      'private_context',r.private_context,
      'data_categories',(SELECT coalesce(jsonb_agg(value ORDER BY value COLLATE "C"),'[]'::jsonb)
        FROM jsonb_array_elements_text(r.data_categories)),
      'customer_identities',r.customer_identities,'tool',c.tool,'call_key',c.call_key,
      'model_call_id',m.id,'response_index',c.execution_binding->'response_index',
      'model_version',m.execution_binding->'model_version',
      'model_route_digest',m.execution_binding->'model_route_digest',
      'tool_definitions_digest',m.execution_binding->'tool_definitions_digest',
      'prompt_digest',m.execution_binding->'prompt_digest')
    AND c.execution_binding->'cancel_epoch'=m.execution_binding->'cancel_epoch'
    AND m.execution_binding->'model_version'=r.versions->'model_version'
    AND m.execution_binding->'model_route_digest'=r.versions->'model_route_digest'
    AND m.execution_binding->'prompt_digest'=r.versions->'prompt_prefixes'->'main'
    AND (m.execution_binding->'tool_definitions_digest'=r.versions->'tool_definitions'->'main'
      OR coalesce(r.versions#>'{tool_disclosures,main,chain}','[]'::jsonb)
       @>jsonb_build_array(m.execution_binding->'tool_definitions_digest'))
    AND c.call_key='agent:'||r.id::text||':model:'||m.id::text||':'
      ||(c.execution_binding->>'response_index')
    AND m.result->'calls'->(c.execution_binding->>'response_index')::integer->>'name'=c.tool
    AND c.input_digest=encode(sha256(convert_to(public.kernel_read_canonical_json(
      jsonb_build_array(c.tool,m.result->'calls'->(c.execution_binding->>'response_index')::integer
       ->'arguments')),'UTF8')),'hex')
 ), disclosed_pages(value) AS (
  SELECT o.versions->'conversation_memory' FROM origin o
  UNION ALL
  SELECT c.result FROM sealed_reads c JOIN origin o ON c.run_id=o.id
   WHERE c.canon_tool='conversation.history'
 ), carried_runs(id) AS (
  SELECT id FROM origin
  UNION
  SELECT r.id FROM disclosed_pages page
   CROSS JOIN LATERAL jsonb_array_elements(coalesce(page.value->'turns','[]'::jsonb)) turn
   JOIN retained_runs r ON r.id::text=turn->>'run_id'
   WHERE turn->'historical_outcome' IS NOT NULL AND turn->'historical_outcome'<>'null'::jsonb
    AND NOT EXISTS(SELECT 1 FROM origin o WHERE coalesce(
      o.versions#>'{work_state,context_selection}',o.versions->'requested_context_selection',
      'null'::jsonb)<>'null'::jsonb)
  UNION
  SELECT r.id FROM origin o JOIN public.agent_work_states state
   ON state.tenant_id=o.tenant_id AND state.session_id=o.session_id
    AND state.revision::text=o.versions#>>'{work_state,revision}'
   JOIN retained_runs r ON r.id::text=state.body#>>'{current_goal,run_id}'
   WHERE (coalesce(jsonb_array_length(o.versions#>'{work_state,unfinished}'),0)>0
    OR coalesce(jsonb_array_length(o.versions#>'{work_state,questions}'),0)>0)
    AND coalesce(o.versions#>'{work_state,context_selection}',
      o.versions->'requested_context_selection','null'::jsonb)='null'::jsonb
 ), root_items AS MATERIALIZED (
  SELECT c.run_id,item FROM sealed_reads c
   CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.result->'items','[]'::jsonb)) item
   WHERE c.canon_tool IN ('assistant.search','assistant.materials.read')
 ), inherited_refs(run_id,ref) AS (
  SELECT r.id,ref FROM retained_runs r JOIN carried_runs carried ON carried.id=r.id
   CROSS JOIN LATERAL jsonb_array_elements(
    coalesce(r.versions#>'{work_state,citations}','[]'::jsonb)) ref
  UNION ALL
  SELECT c.run_id,ref FROM sealed_reads c JOIN carried_runs carried ON carried.id=c.run_id
   CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.result->'items','[]'::jsonb)) ref
   WHERE c.canon_tool='assistant.citations.read'
 ), disclosed_sources(value) AS (
  SELECT item FROM root_items root JOIN carried_runs carried ON carried.id=root.run_id
  UNION ALL
  -- A preview/reissued CID supplies no content identity itself: match it to the
  -- original completed root read in this same linked conversation.
  SELECT root.item FROM inherited_refs inherited JOIN root_items root
   ON root.run_id::text=inherited.ref->>'origin_run_id'
    AND root.item->>'citation_id'=inherited.ref->>'origin_citation_id'
 ),
 initial(value) AS (
  SELECT value FROM disclosed_sources
  UNION ALL
  SELECT value FROM public.agent_runs r,
   LATERAL jsonb_array_elements(
    coalesce(r.result#>'{result,assistant,sources}','[]'::jsonb)) entry(value)
   WHERE r.id=origin_id AND r.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
  UNION ALL
  SELECT jsonb_build_object('source_type','artifact','source_id',a.id,'source_revision',a.revision,
   'content_hash',a.content_hash,'category_id',a.category_id)
   FROM public.agent_runs r CROSS JOIN LATERAL jsonb_array_elements(r.read_sources) ref(value)
   JOIN public.artifact_versions a ON a.tenant_id=r.tenant_id
    AND (r.category_id IS NULL OR a.category_id=r.category_id)
    AND a.id::text=ref.value->>'artifact_id' AND a.revision::text=ref.value->>'expected_revision'
   WHERE r.id=origin_id AND r.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
 ), closure(value,seen) AS (
  SELECT value,ARRAY[value->>'source_id'] FROM initial
  UNION ALL
  SELECT child.value,parent.seen||(child.value->>'source_id') FROM closure parent
   JOIN public.knowledge_answer_reviews prior ON prior.subject_id::text=parent.value->>'source_id'
     AND prior.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
     AND parent.value->>'source_type'='knowledge'
   CROSS JOIN LATERAL jsonb_array_elements(prior.source_proof) child(value)
   WHERE NOT (child.value->>'source_id'=ANY(parent.seen))
 ) SELECT NOT EXISTS(SELECT 1 FROM jsonb_array_elements(proof) p WHERE NOT EXISTS(
  SELECT 1 FROM closure c WHERE c.value->>'source_type'=p->>'source_type'
   AND c.value->>'source_id'=p->>'source_id'
   AND c.value->>'source_revision'=p->>'source_revision'
   AND c.value->>'content_hash'=p->>'content_hash'
   AND c.value->>'category_id'=p->>'category_id')) INTO valid;
 RETURN jsonb_typeof(proof)='array' AND coalesce(valid,false);
EXCEPTION WHEN data_exception THEN RETURN false;
END

$function$
"""


def upgrade():
    ordinary_owner()
    op.get_bind().exec_driver_sql(UPGRADE_SQL, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for sql in PREVIOUS_SCHEMA_SQL:
        op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")
