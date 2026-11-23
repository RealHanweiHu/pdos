"""Append-only task-change requests and named assignee decisions."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row


class WorkChange(Row, Base):
    __tablename__ = "work_task_changes"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    request_id: Mapped[UUID | None]
    revision: Mapped[int]
    operation: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[UUID]
    body: Mapped[dict] = mapped_column(JSONB)
    command: Mapped[dict] = mapped_column(JSONB)
    confirmation_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index(
            "work_change_sequence",
            "tenant_id",
            text("coalesce(request_id,id)"),
            "revision",
            unique=True,
        ),
        Index(
            "work_change_request_key",
            "tenant_id",
            "project_id",
            text("(body #>> '{declaration,request_key}'::text[])"),
            unique=True,
            postgresql_where=text("request_id IS NULL"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id"],
            ["projects.tenant_id", "projects.product_id", "projects.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"], ["work_task_changes.tenant_id", "work_task_changes.id"]
        ),
        *(
            ForeignKeyConstraint(
                ["tenant_id", field],
                [f"{table}.tenant_id", f"{table}.id"],
                deferrable=True,
                initially="DEFERRED",
            )
            for field, table in (
                ("actor_id", "principals"),
                ("confirmation_id", "confirmations"),
                ("receipt_id", "action_receipts"),
            )
        ),
        CheckConstraint(
            "revision>0 AND operation IN ('work.task.change.propose','work.task.change.decide')"
        ),
    )

    @property
    def status(self):
        return self.body.get("decision", "pending")
