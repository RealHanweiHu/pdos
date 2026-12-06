"""Partial index on candidate decision events to avoid full JSONB/RLS scans in run_decisions."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0968"
down_revision = "s0_0967"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE INDEX ix_agent_run_events_candidate_decisions
            ON agent_run_events (tenant_id, run_id, sequence)
            WHERE body->>'type' IN (
                'domain_candidate', 'snapshot_candidate', 'verification_candidate'
            )
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP INDEX ix_agent_run_events_candidate_decisions")
    op.execute("SET LOCAL ROLE NONE")
