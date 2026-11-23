"""A registered aggregate command's deterministic child receipt lineage."""

from uuid import UUID

from sqlalchemy import ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped

from pdos_next.core.models import Base, Row


class WorkDerivation(Row, Base):
    __tablename__ = "project_work_derivations"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    run_id: Mapped[UUID]
    call_id: Mapped[UUID]
    parent_receipt_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "receipt_id"),
        Index("ix_work_derivation_parent", "tenant_id", "parent_receipt_id"),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id"],
            ["projects.tenant_id", "projects.product_id", "projects.id"],
        ),
        ForeignKeyConstraint(["call_id"], ["agent_tool_calls.id"]),
        *(
            ForeignKeyConstraint(
                ["tenant_id", key], [f"{table}.tenant_id", f"{table}.id"],
                deferrable=True, initially="DEFERRED",
            )
            for key, table in (("run_id", "agent_runs"),
                               ("parent_receipt_id", "action_receipts"),
                               ("receipt_id", "action_receipts"))
        ),
    )
