"""Append-only work facts; Current rows project one exact accepted transition."""

# ruff: noqa: E501 -- PostgreSQL predicates remain readable as full expressions.

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.orm_base import Base, Row

TASK = "work_task_versions"
TASK_CURRENT = "work_task_currents"
STATUS = "project_status_updates"
SCOPE = ("tenant_id", "category_id", "product_id", "project_id")
BINDING = (*SCOPE, "owner_id", "visibility")


def _fk(local, table, remote, **options):
    return ForeignKeyConstraint(list(local), [f"{table}.{name}" for name in remote], **options)


def _scope():
    return (
        _fk(
            ("tenant_id", "category_id", "product_id"),
            "products",
            ("tenant_id", "category_id", "id"),
        ),
        _fk(
            ("tenant_id", "product_id", "project_id"), "projects", ("tenant_id", "product_id", "id")
        ),
        _fk(("tenant_id", "owner_id"), "principals", ("tenant_id", "id")),
        CheckConstraint("visibility IN ('private','category','audience')"),
    )


def source_constraint(*, g0_task=False, npi=False, optional_sources=False):
    if optional_sources:
        return (
            "jsonb_typeof(command)='object' AND jsonb_typeof(body)='object' "
            "AND jsonb_typeof(source_basis)='object' AND jsonb_typeof(sources)='array' "
            "AND jsonb_typeof(reads)='array'"
        )
    source_requirement = "jsonb_array_length(sources)>0 AND jsonb_array_length(reads)>0"
    if g0_task:
        source_requirement = (
            f"(({source_requirement}) OR (sources='[]'::jsonb AND reads='[]'::jsonb "
            "AND g0_open_item_id IS NOT NULL AND g0_decision_id IS NOT NULL "
            "AND COALESCE(jsonb_typeof(source_basis->'g0_open_item')='object' "
            "AND source_basis->'g0_open_item'->>'id'=g0_open_item_id::text "
            "AND source_basis->'g0_open_item'->>'decision_id'=g0_decision_id::text "
            "AND source_basis->'g0_open_item'->>'digest' ~ '^[a-f0-9]{64}$',false)))"
        )
    if npi:
        source_requirement = (
            f"(({source_requirement}) OR (sources='[]'::jsonb "
            "AND COALESCE(jsonb_typeof(source_basis->'npi_plan_task')='object',false)))"
        )
    return (
        "jsonb_typeof(command)='object' AND jsonb_typeof(body)='object' "
        "AND jsonb_typeof(source_basis)='object' AND jsonb_typeof(sources)='array' "
        "AND jsonb_typeof(reads)='array' AND " + source_requirement
    )


def _fact(*, g0_task=False, npi=False, status=False):
    # P245 (s0_0967) relaxed the source requirement only for tasks, commitments and status
    # updates. Other tables built on this helper (external waits, risk follow-ups, commitment
    # reviews) keep the strict, unnamed check their migrations created.
    optional = g0_task or npi or status
    return (
        *_scope(),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "receipt_id"),
        UniqueConstraint("tenant_id", "command_id"),
        UniqueConstraint("tenant_id", "product_id", "actor_id", "operation", "intent_digest"),
        *(
            _fk(("tenant_id", name), "principals", ("tenant_id", "id"))
            for name in ("writer_id", "actor_id", "requester_id")
        ),
        *(
            _fk(
                ("tenant_id", name),
                table,
                ("tenant_id", "id"),
                deferrable=True,
                initially="DEFERRED",
            )
            for name, table in (
                ("receipt_id", "action_receipts"),
                ("confirmation_id", "confirmations"),
            )
        ),
        CheckConstraint("writer_id=actor_id AND revision>0"),
        CheckConstraint(
            source_constraint(g0_task=g0_task, npi=npi, optional_sources=optional),
            name="work_task_g0_sources"
            if g0_task
            else "project_status_updates_sources"
            if status
            else None,
        ),
        CheckConstraint(
            "body_sha256 ~ '^[a-f0-9]{64}$' AND request_digest ~ '^[a-f0-9]{64}$' AND intent_digest ~ '^[a-f0-9]{64}$'"
        ),
    )


