"""Declarative base and shared row columns, kept apart from ``core.models``.

``core.models`` re-exports both and registers every domain table at its end. A
domain models module that only needs the base imports it from here, so importing
that module first does not run the registration tail half-way through (D461).
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, FetchedValue, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from pdos_next.core.clock import now


class Base(DeclarativeBase):
    pass


class Row:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    @declared_attr
    def category_id(cls):
        if any("product_id" in base.__dict__.get("__annotations__", {}) for base in cls.__mro__):
            return mapped_column(Uuid, nullable=False, index=True, server_default=FetchedValue())
        return None
