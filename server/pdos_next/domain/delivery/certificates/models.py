from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.models import Base, Row
from pdos_next.domain.named_records.models import (
    CurrentColumns,
    VersionColumns,
    current_args,
    fk,
    product_fk,
    version_args,
)

from .schemas import OPERATION, STATES

VERSIONS = "product_certificate_versions"
BINDING = (
    "tenant_id",
    "category_id",
    "product_id",
    "project_id",
    "market",
    "scheme",
    "owner_id",
    "visibility",
)


class _Scope(Row):
    product_id: Mapped[UUID]
    project_id: Mapped[UUID]
    market: Mapped[str] = mapped_column(String(200))
    scheme: Mapped[str] = mapped_column(String(200))
    owner_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16))


def scope_keys():
    keys = ("tenant_id", "product_id")
    return (
        product_fk(),
        fk((*keys, "project_id"), "projects", (*keys, "id")),
        fk(("tenant_id", "owner_id"), "principals", ("tenant_id", "id")),
    )


class CertificateVersion(VersionColumns, _Scope, Base):
    __tablename__ = VERSIONS
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        *scope_keys(),
        # The current pointer fixes the active version's project. A predecessor can
        # belong to another project in the same product and certificate series.
        UniqueConstraint(*BINDING, "record_id", "id", "revision"),
        *version_args(
            VERSIONS,
            tuple(key for key in BINDING if key != "project_id"),
            operations=(OPERATION,),
            actions=("create", "revise"),
            states=STATES,
            prefix="product_certificate",
            body_check="jsonb_array_length(body->'configurations')>0 AND "
            "body->>'market'=market AND body->>'scheme'=scheme AND "
            "(body->>'valid_until')::timestamptz IS NOT DISTINCT FROM valid_until",
        ),
    )


class CertificateCurrent(CurrentColumns, _Scope, Base):
    __tablename__ = "product_certificate_currents"
    __table_args__ = (
        *scope_keys(),
        *current_args(VERSIONS, BINDING, states=STATES, prefix="product_certificate"),
    )
