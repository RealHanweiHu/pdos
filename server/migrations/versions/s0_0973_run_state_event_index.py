"""Partial index on run-state events for the project activity read (12-06 performance).

Each agent_run_events row pays the run-visibility policy before the type filter runs, so
the activity read visited every event of every project run (~39 per run, 0.7 ms each).
"""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0973"
down_revision = "s0_0972"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE INDEX ix_agent_run_events_run_states
            ON agent_run_events (tenant_id, run_id, sequence)
            WHERE body->>'type' IN (
                'accepted', 'needs_input', 'model_unavailable', 'reconciliation_required',
                'run_reconciled', 'finished', 'run_state'
            )
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP INDEX ix_agent_run_events_run_states")
    op.execute("SET LOCAL ROLE NONE")