class _Scope(Row):
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    owner_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16))


class _Fact(_Scope):
    revision: Mapped[int] = mapped_column(Integer)
    writer_id: Mapped[UUID]
    actor_id: Mapped[UUID]
    requester_id: Mapped[UUID]
    operation: Mapped[str] = mapped_column(String(80))
    command_id: Mapped[UUID]
    command: Mapped[dict] = mapped_column(JSONB)
    sources: Mapped[list] = mapped_column(JSONB)
    reads: Mapped[list] = mapped_column(JSONB)
    source_basis: Mapped[dict] = mapped_column(JSONB)
    body: Mapped[dict] = mapped_column(JSONB)
    body_sha256: Mapped[str] = mapped_column(String(64))
    intent_digest: Mapped[str] = mapped_column(String(64))
    request_digest: Mapped[str] = mapped_column(String(64))
    receipt_id: Mapped[UUID]
    confirmation_id: Mapped[UUID | None]


class WorkTaskVersion(_Fact, Base):
    __tablename__ = TASK
    task_id: Mapped[UUID]
    previous_id: Mapped[UUID | None]
    previous_revision: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    g0_open_item_id: Mapped[UUID | None]
    g0_decision_id: Mapped[UUID | None]

    @property
    def status(self):
        return self.state

    __table_args__ = (
        *_fact(g0_task=True, npi=True),
        Index(
            "npi_work_task_key_once",
            "tenant_id",
            "project_id",
            text("(source_basis #>> '{npi_plan_task,plan_id}'::text[])"),
            text("(source_basis #>> '{npi_plan_task,key}'::text[])"),
            unique=True,
            postgresql_where=text("revision=1 AND source_basis ? 'npi_plan_task'"),
        ),
        UniqueConstraint("tenant_id", "product_id", "task_id", "revision"),
        UniqueConstraint(*BINDING, "task_id", "id", "revision"),
        _fk(
            (*BINDING, "task_id", "previous_id", "previous_revision"),
            TASK,
            (*BINDING, "task_id", "id", "revision"),
        ),
        _fk(("g0_open_item_id",), "project_open_items", ("id",), name="work_task_g0_item_fk"),
        _fk(
            ("tenant_id", "category_id", "g0_decision_id"),
            "proposal_decisions",
            ("tenant_id", "category_id", "id"),
            name="work_task_g0_decision_fk",
        ),
        CheckConstraint(
            "(g0_open_item_id IS NULL)=(g0_decision_id IS NULL)", name="work_task_g0_identity"
        ),
        Index(
            "uq_work_task_g0_open_item_first",
            "tenant_id",
            "g0_open_item_id",
            unique=True,
            postgresql_where=text("revision=1 AND g0_open_item_id IS NOT NULL"),
        ),
        Index(
            "ix_work_task_versions_open_assignee",
            "tenant_id",
            text("(body->>'assignee_id')"),
            "state",
            text("created_at DESC"),
            text("task_id DESC"),
            postgresql_where=text("state IN ('assigned', 'accepted', 'in_progress', 'submitted')"),
        ),
        Index(
            "ix_work_task_versions_verify_recipient",
            "tenant_id",
            text("(body->>'recipient_id')"),
            text("created_at DESC"),
            text("task_id DESC"),
            postgresql_where=text("state = 'submitted'"),
        ),
        CheckConstraint(
            "(revision=1 AND action='create' AND state='proposed' AND previous_id IS NULL AND previous_revision IS NULL) OR (revision>1 AND previous_id IS NOT NULL AND previous_id<>id AND previous_revision=revision-1)"
        ),
        CheckConstraint(
            "(action='create' AND operation='work.task.create' AND confirmation_id IS NULL) OR (action IN ('assign','accept','start','submit','review','revise') AND operation='work.task.'||action AND confirmation_id IS NOT NULL AND actor_id=requester_id) OR (action IN ('assign','revise') AND operation='work.task.'||action AND confirmation_id IS NULL AND actor_id<>requester_id)"
        ),
        CheckConstraint(
            "state IN ('proposed','assigned','accepted','in_progress','submitted','completed','cancelled')"
        ),
    )


