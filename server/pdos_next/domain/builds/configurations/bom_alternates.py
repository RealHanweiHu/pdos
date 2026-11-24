"""Build-scoped T2 qualifications for the rule card of one fixed BOM version (P113)."""

from itertools import groupby

from sqlalchemy import select

from pdos_next.core.models import now
from pdos_next.domain.builds.models import Build
from pdos_next.domain.manufacturing.alternate_approvals import service as approvals
from pdos_next.domain.manufacturing.alternate_approvals.models import AlternateApprovalCurrent
from pdos_next.errors import DomainError

from .models import EngineeringConfiguration


def approved_alternates(s, ctx, product_id, bom_row):
    """Return (line key, alternate material ID) pairs under the reader's Build scope."""
    current = AlternateApprovalCurrent
    engineering = EngineeringConfiguration
    candidates = s.execute(
        select(Build, current.version_id, current.item_id)
        .join(current, current.build_id == Build.id)
        .join(engineering, engineering.id == Build.engineering_configuration_id)
        .where(
            Build.tenant_id == ctx.tenant_id,
            Build.product_id == product_id,
            current.tenant_id == ctx.tenant_id,
            current.product_id == product_id,
            current.state == "approved",
            engineering.bom_id == bom_row.id,
            engineering.bom_revision == bom_row.revision,
        )
        .order_by(Build.id)
    )
    as_of = now()
    pairs = set()
    for build, rows in groupby(candidates, key=lambda row: row.Build):
        # The D47 reader checks expiration and both live digests. Its kit DTO omits
        # the BOM line key, so recover it by exact approval version, never by material.
        lines = {str(row.version_id): row.item_id for row in rows}
        try:
            bound = approvals._bound(s, ctx, product_id, build, as_of)
        except DomainError as error:
            if error.reason in {
                "FORBIDDEN_SCOPE",
                "SOURCE_STALE",
                "SOURCE_UNAVAILABLE",
                "DEMAND_SNAPSHOT_INCOMPLETE",
            }:
                continue
            raise
        for approved in approvals.approved_alternates(s, ctx, product_id, bound, as_of):
            if approved.qualification_id in lines:
                pairs.add((lines[approved.qualification_id], approved.alternate_material_id))
    return pairs
