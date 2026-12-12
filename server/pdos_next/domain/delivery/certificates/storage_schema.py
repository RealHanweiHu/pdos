"""RLS and exact named receipt for each certificate revision (frozen in s0_1016)."""

from pdos_next.domain.named_records import storage

from .models import CertificateCurrent, CertificateVersion

READ = (
    "public.category_access(tenant_id,category_id) AND "
    "({t}.visibility='category' OR {t}.owner_id=public.scope_requester()) AND "
    "EXISTS(SELECT FROM public.projects p WHERE p.tenant_id={t}.tenant_id "
    "AND p.product_id={t}.product_id AND p.id={t}.project_id)"
)
ATOM = """
 -- Serialize the selected project's status with closure through the end of this write.
 PERFORM 1 FROM public.projects prj WHERE prj.id=NEW.project_id AND prj.tenant_id=NEW.tenant_id
    AND prj.product_id=NEW.product_id AND prj.status='active' FOR SHARE;
 IF NOT FOUND OR NEW.body->>'project_id' IS DISTINCT FROM NEW.project_id::text THEN
   RAISE EXCEPTION 'certificate requires its confirmed active project' USING ERRCODE='23514';
 END IF;
 IF NOT EXISTS(SELECT FROM public.confirmations c
    WHERE c.id=r.confirmation_id AND c.tenant_id=NEW.tenant_id AND c.consumed
      AND c.operation=NEW.operation AND c.actor_id=NEW.actor_id AND c.product_id=NEW.product_id
      AND c.expires_at>r.created_at AND c.snapshot=NEW.command->'review'
      AND c.snapshot->'after' = (NEW.body-'record_id')
      AND c.xmin=pg_current_xact_id()::text::xid)
 OR EXISTS(SELECT FROM jsonb_array_elements(NEW.body->'configurations') ref
           WHERE NOT EXISTS (SELECT FROM public.engineering_configurations e
             WHERE e.tenant_id=NEW.tenant_id AND e.product_id=NEW.product_id
               AND e.id=(ref->>'id')::uuid AND e.revision=(ref->>'revision')::int))
 OR EXISTS(SELECT FROM jsonb_array_elements(NEW.sources) ref
           WHERE NOT EXISTS (SELECT FROM public.artifact_versions a
             WHERE a.tenant_id=NEW.tenant_id AND a.product_id=NEW.product_id
               AND a.id=(ref->>'id')::uuid AND a.revision=(ref->>'revision')::int
               AND a.original_id IS NOT NULL))
 OR NEW.sources IS DISTINCT FROM NEW.body->'reports'
 THEN RAISE EXCEPTION 'certificate requires confirmed scope and original reports'
 USING ERRCODE='23514'; END IF;
"""
CHAIN = storage.Chain(
    versions=CertificateVersion,
    currents=CertificateCurrent,
    subject="product_certificate",
    prefix="product_certificate",
    read=READ,
    visibility=True,
    current_scope_updates=("project_id",),
    extra_atom=ATOM,
    history="Certificate history requires s0_1016",
)


def upgrade_sql():
    return storage.upgrade_sql(CHAIN)


def downgrade_sql():
    return storage.downgrade_sql(CHAIN)
