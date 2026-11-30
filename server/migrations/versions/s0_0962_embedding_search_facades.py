"""Recognize genuine enterprise and memory facade reads in the query embedding ledger."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0949_memory_tool_call_copies import _definition, _run

revision = "s0_0962"
down_revision = "s0_0961"
branch_labels = depends_on = None

# The model call, position, digest of the whole facade request and frozen profile
# remain independently verified by the original guard.
EDITS = (
    (
        "p.tool NOT IN ('assistant.search','memory.search')",
        "p.tool NOT IN ('assistant.search','memory.search','workspace.search')",
    ),
    (
        "IF request->>'name' IS DISTINCT FROM p.tool\n",
        "IF request->>'name' IS DISTINCT FROM p.tool\n"
        "  OR (p.tool='workspace.search' AND NOT coalesce(\n"
        "    request->'arguments'->>'kind' IN ('enterprise','memory'),false))\n",
    ),
    (
        "CASE WHEN p.tool='memory.search' THEN 'memory_query_profile'",
        "CASE WHEN p.tool='memory.search' OR (p.tool='workspace.search' AND\n"
        "   request->'arguments'->>'kind'='memory') THEN 'memory_query_profile'",
    ),
)


def install(forward):
    ordinary_owner()
    connection = op.get_bind()
    definition = _definition(connection, "public.kernel_embedding_query_guard()")
    for previous, current in EDITS:
        before, after = (previous, current) if forward else (current, previous)
        if definition.count(before) != 1:
            raise RuntimeError("Unexpected query embedding provenance guard")
        definition = definition.replace(before, after)
    _run(connection, definition)
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    install(True)


def downgrade():
    install(False)
