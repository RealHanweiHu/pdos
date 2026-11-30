"""Validate each read against the model selected for its execution profile."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0949_memory_tool_call_copies import _definition, _run

revision = "s0_0960"
down_revision = "s0_0959"
branch_labels = None
depends_on = None

LEGACY = "isolation IN ('extract','assistant_extract','assistant_compare')"
FROZEN = f"""(CASE WHEN r.versions ? 'task_routing'
      THEN isolation <> 'main' AND (r.versions->'task_routing'->'registrations') ? isolation
      ELSE {LEGACY} END)"""


def replace_condition(old, new):
    ordinary_owner()
    connection = op.get_bind()
    definition = _definition(connection, "public.kernel_read_guard()")
    before = "AND " + old + " THEN\n  model_facts="
    after = "AND " + new + " THEN\n  model_facts="
    if definition.count(before) != 1:
        raise RuntimeError("Unexpected model provenance guard")
    _run(connection, definition.replace(before, after))
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    replace_condition(LEGACY, FROZEN)


def downgrade():
    replace_condition(FROZEN, LEGACY)
