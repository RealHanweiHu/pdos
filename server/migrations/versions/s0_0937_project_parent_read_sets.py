"""Resolve visible parent identities once per statement on project collections."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0937"
down_revision = "s0_0936"
branch_labels = depends_on = None

# Each pair is (child field, visible parent field). Keep every original binding.
PROJECT = (("tenant_id", "tenant_id"), ("project_id", "id"))
WORK = (
    ("tenant_id", "tenant_id"),
    ("category_id", "category_id"),
    ("product_id", "product_id"),
    ("project_id", "id"),
    ("owner_id", "owner_id"),
    ("visibility", "visibility"),
)
PLAN = (
    ("tenant_id", "tenant_id"),
    ("product_id", "product_id"),
    ("project_id", "project_id"),
    ("plan_id", "id"),
)
PRODUCT = (("tenant_id", "tenant_id"), ("category_id", "category_id"), ("product_id", "id"))


def parent_test(table, parent, fields, *, batched):
    if batched:
        child_keys = ", ".join(f"{table}.{child}" for child, _ in fields)
        parent_keys = ", ".join(f"p.{key}" for _, key in fields)
        # category_access on the child already requires this transaction's tenant.
        # The subquery uses the caller's ordinary parent RLS in the same snapshot.
        return f"""({child_keys}) IN (
            SELECT {parent_keys} FROM {parent} p
            WHERE p.tenant_id = nullif(current_setting('pdos.tenant_id', true), '')::uuid
        )"""
    pairs = " AND ".join(f"p.{key} = {table}.{child}" for child, key in fields)
    return f"EXISTS (SELECT 1 FROM {parent} p WHERE {pairs})"


def set_reads(batched):
    ordinary_owner()
    for table, policy, parents in (
        ("project_tasks", "category_scope", (("plan_revisions", PLAN), ("products", PRODUCT))),
        (
            "project_work_packages",
            "category_scope",
            (("products", PRODUCT), ("plan_revisions", PLAN)),
        ),
        ("project_open_items", "m3_read", (("projects", PROJECT),)),
        *(
            (table, "work_read", (("projects", WORK),))
            for table in (
                "work_task_currents",
                "work_task_versions",
                "work_commitment_currents",
                "work_commitment_versions",
            )
        ),
    ):
        checks = ["category_access(tenant_id,category_id)"]
        checks.extend(
            parent_test(table, parent, fields, batched=batched) for parent, fields in parents
        )
        # ALTER only USING: keep the policy's original roles, command and WITH CHECK.
        op.execute(f"ALTER POLICY {policy} ON {table} USING ({' AND '.join(checks)})")
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    set_reads(True)


def downgrade():
    set_reads(False)
