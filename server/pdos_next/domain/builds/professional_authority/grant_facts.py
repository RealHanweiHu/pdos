"""Exact project projections of durable category grants, under the caller's RLS."""

from types import SimpleNamespace

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.core.request_proof import request_proof
from pdos_next.domain.projects.models import Project
from pdos_next.errors import DomainError

from .models import ProfessionalGrant, ProfessionalGrantCurrent


def is_grant(ref):
    return ref.get("source_kind") == "category_grant"


def purpose_matches(purpose, purposes, source_kind=None):
    if not isinstance(purpose, str) or not purpose.strip():
        return False
    if source_kind == "category_grant" and purposes == ["*"]:
        return True
    return purpose != "*" and purpose in purposes


def rows(s, ctx, pid, project_id, subject, *, identities=None, write=False):
    if not isinstance(s, Session):
        return []
    if not write and identities is None and s.info.get("read_snapshot"):
        # A GET sees one fixed snapshot, so a list page reads each person's grants once.
        cache = request_proof(s).scalar_rows
        key = ("professional-grants", ctx, pid, project_id, subject)
        if key not in cache:
            cache[key] = _read(s, ctx, pid, project_id, subject)
        return list(cache[key])
    return _read(s, ctx, pid, project_id, subject, identities=identities, write=write)


def _read(s, ctx, pid, project_id, subject, *, identities=None, write=False):
    g = ProfessionalGrant
    query = (
        select(
            g.id,
            g.tenant_id,
            g.category_id,
            g.subject_id,
            g.series_id,
            g.revision,
            g.kind,
            g.role,
            g.operations,
            g.purposes,
            g.state,
            g.valid_from,
            g.valid_until,
            g.fact_sha256,
        )
        .join(Project, (Project.tenant_id == g.tenant_id) & (Project.category_id == g.category_id))
        .where(g.tenant_id == ctx.tenant_id, Project.id == project_id, Project.product_id == pid)
    )
    if subject is not None:
        query = query.where(g.subject_id == subject)
    if identities is None:
        query = query.join(ProfessionalGrantCurrent, ProfessionalGrantCurrent.version_id == g.id)
    else:
        query = query.where(g.id.in_(identities))
    query = query.order_by(g.series_id)
    records = s.execute(query).mappings().all()
    if (
        records
        and subject is not None
        and identities is None
        and (write or not s.info.get("read_snapshot"))
    ):
        # The revoke/record command takes the exclusive counterpart. Read again
        # after the lock so a revoke that committed while waiting is visible.
        s.execute(
            text(
                "SELECT pg_advisory_xact_lock_shared(hashtextextended("
                "'professional-grant:' || CAST(:c AS text) || ':' || CAST(:p AS text),0))"
            ),
            {"c": records[0].category_id, "p": subject},
        )
        records = s.execute(query).mappings().all()
    return [
        SimpleNamespace(
            **row,
            product_id=pid,
            project_id=project_id,
            nature="real",
            source_kind="category_grant",
            issuer_key="category_grant",
            issuer_version="1",
        )
        for row in records
    ]


def reference(row):
    from .service import _fact_view

    return {**_fact_view(row, row.revision), "source_kind": row.source_kind, "issuer_epoch": 1}


def check_refs(s, ctx, pid, project, subject, refs, *, write=False):
    """Require exact current versions of every native reference in a stored decision."""
    native = [ref for ref in refs if is_grant(ref)]
    if native:
        if len({ref["series_id"] for ref in native}) != len(native):
            raise DomainError("PROFESSIONAL_AUTHORITY_CHANGED", "专业授权引用重复。")
        current = {
            str(row.id): reference(row) for row in rows(s, ctx, pid, project, subject, write=write)
        }
        if any(current.get(ref["id"]) != ref for ref in native):
            raise DomainError("PROFESSIONAL_AUTHORITY_CHANGED", "专业授权版本已变化。")


def snapshot_currents(s, ctx, pid, project, subject, refs, *, write=False):
    """Verify all category versions once, leaving imported facts to their own source reader."""
    check_refs(s, ctx, pid, project, subject, refs, write=write)
    return [ref for ref in refs if not is_grant(ref)]
