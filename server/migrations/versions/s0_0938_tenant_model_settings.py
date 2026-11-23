"""Keep the COMMON model-setting proof and receipt in tenant scope before any category exists."""

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0938"
down_revision = "s0_0937"
branch_labels = depends_on = None

TABLES = ("confirmations", "action_receipts", "audit_entries", "outbox_events", "request_keys")
# Children also have bind_receipt_category, which derives their scope from their actual receipt.
SHAPES = {
    "confirmations": """operation='model.configuration.save' AND product_id IS NULL
        AND subject_type='tenant_model' AND subject_id=tenant_id""",
    "action_receipts": """operation='model.configuration.save' AND product_id IS NULL
        AND subject_type='model_configuration' AND visibility='private'
        AND confirmation_id IS NOT NULL
        AND actor_id=requester_id AND run_id IS NULL AND agent_run_id IS NULL""",
    "audit_entries": "operation='model.configuration.save'",
    "outbox_events": "type='model.configuration_saved'",
}
ADMIN = """category_id IS NULL AND actor_id=scope_actor()
    AND tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
    AND nullif(current_setting('pdos.category_id',true),'') IS NULL AND kernel_admin_authorized()"""


def audience(table, tenant):
    product = f"""(category_access(tenant_id,category_id) AND (product_id IS NULL OR EXISTS
        (SELECT 1 FROM products p WHERE p.tenant_id={table}.tenant_id
         AND p.category_id={table}.category_id AND p.id={table}.product_id)))"""
    allowed = f"({product} OR (category_id IS NULL AND {SHAPES[table]}))" if tenant else product
    op.execute(f"ALTER POLICY model_audience ON {table} USING ({allowed}) WITH CHECK ({allowed})")


def replace_function(name, changes, forward):
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(to_regprocedure(:name))"), {"name": f"public.{name}()"}
    )
    for before, after in changes:
        needle, replacement = (before, after) if forward else (after, before)
        if definition.count(needle) != 1:
            raise RuntimeError(f"Unexpected {name} definition")
        definition = definition.replace(needle, replacement)
    op.get_bind().exec_driver_sql(definition, execution_options={"no_parameters": True})


def functions(forward):
    replace_function(
        "kernel_model_configuration_atom",
        [
            ("c.category_id=r.category_id", "c.category_id IS NOT DISTINCT FROM r.category_id"),
            (
                "c.subject_type='category' AND c.subject_id=r.category_id",
                """((c.subject_type='category' AND c.subject_id=r.category_id) OR
         (r.category_id IS NULL AND c.subject_type='tenant_model' AND c.subject_id=r.tenant_id
          AND r.confirmation_id=c.id AND c.revision=NEW.revision-1 AND EXISTS (
           SELECT 1 FROM public.request_keys k WHERE k.tenant_id=r.tenant_id AND k.receipt_id=r.id
            AND k.category_id IS NULL AND k.actor_id=r.actor_id AND k.digest=r.request_digest)))""",
            ),
            ("a.category_id=r.category_id", "a.category_id IS NOT DISTINCT FROM r.category_id"),
            ("o.category_id=r.category_id", "o.category_id IS NOT DISTINCT FROM r.category_id"),
        ],
        forward,
    )
    replace_function(
        "category_lifecycle_clock",
        [
            (
                "payload->>'operation' LIKE 'evidence.lifecycle.%'",
                """(payload->>'operation' LIKE 'evidence.lifecycle.%' OR
(payload->>'operation'='model.configuration.save' AND payload->>'category_id' IS NULL))""",
            ),
        ],
        forward,
    )


def confirmation_guard(forward):
    changes = [
        (
            f"{row.lower()}_material={row}.operation IN ",
            f"{row.lower()}_material=({row}.category_id IS NULL AND "
            f"{row}.operation='model.configuration.save') OR {row}.operation IN ",
        )
        for row in ("OLD", "NEW")
    ]
    replace_function("m3_material_confirmation_guard", changes, forward)


def upgrade():
    ordinary_owner()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN category_id DROP NOT NULL")
        predicate = ADMIN
        if table in SHAPES:
            shape = SHAPES[table]
            op.execute(
                f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_tenant_model "
                f"CHECK (category_id IS NOT NULL OR ({shape}))"
            )
            predicate += f" AND ({shape})"
        if table in ("action_receipts", "confirmations"):
            audience(table, True)
        else:
            predicate += f""" AND EXISTS (SELECT 1 FROM action_receipts r
              WHERE r.id={table}.receipt_id AND r.tenant_id={table}.tenant_id
              AND r.category_id IS NULL AND r.actor_id={table}.actor_id)"""
        op.execute(
            f"CREATE POLICY tenant_model_read ON {table} FOR SELECT TO pdos_next_app "
            f"USING ({predicate})"
        )
        op.execute(
            f"CREATE POLICY tenant_model_insert ON {table} FOR INSERT TO pdos_next_app "
            f"WITH CHECK ({predicate})"
        )
        if table == "confirmations":
            op.execute(
                f"CREATE POLICY tenant_model_consume ON confirmations FOR UPDATE "
                f"TO pdos_next_app USING ({predicate}) WITH CHECK ({predicate})"
            )
    confirmation_guard(True)
    functions(True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    # Restoring NOT NULL fails atomically if real tenant confirmations or receipts exist.
    confirmation_guard(False)
    functions(False)
    for table in reversed(TABLES):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN category_id SET NOT NULL")
        if table == "confirmations":
            op.execute("DROP POLICY tenant_model_consume ON confirmations")
        if table in ("action_receipts", "confirmations"):
            audience(table, False)
        for policy in ("tenant_model_insert", "tenant_model_read"):
            op.execute(f"DROP POLICY {policy} ON {table}")
        if table in SHAPES:
            op.execute(f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_tenant_model")
    op.execute("SET LOCAL ROLE NONE")
