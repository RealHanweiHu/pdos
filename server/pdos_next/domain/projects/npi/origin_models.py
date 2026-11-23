"""Immutable proof that one human adopted one fixed registered planning candidate."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row


class PlanAdoption(Row, Base):
    __tablename__ = "project_plan_adoptions"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    plan_id: Mapped[UUID]
    run_id: Mapped[UUID]
    event_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    command: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "plan_id"),
        UniqueConstraint("tenant_id", "event_id"),
        UniqueConstraint("tenant_id", "receipt_id"),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id", "plan_id"],
            ["plan_revisions.tenant_id", "plan_revisions.product_id",
             "plan_revisions.project_id", "plan_revisions.id"],
        ),
        *(
            ForeignKeyConstraint(
                ["tenant_id", field], [f"{table}.tenant_id", f"{table}.id"],
                deferrable=True, initially="DEFERRED",
            )
            for field, table in (
                ("run_id", "agent_runs"),
                ("receipt_id", "action_receipts"),
            )
        ),
        ForeignKeyConstraint(
            ["event_id"], ["agent_run_events.id"], deferrable=True, initially="DEFERRED",
        ),
        CheckConstraint("jsonb_typeof(command)='object'"),
    )
