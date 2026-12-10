"""P251 items 7 and 9 (D821): objections to an owner's direct task change, and the
weekly-report delegate.

Both tables are append-only and written by a named person acting for themself; what a
row may say is checked in SQL after insert (``assert_work_task_objection``,
``assert_project_status_delegation``, migration s0_0987), not by the caller.

- ``work_task_objections``: the executor of a started task objects to the project owner's
  direct change of it (one objection per changed revision, ``kind='objection'``); the owner
  may answer by keeping the change (``kind='kept'``, pointing at the objection). Changing
  the task again answers it too, without a row. Readable by the owner and the executor.
- ``project_status_delegations``: the project owner names one active team member who may
  publish the project's weekly report in their own name (``delegate_id``), or clears it
  (``delegate_id`` null). Each change is a new revision.
"""

from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.orm_base import Base, Row


def _principal(column):
    return ForeignKeyConstraint(["tenant_id", column], ["principals.tenant_id", "principals.id"])


def _project():
    return ForeignKeyConstraint(
        ["tenant_id", "product_id", "project_id"],
        ["projects.tenant_id", "projects.product_id", "projects.id"],
    )


class TaskObjection(Row, Base):
    __tablename__ = "work_task_objections"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    task_id: Mapped[UUID]
    task_revision: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    objection_id: Mapped[UUID | None]
    owner_id: Mapped[UUID]
    objector_id: Mapped[UUID]
    author_id: Mapped[UUID]
    reason: Mapped[str] = mapped_column(Text)
    request_key: Mapped[UUID]
    request_sha256: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "author_id", "request_key"),
        _project(),
        _principal("owner_id"),
        _principal("objector_id"),
        _principal("author_id"),
        ForeignKeyConstraint(
            ["tenant_id", "objection_id"],
            ["work_task_objections.tenant_id", "work_task_objections.id"],
            name="work_task_objection_answer_fk",
        ),
        Index(
            "work_task_objection_once",
            "tenant_id",
            "task_id",
            "task_revision",
            unique=True,
            postgresql_where=text("kind='objection'"),
        ),
        Index(
            "work_task_objection_answer_once",
            "tenant_id",
            "objection_id",
            unique=True,
            postgresql_where=text("kind='kept'"),
        ),
        CheckConstraint(
            "task_revision>1 AND char_length(reason) BETWEEN 1 AND 500 "
            "AND request_sha256 ~ '^[0-9a-f]{64}$' "
            "AND ((kind='objection' AND objection_id IS NULL AND author_id=objector_id) "
            "OR (kind='kept' AND objection_id IS NOT NULL AND author_id=owner_id))",
            name="work_task_objection_shape",
        ),
    )


class StatusDelegation(Row, Base):
    __tablename__ = "project_status_delegations"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer)
    delegate_id: Mapped[UUID | None]
    author_id: Mapped[UUID]
    request_key: Mapped[UUID]
    request_sha256: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "revision"),
        UniqueConstraint("tenant_id", "author_id", "request_key"),
        _project(),
        _principal("delegate_id"),
        _principal("author_id"),
        CheckConstraint(
            "revision>0 AND request_sha256 ~ '^[0-9a-f]{64}$' "
            "AND (delegate_id IS NULL OR delegate_id<>author_id)",
            name="project_status_delegation_shape",
        ),
    )
