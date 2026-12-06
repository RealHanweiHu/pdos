"""Composite B-Tree indexes for hot personal, project overview, and activity read queries."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0969"
down_revision = "s0_0968"
branch_labels = depends_on = None

INDEXES = (
    (
        "ix_grants_tenant_principal",
        "grants (tenant_id, principal_id)",
    ),
    (
        "ix_action_receipts_category_product_created",
        "action_receipts (tenant_id, category_id, product_id, created_at)",
    ),
    (
        "ix_outbox_events_category_receipt",
        "outbox_events (tenant_id, category_id, receipt_id)",
    ),
    (
        "ix_projects_tenant_created_id",
        "projects (tenant_id, created_at, id)",
    ),
    (
        "ix_project_open_items_tenant_project",
        "project_open_items (tenant_id, project_id)",
    ),
    (
        "ix_work_task_currents_tenant_state",
        "work_task_currents (tenant_id, state)",
    ),
    (
        "ix_work_task_currents_tenant_project",
        "work_task_currents (tenant_id, project_id)",
    ),
    (
        "ix_work_commitment_currents_tenant_promisor",
        "work_commitment_currents (tenant_id, promisor_id)",
    ),
    (
        "ix_work_commitment_currents_tenant_recipient",
        "work_commitment_currents (tenant_id, recipient_id)",
    ),
    (
        "ix_project_status_updates_project_created",
        "project_status_updates (tenant_id, project_id, created_at, id)",
    ),
)


def upgrade():
    ordinary_owner()
    for name, target in INDEXES:
        op.execute(f"CREATE INDEX {name} ON {target}")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for name, _ in reversed(INDEXES):
        op.execute(f"DROP INDEX {name}")
    op.execute("SET LOCAL ROLE NONE")
