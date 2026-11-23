"""Immutable named withdrawal facts preserve the original generated records."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row


class PlanningWithdrawal(Row, Base):
    __tablename__ = "project_planning_withdrawals"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    run_id: Mapped[UUID]
    actor_id: Mapped[UUID]
    command_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    confirmation_id: Mapped[UUID]
    body: Mapped[dict] = mapped_column(JSONB)
    changes: Mapped[list] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "run_id"),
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
            for field, table in (
                ("run_id", "agent_runs"),
                ("actor_id", "principals"),
                ("receipt_id", "action_receipts"),
                ("confirmation_id", "confirmations"),
            )
        ),
        CheckConstraint("jsonb_typeof(body)='object' AND jsonb_typeof(changes)='array'"),
    )
