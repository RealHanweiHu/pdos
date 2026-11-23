"""Immutable professional review and named publication facts for a fixed definition."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row


class DefinitionSignoff(Row, Base):
    __tablename__ = "definition_signoffs"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    definition_id: Mapped[UUID]
    revision: Mapped[int]
    operation: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[UUID]
    framework_id: Mapped[UUID]
    body: Mapped[dict] = mapped_column(JSONB)
    command: Mapped[dict] = mapped_column(JSONB)
    confirmation_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    __table_args__ = (
        Index(
            "definition_review_sequence",
            "tenant_id",
            "project_id",
            "definition_id",
            "revision",
            unique=True,
            postgresql_where=operation == "product.definition.review",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id"],
            ["projects.tenant_id", "projects.product_id", "projects.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "definition_id"],
            [
                "definition_revisions.tenant_id",
                "definition_revisions.product_id",
                "definition_revisions.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id", "framework_id"],
            [
                "npi_framework_revisions.tenant_id",
                "npi_framework_revisions.category_id",
                "npi_framework_revisions.id",
            ],
        ),
        ForeignKeyConstraint(["tenant_id", "actor_id"], ["principals.tenant_id", "principals.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "confirmation_id"], ["confirmations.tenant_id", "confirmations.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "revision>0 AND operation IN ('product.definition.review','product.definition.publish')"
        ),
        CheckConstraint("operation<>'product.definition.publish' OR id=definition_id"),
    )

    @property
    def status(self):
        return (
            "published"
            if self.operation == "product.definition.publish"
            else self.body["declaration"]["decision"]
        )
