"""Look up the identities in each source read set before testing their audiences."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0949_memory_tool_call_copies import _definition, _run

revision = "s0_0964"
down_revision = "s0_0963"
branch_labels = depends_on = None

SIGNATURE = "public.direct_source_set_visible(uuid,uuid,uuid,jsonb)"
LOOKUPS = (
    ("artifact_versions", "a", "(r->>'artifact_id')::uuid"),
    ("products", "m", "a.product_id"),
    ("uploaded_originals", "o", "a.original_id"),
)


def replace_joins(forward):
    ordinary_owner()
    connection = op.get_bind()
    definition = _definition(connection, SIGNATURE)
    for table, alias, identity in LOOKUPS:
        previous = f"LEFT JOIN {table} {alias} ON {alias}.id={identity}"
        # OFFSET 0 keeps this unique-key lookup correlated even for a generic
        # plan. All tenant, category, visibility and G0 predicates stay in ON.
        current = (
            f"LEFT JOIN LATERAL (SELECT * FROM {table} scoped WHERE scoped.id={identity} OFFSET 0)"
            f" {alias} ON true"
        )
        old, new = (previous, current) if forward else (current, previous)
        if definition.count(old) != 1:
            raise RuntimeError(f"Unexpected {table} join in source authority predicate")
        definition = definition.replace(old, new)
    _run(connection, definition)
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    replace_joins(True)


def downgrade():
    replace_joins(False)
