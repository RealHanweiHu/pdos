"""P273 W21 hot query indexes: work task assignee/recipient JSONB, agent_runs, cost_estimates."""

from alembic import op

revision = "s0_0990"
down_revision = "s0_0989"
branch_labels = None
depends_on = None

INDEXES = (
    (
        "ix_work_task_versions_open_assignee",
        "CREATE INDEX ix_work_task_versions_open_assignee "
        "ON work_task_versions (tenant_id, (body->>'assignee_id'), state, "
        "created_at DESC, task_id DESC) "
        "WHERE state IN ('assigned', 'accepted', 'in_progress', 'submitted')",
    ),
    (
        "ix_work_task_versions_verify_recipient",
        "CREATE INDEX ix_work_task_versions_verify_recipient "
        "ON work_task_versions (tenant_id, (body->>'recipient_id'), "
        "created_at DESC, task_id DESC) "
        "WHERE state = 'submitted'",
    ),
    (
        "ix_work_task_currents_tenant_version",
        "CREATE INDEX ix_work_task_currents_tenant_version "
        "ON work_task_currents (tenant_id, version_id)",
    ),
    (
        "ix_agent_runs_requester_recent",
        "CREATE INDEX ix_agent_runs_requester_recent "
        "ON agent_runs (tenant_id, requester_id, created_at DESC, id DESC)",
    ),
    (
        "ix_agent_runs_waiting_input",
        "CREATE INDEX ix_agent_runs_waiting_input "
        "ON agent_runs (tenant_id, requester_id, category_id, created_at DESC, id DESC) "
        "WHERE state = 'waiting_input'",
    ),
    (
        "ix_cost_estimates_project_recent",
        "CREATE INDEX ix_cost_estimates_project_recent "
        "ON cost_estimates (tenant_id, project_id, created_at DESC)",
    ),
)


def upgrade() -> None:
    for _, ddl in INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    for name, _ in reversed(INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {name}")
