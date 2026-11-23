"""Index the existing exact human work-candidate proof lookup."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0936"
down_revision = "s0_0935"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE INDEX ix_agent_event_work_candidate_command ON agent_run_events
        (tenant_id, ((body['command'::text] ->> 'command_id'::text)))
        WHERE body->>'type'='domain_candidate' AND body->>'kind'='work_followup'
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP INDEX ix_agent_event_work_candidate_command")
    op.execute("SET LOCAL ROLE NONE")
