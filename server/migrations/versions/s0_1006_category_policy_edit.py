"""Let a category-readable human manager record a confirmed category policy edit."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1006"
down_revision = "s0_1005"
branch_labels = None
depends_on = None


# These additional policies apply only to the app role. Ordinary category
# readers gain no write access, and no existing function or policy is replaced.
MANAGER = """
CREATE FUNCTION category_policy_manager(t uuid,c uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT scope_actor()=scope_requester() AND category_access(t,c)
 AND EXISTS (SELECT 1 FROM principals p WHERE p.id=scope_actor() AND p.tenant_id=t
              AND p.active AND p.kind='human')
 AND EXISTS (SELECT 1 FROM categories k WHERE k.id=c AND k.tenant_id=t AND k.status='active'
              AND (k.owner_id=scope_actor() OR account_administrator()))
$$;
REVOKE ALL ON FUNCTION category_policy_manager(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION category_policy_manager(uuid,uuid) TO pdos_next_app;
"""

# RLS may hide an existing private Current. Expose only the right to fall back,
# never the publication's identity, source, author, state or settings.
FALLBACK = """
CREATE FUNCTION category_policy_fallback_allowed(
 t uuid,c uuid,p uuid,j uuid,family text,purpose text
) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT c=nullif(current_setting('pdos.category_id',true),'')::uuid AND category_access(t,c)
 AND EXISTS (SELECT 1 FROM projects pr
   WHERE pr.tenant_id=t AND pr.category_id=c AND pr.id=j AND pr.product_id=p AND pr.status='active'
    AND (pr.visibility='category' OR pr.owner_id=scope_requester() OR EXISTS (
     SELECT 1 FROM object_audiences a WHERE a.tenant_id=t AND a.category_id=c
      AND a.object_type='projects' AND a.subject_id=pr.id AND a.principal_id=scope_requester())))
 AND CASE family
  WHEN 'quality' THEN NOT EXISTS (SELECT 1 FROM quality_current_policies v
   WHERE v.tenant_id=t AND v.category_id=c AND v.product_id=p AND v.project_id=j AND v.purpose=$6)
  WHEN 'change' THEN NOT EXISTS (SELECT 1 FROM controlled_change_policy_currents v
   JOIN controlled_change_policy_facts f ON f.tenant_id=v.tenant_id AND f.id=v.fact_id
   WHERE v.tenant_id=t AND v.category_id=c AND v.product_id=p AND v.project_id=j
    AND f.purpose=$6)
  WHEN 'release' THEN NOT EXISTS (SELECT 1 FROM release_policy_currents v
   WHERE v.tenant_id=t AND v.category_id=c AND v.product_id=p AND v.project_id=j
    AND v.purpose_sha256=encode(sha256(convert_to($6,'UTF8')),'hex'))
  WHEN 'build' THEN NOT EXISTS (SELECT 1 FROM build_operational_current v
   WHERE v.tenant_id=t AND v.category_id=c AND v.product_id=p AND v.project_id=j)
  ELSE false END
$$;
REVOKE ALL ON FUNCTION category_policy_fallback_allowed(uuid,uuid,uuid,uuid,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION category_policy_fallback_allowed(uuid,uuid,uuid,uuid,text,text)
 TO pdos_next_app;
"""

PROOF = """
 category_policy_manager(tenant_id,category_id) AND actor_id=scope_actor()
 AND operation='category.policy_defaults.update' AND product_id IS NULL
 AND subject_type='category' AND subject_id=category_id
 AND snapshot->>'operation'=operation AND jsonb_typeof(snapshot->'proposed')='object'
"""

NEW_ARTIFACT = """
 category_policy_manager(tenant_id,category_id) AND owner_id=scope_actor()
 AND product_id IS NULL AND original_id IS NULL AND revision=1
 AND visibility='category' AND status='active' AND source_label='品类默认政策'
 AND EXISTS (SELECT 1 FROM confirmations c WHERE c.tenant_id=artifact_versions.tenant_id
   AND c.category_id=artifact_versions.category_id AND c.actor_id=scope_actor()
   AND c.operation='category.policy_defaults.update' AND c.consumed
   AND c.xmin=pg_current_xact_id()::text::xid AND c.product_id IS NULL
   AND c.subject_type='category' AND c.subject_id=c.category_id
   AND CASE WHEN artifact_versions.content IS JSON OBJECT THEN
    artifact_versions.content::jsonb=jsonb_build_object(
     'settings',c.snapshot->'proposed','revision',c.snapshot->'revision',
     'template',c.snapshot->'template') ELSE false END)
"""

RECEIPT = """
 category_policy_manager(tenant_id,category_id) AND actor_id=scope_actor()
 AND requester_id=actor_id AND run_id IS NULL AND agent_run_id IS NULL
 AND product_id IS NULL AND visibility='category' AND (
  (operation='category.policy_defaults.update' AND subject_type='category_policy_defaults'
   AND subject_id=category_id AND EXISTS (SELECT 1 FROM confirmations c
    JOIN artifact_versions a ON a.id::text=
       action_receipts.result->'policy_defaults'->>'artifact_id'
    WHERE c.id=action_receipts.confirmation_id AND c.tenant_id=action_receipts.tenant_id
     AND c.category_id=action_receipts.category_id AND c.actor_id=scope_actor()
     AND c.operation=action_receipts.operation AND c.consumed AND c.product_id IS NULL
     AND c.subject_type='category' AND c.subject_id=c.category_id
     AND c.xmin=pg_current_xact_id()::text::xid
     AND a.xmin=c.xmin AND a.tenant_id=c.tenant_id AND a.category_id=c.category_id
     AND a.owner_id=c.actor_id AND a.source_label='品类默认政策' AND a.original_id IS NULL
     AND a.product_id IS NULL
     AND CASE WHEN a.content IS JSON OBJECT THEN
       a.content::jsonb=(action_receipts.result->'policy_defaults')-'artifact_id'
       AND a.content::jsonb->'settings'=c.snapshot->'proposed' ELSE false END))
  OR (operation='evidence.artifact.register' AND subject_type='artifact'
   AND subject_revision=1 AND confirmation_id IS NULL AND EXISTS (SELECT 1 FROM artifact_versions a
    WHERE a.id=action_receipts.subject_id AND a.tenant_id=action_receipts.tenant_id
     AND a.category_id=action_receipts.category_id AND a.owner_id=scope_actor()
     AND a.xmin=pg_current_xact_id()::text::xid AND a.product_id IS NULL AND a.original_id IS NULL
     AND a.source_label='品类默认政策' AND a.status='active' AND a.visibility='category')))
"""

SATELLITE = """
 actor_id=scope_actor() AND EXISTS (SELECT 1 FROM action_receipts r
  WHERE r.id=receipt_id AND r.tenant_id={table}.tenant_id AND r.category_id={table}.category_id
   AND r.xmin=pg_current_xact_id()::text::xid AND r.product_id IS NULL
   AND r.actor_id=scope_actor() AND r.requester_id=scope_requester()
   AND r.run_id IS NULL AND r.agent_run_id IS NULL AND (
    (r.operation='category.policy_defaults.update' AND r.subject_type='category_policy_defaults'
     AND r.subject_id=r.category_id AND r.confirmation_id IS NOT NULL)
    OR (r.operation='evidence.artifact.register' AND r.subject_type='artifact'
     AND EXISTS (SELECT 1 FROM artifact_versions a WHERE a.id=r.subject_id
      AND a.tenant_id=r.tenant_id AND a.category_id=r.category_id AND a.owner_id=r.actor_id
      AND a.xmin=r.xmin AND a.product_id IS NULL AND a.source_label='品类默认政策')))
   AND {same_event})
"""


def upgrade():
    ordinary_owner()
    op.execute(FALLBACK)
    op.execute(MANAGER)
    op.execute(f"""CREATE POLICY category_policy_preview ON confirmations
        FOR INSERT TO pdos_next_app
        WITH CHECK (({PROOF}) AND NOT consumed)""")
    op.execute(f"""CREATE POLICY category_policy_consume ON confirmations
        FOR UPDATE TO pdos_next_app
        USING (({PROOF}) AND NOT consumed) WITH CHECK (({PROOF}) AND consumed)""")
    op.execute(f"""CREATE POLICY category_policy_original ON artifact_versions
        FOR INSERT TO pdos_next_app
        WITH CHECK ({NEW_ARTIFACT})""")
    op.execute(f"""CREATE POLICY category_policy_receipt ON action_receipts
        FOR INSERT TO pdos_next_app
        WITH CHECK ({RECEIPT})""")
    for table, exact in (
        ("audit_entries", "r.operation=audit_entries.operation"),
        (
            "outbox_events",
            """r.subject_id=outbox_events.subject_id
            AND r.subject_revision=outbox_events.subject_revision
            AND (r.operation,outbox_events.type) IN
            (('category.policy_defaults.update','category.policy_defaults_updated'),
             ('evidence.artifact.register','artifact.registered'))""",
        ),
    ):
        condition = SATELLITE.format(table=table, same_event=exact)
        op.execute(f"""CREATE POLICY category_policy_satellite ON {table}
            FOR INSERT TO pdos_next_app
            WITH CHECK ({condition})""")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for table, name in (
        ("outbox_events", "satellite"),
        ("audit_entries", "satellite"),
        ("action_receipts", "receipt"),
        ("artifact_versions", "original"),
        ("confirmations", "consume"),
        ("confirmations", "preview"),
    ):
        op.execute(f"DROP POLICY category_policy_{name} ON {table}")
    op.execute("DROP FUNCTION category_policy_manager(uuid,uuid)")
    op.execute("DROP FUNCTION category_policy_fallback_allowed(uuid,uuid,uuid,uuid,text,text)")
    op.execute("SET LOCAL ROLE NONE")
