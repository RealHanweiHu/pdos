"""P271: universal whole-run undo registry (`run_reverted_records`).

Records AI T0 draft/additive receipts reverted by a human-confirmed ``ai.run.revert``
without requiring bespoke per-table trigger patches for every append-only domain table.
Append-only; tenant RLS + category access; ``pdos_agent`` has no write grant.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0989"
down_revision = "s0_0988"
branch_labels = depends_on = None

TABLE = "run_reverted_records"
_REVOKED = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"
_TENANT = "tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid"
_HUMAN = (
    "public.scope_actor()=public.scope_requester() AND EXISTS(SELECT 1 FROM public.principals h"
    " WHERE h.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid"
    " AND h.id=public.scope_actor() AND h.kind='human' AND h.active)"
)

SCHEMA_SQL = (
    f"""CREATE TABLE public.{TABLE} (
        category_id UUID NOT NULL,
        product_id UUID,
        run_id UUID NOT NULL,
        revert_receipt_id UUID NOT NULL,
        original_receipt_id UUID NOT NULL,
        operation VARCHAR(80) NOT NULL,
        subject_type VARCHAR(64) NOT NULL,
        subject_id UUID NOT NULL,
        subject_revision INTEGER NOT NULL,
        reverted_by UUID NOT NULL,
        id UUID NOT NULL,
        tenant_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        PRIMARY KEY (id),
        UNIQUE (tenant_id, id),
        CONSTRAINT uq_run_reverted_records_original_receipt UNIQUE (tenant_id, original_receipt_id),
        FOREIGN KEY(tenant_id, revert_receipt_id) REFERENCES public.action_receipts (tenant_id, id),
        FOREIGN KEY(tenant_id, original_receipt_id) REFERENCES public.action_receipts (tenant_id, id),
        FOREIGN KEY(tenant_id, reverted_by) REFERENCES public.principals (tenant_id, id)
    )""",
    f"CREATE INDEX ix_{TABLE}_tenant_id ON public.{TABLE} (tenant_id)",
    f"CREATE INDEX ix_{TABLE}_category_id ON public.{TABLE} (category_id)",
    f"CREATE INDEX ix_{TABLE}_run_id ON public.{TABLE} (run_id)",
    f"CREATE INDEX ix_{TABLE}_subject ON public.{TABLE} (tenant_id, subject_type, subject_id)",
    f"ALTER TABLE public.{TABLE} ENABLE ROW LEVEL SECURITY",
    f"ALTER TABLE public.{TABLE} FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY owner_internal ON public.{TABLE} TO pdos_next_owner USING(true) WITH CHECK(true)",
    f"REVOKE ALL ON public.{TABLE} FROM {_REVOKED}",
    f"GRANT SELECT,INSERT ON public.{TABLE} TO pdos_next_app",
    f"CREATE POLICY {TABLE}_read ON public.{TABLE} FOR SELECT TO pdos_next_app"
    f" USING({_TENANT} AND public.category_access(tenant_id,category_id))",
    f"CREATE POLICY {TABLE}_insert ON public.{TABLE} FOR INSERT TO pdos_next_app"
    f" WITH CHECK({_TENANT} AND public.category_access(tenant_id,category_id,true)"
    f" AND {_HUMAN} AND reverted_by=public.scope_actor()"
    f" AND category_id=nullif(current_setting('pdos.category_id',true),'')::uuid)",
    f"CREATE TRIGGER {TABLE}_append_only BEFORE UPDATE OR DELETE ON public.{TABLE}"
    " FOR EACH ROW EXECUTE FUNCTION public.kernel_append_only()",
)


def upgrade() -> None:
    ordinary_owner()
    for statement in SCHEMA_SQL:
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    op.execute(f"DROP TABLE public.{TABLE}")
    op.execute("SET LOCAL ROLE NONE")
