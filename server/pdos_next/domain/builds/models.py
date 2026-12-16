from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column

from pdos_next.core.models import Base, Row


def scoped_fk(column, table):
    return ForeignKeyConstraint(
        ["tenant_id", "product_id", column],
        [f"{table}.tenant_id", f"{table}.product_id", f"{table}.id"],
    )


class BuildLifecycleDecision(Row, Base):
    __tablename__ = "build_lifecycle_decisions"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    build_id: Mapped[UUID]
    actual_configuration_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[UUID]
    reason: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id", "build_id"],
            [f"builds.{key}" for key in ("tenant_id", "product_id", "project_id", "id")],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id", "build_id", "actual_configuration_id"],
            [
                f"actual_configurations.{key}"
                for key in ("tenant_id", "product_id", "project_id", "build_id", "id")
            ],
        ),
        ForeignKeyConstraint(["tenant_id", "actor_id"], ["principals.tenant_id", "principals.id"]),
        CheckConstraint(
            "(actual_configuration_id IS NULL AND status IN ('completed','cancelled')) OR "
            "(actual_configuration_id IS NOT NULL AND status='accepted')"
        ),
        CheckConstraint("revision=1 AND length(btrim(reason))>0"),
        Index(
            "uq_build_lifecycle_end",
            "build_id",
            unique=True,
            postgresql_where=text("actual_configuration_id IS NULL"),
        ),
        UniqueConstraint("actual_configuration_id"),
    )


class BuildKitConfirmation(Row, Base):
    """P279 / D974: the owner's named "kit is complete enough" confirmation, versioned per trial.

    The current one is the highest revision; it carries the shortage list and the supplier
    commitments it relies on. ``build.start`` binds it and reserves no inventory.
    """

    __tablename__ = "build_kit_confirmations"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    build_id: Mapped[UUID]
    build_revision: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    previous_confirmation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("build_kit_confirmations.id")
    )
    actor_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16))
    shortages: Mapped[list] = mapped_column(JSONB)
    commitments: Mapped[list] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id", "build_id"],
            [f"builds.{key}" for key in ("tenant_id", "product_id", "project_id", "id")],
        ),
        ForeignKeyConstraint(["tenant_id", "actor_id"], ["principals.tenant_id", "principals.id"]),
        UniqueConstraint("build_id", "revision"),
        CheckConstraint(
            "(revision=1 AND previous_confirmation_id IS NULL) OR "
            "(revision>1 AND previous_confirmation_id IS NOT NULL)"
        ),
        CheckConstraint("jsonb_typeof(shortages)='array' AND jsonb_array_length(shortages)<=200"),
        CheckConstraint(
            "jsonb_typeof(commitments)='array' AND jsonb_array_length(commitments)<=100"
        ),
        CheckConstraint("note IS NULL OR length(note)<=2000"),
    )

    @property
    def status(self):
        # A confirmation is a named statement, never pending; the receipt states it.
        return "confirmed"


class Build(Row, Base):
    __tablename__ = "builds"
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    project_revision: Mapped[int] = mapped_column(Integer)
    engineering_configuration_id: Mapped[UUID]
    manufacturing_configuration_id: Mapped[UUID]
    previous_build_id: Mapped[UUID | None]
    owner_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(160))
    type: Mapped[str] = mapped_column(String(24))
    purpose: Mapped[str] = mapped_column(Text)
    planned_quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    unit: Mapped[str] = mapped_column(String(80))
    planned_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verification_objectives: Mapped[str] = mapped_column(Text)
    disposition_plan: Mapped[str] = mapped_column(Text)
    visibility: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    plan_status: Mapped[str] = mapped_column("status", String(16), default="planned")
    __table_args__ = (
        UniqueConstraint("tenant_id", "product_id", "id"),
        UniqueConstraint("tenant_id", "product_id", "project_id", "id"),
        UniqueConstraint(
            "tenant_id",
            "product_id",
            "project_id",
            "id",
            "engineering_configuration_id",
            "manufacturing_configuration_id",
            name="uq_build_fixed_plan_scope",
        ),
        scoped_fk("project_id", "projects"),
        scoped_fk("engineering_configuration_id", "engineering_configurations"),
        ForeignKeyConstraint(
            [
                "tenant_id",
                "product_id",
                "engineering_configuration_id",
                "manufacturing_configuration_id",
            ],
            [
                "process_revisions.tenant_id",
                "process_revisions.product_id",
                "process_revisions.engineering_configuration_id",
                "process_revisions.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id", "previous_build_id"],
            ["builds.tenant_id", "builds.product_id", "builds.project_id", "builds.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]),
        CheckConstraint("revision > 0 AND project_revision > 0 AND planned_quantity > 0"),
        CheckConstraint(
            "visibility IN ('private','category','audience') AND "
            "status IN ('planned','started','completed','cancelled')"
        ),
        CheckConstraint("type IN ('prototype','tool_trial','pilot')"),
        CheckConstraint(
            "planned_end IS NULL OR planned_start IS NULL OR planned_end >= planned_start"
        ),
        CheckConstraint("previous_build_id IS DISTINCT FROM id"),
    )


# Keep the approved plan immutable while exposing the decided lifecycle to every reader.
Build.status = column_property(
    func.coalesce(
        select(BuildLifecycleDecision.status)
        .where(
            BuildLifecycleDecision.build_id == Build.id,
            BuildLifecycleDecision.actual_configuration_id.is_(None),
        )
        .correlate_except(BuildLifecycleDecision)
        .scalar_subquery(),
        Build.plan_status,
    )
)


class BuildReadiness(Row, Base):
    __tablename__ = "build_readiness"
    product_id: Mapped[UUID]
    build_id: Mapped[UUID]
    build_revision: Mapped[int] = mapped_column(Integer)
    owner_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="blocked")
    result: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("tenant_id", "product_id", "id"),
        UniqueConstraint("tenant_id", "build_id", "build_revision"),
        scoped_fk("build_id", "builds"),
        ForeignKeyConstraint(["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]),
        CheckConstraint("revision > 0 AND build_revision > 0 AND status = 'blocked'"),
        CheckConstraint("visibility IN ('private','category','audience')"),
        CheckConstraint("jsonb_typeof(result) = 'object'"),
    )
