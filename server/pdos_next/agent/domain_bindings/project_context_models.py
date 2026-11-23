"""Receipt-backed native context advances in the same controlled domain transaction."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row


class ProjectContextAdvance(Row, Base):
    __tablename__ = "project_context_advances"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    run_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    before: Mapped[dict] = mapped_column(JSONB)
    after: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "receipt_id"),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id"],
            ["projects.tenant_id", "projects.product_id", "projects.id"],
        ),
        *(
            ForeignKeyConstraint(
                ["tenant_id", field],
                [f"{table}.tenant_id", f"{table}.id"],
                deferrable=True,
                initially="DEFERRED",
            )
            for field, table in (("run_id", "agent_runs"), ("receipt_id", "action_receipts"))
        ),
        CheckConstraint(
            "jsonb_typeof(before)='object' AND jsonb_typeof(after)='object' AND before<>after"
        ),
    )
