"""D982: whole-run undo of release packages a 小Pai run assembled.

Same shape as supplier commitments and field feedback. A package series is an append-only
chain (``release_packages``) with one live ``release_package_currents`` pointer. The undo
deletes the pointer of a series the run started (revision 1) and alone continued; versions
and receipts stay as history. A series without a pointer exists only after such an undo,
so the package list skips it and a direct read refuses it (``service``).

Refused with ``UNDO_BLOCKED_BY_DEPENDENCY`` when the run only re-assembled a series someone
else started, anyone continued the series after the run, an engineering or manufacturing
decision or a disposition names any of its versions, or any other record references the
series or a version (checked atomically by ``revert_subjects_consumed``).
"""

from dataclasses import dataclass

from sqlalchemy import select

from pdos_next.errors import DomainError

from .constants import ASSEMBLE
from .models import ReleaseDecision, ReleaseDisposition, ReleasePackage, ReleasePackageCurrent

OPERATION = ASSEMBLE
TARGET = "release_package"


@dataclass(frozen=True)
class SeriesUndo:
    current: ReleasePackageCurrent
    versions: tuple[ReleasePackage, ...]


@dataclass(frozen=True)
class ReleasePackagePlan:
    series: tuple[SeriesUndo, ...]


def _blocked(message: str):
    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", message)


def prepare(s, ctx, run, receipts) -> ReleasePackagePlan:
    ids = {r.id for r in receipts if r.operation == OPERATION}
    written = list(
        s.scalars(
            select(ReleasePackage).where(
                ReleasePackage.tenant_id == ctx.tenant_id,
                ReleasePackage.category_id == ctx.category_id,
                ReleasePackage.receipt_id.in_(ids),
            )
        )
    )
    if len(written) != len(ids):
        _blocked("这次运行组的发布包不可读或已不完整。")
    plans: list[SeriesUndo] = []
    # Lock every pointer in a stable order before checking any chain.
    for series_id in sorted({row.series_id for row in written}, key=str):
        product_id = next(row.product_id for row in written if row.series_id == series_id)
        current = s.scalar(
            select(ReleasePackageCurrent)
            .where(
                ReleasePackageCurrent.tenant_id == ctx.tenant_id,
                ReleasePackageCurrent.category_id == ctx.category_id,
                ReleasePackageCurrent.product_id == product_id,
                ReleasePackageCurrent.series_id == series_id,
            )
            .with_for_update()
        )
        if current is None:
            _blocked("发布包已撤回或不可读，不能重复撤回。")
        if current.product_id != run.product_id:
            raise DomainError("FORBIDDEN_SCOPE", "待撤回发布包与运行范围不一致。", 403)
        versions = tuple(
            s.scalars(
                select(ReleasePackage)
                .where(
                    ReleasePackage.tenant_id == ctx.tenant_id,
                    ReleasePackage.product_id == current.product_id,
                    ReleasePackage.series_id == series_id,
                )
                .order_by(ReleasePackage.revision)
            )
        )
        if not versions or versions[0].revision != 1:
            _blocked("发布包版本链不完整，不能整次撤回。")
        if versions[0].receipt_id not in ids:
            _blocked("发布包在本次运行前已存在，这次运行只续了版，不能整次撤回。")
        if any(
            v.receipt_id not in ids
            or v.actor_id != run.writer_id
            or v.requester_id != run.requester_id
            for v in versions
        ):
            _blocked("发布包在本次运行之后已有人续版，不能整次撤回。")
        if current.version_id != versions[-1].id or current.revision != versions[-1].revision:
            _blocked("发布包当前版本已变化，不能整次撤回。")
        version_ids = [v.id for v in versions]
        if s.scalar(
            select(ReleaseDecision.id)
            .where(
                ReleaseDecision.tenant_id == ctx.tenant_id,
                ReleaseDecision.package_id.in_(version_ids),
            )
            .limit(1)
        ):
            _blocked("发布包已有工程或制造决定，不能整次撤回。")
        if s.scalar(
            select(ReleaseDisposition.id)
            .where(
                ReleaseDisposition.tenant_id == ctx.tenant_id,
                ReleaseDisposition.target_kind == TARGET,
                ReleaseDisposition.target_id.in_(version_ids),
            )
            .limit(1)
        ):
            _blocked("发布包已有具名撤回或退役处置，不能整次撤回。")
        plans.append(SeriesUndo(current=current, versions=versions))
    return ReleasePackagePlan(tuple(plans))


def targets(plan: ReleasePackagePlan) -> list[dict]:
    return [{"type": TARGET, "id": str(undo.current.series_id)} for undo in plan.series]


def apply(s, ctx, plan: ReleasePackagePlan) -> list[dict]:
    del ctx
    changes: list[dict] = []
    for undo in plan.series:
        changes.append(
            {
                "series_id": str(undo.current.series_id),
                "removed_revision": undo.current.revision,
                "status": "withdrawn",
            }
        )
        s.delete(undo.current)
    s.flush()
    return changes
