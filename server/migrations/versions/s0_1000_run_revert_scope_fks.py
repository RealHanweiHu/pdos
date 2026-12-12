"""W22 D943: give run_reverted_records the common scoped foreign keys its ORM model declares.

``s0_0989`` (P271) wrote this table's DDL by hand and left out the two keys every
category-scoped row carries (``core/models.py`` adds them to each mapped table), so a database
at head no longer matched the ORM (``tests/core/test_trusted_source_work.py``
``test_migration_matches_orm_and_test_guard``). Same repair as ``s0_0965``.

Numbered ``s0_1000``: ``s0_0991``–``s0_0993``, ``s0_0995``, ``s0_0998`` and ``s0_0999`` were
placeholder revisions on 11-24–11-26 branches and are not reused.
"""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1000"
down_revision = "s0_0990"
branch_labels = depends_on = None

TABLE = "run_reverted_records"
CATEGORY = f"fk_{TABLE}_category"
PRODUCT = f"fk_{TABLE}_category_product"


def upgrade():
    ordinary_owner()
    op.create_foreign_key(
        CATEGORY, TABLE, "categories", ["tenant_id", "category_id"], ["tenant_id", "id"]
    )
    op.create_foreign_key(
        PRODUCT,
        TABLE,
        "products",
        ["tenant_id", "category_id", "product_id"],
        ["tenant_id", "category_id", "id"],
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.drop_constraint(PRODUCT, TABLE, type_="foreignkey")
    op.drop_constraint(CATEGORY, TABLE, type_="foreignkey")
    op.execute("SET LOCAL ROLE NONE")
