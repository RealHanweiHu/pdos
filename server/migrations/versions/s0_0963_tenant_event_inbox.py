"""Preserve the scope of tenant-wide model configuration events in the dispatcher inbox."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0963"
down_revision = "s0_0962"
branch_labels = depends_on = None

# A category-less inbox receipt must refer to the actual tenant-scoped event.
# The existing bind/protect triggers and ordinary read policies still apply.
UPGRADE_SQL = (
    """CREATE OR REPLACE FUNCTION public.check_tenant_event_inbox() RETURNS trigger
       LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
       BEGIN
         IF NEW.product_id IS NOT NULL OR NOT EXISTS (
           SELECT 1 FROM public.outbox_events e
           WHERE e.tenant_id=NEW.tenant_id AND e.id=NEW.event_id
             AND e.category_id IS NULL AND e.type='model.configuration_saved'
         ) THEN RAISE EXCEPTION 'Tenant inbox scope must match the source event'
           USING ERRCODE='23514'; END IF;
         RETURN NEW;
       END $$""",
    "REVOKE ALL ON FUNCTION public.check_tenant_event_inbox() FROM PUBLIC",
    """CREATE OR REPLACE TRIGGER check_tenant_event_inbox
       BEFORE INSERT OR UPDATE OF tenant_id,event_id,category_id,product_id
       ON public.inbox_deliveries FOR EACH ROW WHEN (NEW.category_id IS NULL)
       EXECUTE FUNCTION public.check_tenant_event_inbox()""",
    "ALTER TABLE public.inbox_deliveries ALTER COLUMN category_id DROP NOT NULL",
)


def upgrade():
    ordinary_owner()
    for statement in UPGRADE_SQL:
        op.execute(statement)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    # PostgreSQL refuses this downgrade atomically if it would invalidate
    # a persisted tenant-level receipt. Delivery history is never rewritten.
    op.execute("ALTER TABLE public.inbox_deliveries ALTER COLUMN category_id SET NOT NULL")
    op.execute("DROP TRIGGER check_tenant_event_inbox ON public.inbox_deliveries")
    op.execute("DROP FUNCTION public.check_tenant_event_inbox()")
    op.execute("SET LOCAL ROLE NONE")