class WorkTaskCurrent(_Scope, Base):
    __tablename__ = TASK_CURRENT
    task_id: Mapped[UUID]
    version_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16))
    __table_args__ = (
        *_scope(),
        UniqueConstraint("tenant_id", "product_id", "task_id"),
        Index("ix_work_task_currents_tenant_state", "tenant_id", "state"),
        Index("ix_work_task_currents_tenant_project", "tenant_id", "project_id"),
        Index("ix_work_task_currents_tenant_version", "tenant_id", "version_id"),
        _fk(
            (*BINDING, "task_id", "version_id", "revision"),
            TASK,
            (*BINDING, "task_id", "id", "revision"),
        ),
        CheckConstraint(
            "revision>0 AND state IN ('proposed','assigned','accepted','in_progress','submitted','completed','cancelled')"
        ),
    )


class ProjectStatusUpdate(_Fact, Base):
    __tablename__ = STATUS
    fact_summary: Mapped[str] = mapped_column(Text)
    next_steps: Mapped[str] = mapped_column(Text)
    task_refs: Mapped[list] = mapped_column(JSONB)
    # P290: set once, by the database, when a named withdrawal is recorded. Every reader that
    # wants "the latest report" filters ``withdrawn_at IS NULL``
    # (tests/projects/work/test_status_withdrawn_readers.py keeps that true).
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def status(self):
        return "recorded"

    __table_args__ = (
        *_fact(status=True),
        CheckConstraint(
            "revision=1 AND operation='work.status_update.create' AND confirmation_id IS NOT NULL AND actor_id=requester_id"
        ),
        CheckConstraint(
            "length(fact_summary)>0 AND length(next_steps)>0 AND jsonb_typeof(task_refs)='array'"
        ),
        Index(
            "ix_project_status_updates_project_created",
            "tenant_id",
            "project_id",
            "created_at",
            "id",
        ),
    )


class ProjectStatusWithdrawal(Row, Base):
    """P290: the named withdrawal of one published weekly report (who, when, why)."""

    __tablename__ = "project_status_withdrawals"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    status_update_id: Mapped[UUID]
    actor_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        _fk(
            ("tenant_id", "product_id", "project_id"), "projects", ("tenant_id", "product_id", "id")
        ),
        _fk(("tenant_id", "status_update_id"), STATUS, ("tenant_id", "id")),
        _fk(("tenant_id", "actor_id"), "principals", ("tenant_id", "id")),
        UniqueConstraint("tenant_id", "status_update_id"),
        CheckConstraint("length(reason)>0 AND length(reason)<=1000"),
    )
    revision = 1

    @property
    def status(self):
        return "withdrawn"


class ProjectStatusPublication(Row, Base):
    """P290: what one slot of a scheduled weekly report came to, once per rule and slot."""

    __tablename__ = "project_status_publications"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    owner_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16))
    rule_id: Mapped[UUID]
    published_version_id: Mapped[UUID]
    service_grant_id: Mapped[UUID]
    slot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(40))
    status_update_id: Mapped[UUID | None]
    __table_args__ = (
        _fk(
            ("tenant_id", "product_id", "project_id"), "projects", ("tenant_id", "product_id", "id")
        ),
        _fk(
            ("tenant_id", "category_id", "owner_id", "service_grant_id"),
            "automation_service_grants",
            ("tenant_id", "category_id", "owner_id", "id"),
        ),
        _fk(("tenant_id", "status_update_id"), STATUS, ("tenant_id", "id")),
        UniqueConstraint("tenant_id", "rule_id", "slot_at"),
        UniqueConstraint("tenant_id", "status_update_id"),
        CheckConstraint(
            "(state='published' AND status_update_id IS NOT NULL "
            "AND (reason IS NULL OR reason='RESPONSE_MISSING')) OR "
            "(state IN ('skipped','blocked') AND status_update_id IS NULL "
            "AND reason ~ '^[A-Z][A-Z_]+$')"
        ),
        Index("ix_project_status_publications_project", "tenant_id", "project_id", "slot_at"),
    )
