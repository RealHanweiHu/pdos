"""Self-owned onboarding UI state (D90, P230). Never a business fact or authority."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row


class PersonalOnboarding(Row, Base):
    __tablename__ = "personal_onboarding"
    owner_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer)
    welcomed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_tracks: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    seen_hints: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("tenant_id", "owner_id"),
        ForeignKeyConstraint(["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]),
        CheckConstraint("revision > 0", name="personal_onboarding_revision"),
        CheckConstraint(
            "cardinality(dismissed_tracks) <= 10 AND cardinality(seen_hints) <= 50",
            name="personal_onboarding_sizes",
        ),
    )
