"""D982: whole-run undo of supplier commitments created by one 小Pai run.

Follows the external-wait reverse (D935, D967). Deletes only the live
``supply_commitment_currents`` pointer; the immutable ``supply_commitment_versions``
and their action receipts remain history. Every active reader (the build's supply
commitments page, single commitment reads, recovery options, personal attention and
小Pai ``supply.commitment.read``) reads through the Current, so the undone commitment
disappears everywhere without tombstones or per-view filters.

Refused with ``UNDO_BLOCKED_BY_DEPENDENCY`` when:
- the run only revised, closed or reopened a commitment that existed before it,
- any later version of the commitment was written outside the run, or
- any other record references the commitment or one of its versions (checked
  atomically by ``revert_subjects_consumed`` in ``core/run_revert.py``).
"""

from dataclasses import dataclass

from sqlalchemy import select

from pdos_next.errors import DomainError

from .models import SupplyCommitmentCurrent, SupplyCommitmentVersion
from .schemas import OPERATION, SUBJECT

TARGET = SUBJECT


@dataclass(frozen=True)
class CommitmentUndo:
    current: SupplyCommitmentCurrent
    versions: tuple[SupplyCommitmentVersion, ...]


@dataclass(frozen=True)
class SupplyCommitmentPlan:
    commitments: tuple[CommitmentUndo, ...]


def _blocked(message: str):
    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", message)


def prepare(s, ctx, run, receipts) -> SupplyCommitmentPlan:
    ids = {r.id for r in receipts if r.operation == OPERATION}
    written = list(
        s.scalars(
            select(SupplyCommitmentVersion).where(
                SupplyCommitmentVersion.tenant_id == ctx.tenant_id,
                SupplyCommitmentVersion.receipt_id.in_(ids),
            )
        )
    )
    if len(written) != len(ids):
        _blocked("这次运行登记的供方承诺不可读或已不完整。")
    commitments: list[CommitmentUndo] = []
    # Lock every pointer in a stable order before checking any chain.
    for commitment_id in sorted({row.commitment_id for row in written}, key=str):
        product_id = next(r.product_id for r in written if r.commitment_id == commitment_id)
        current = s.scalar(
            select(SupplyCommitmentCurrent)
            .where(
                SupplyCommitmentCurrent.tenant_id == ctx.tenant_id,
                SupplyCommitmentCurrent.product_id == product_id,
                SupplyCommitmentCurrent.commitment_id == commitment_id,
            )
            .with_for_update()
        )
        if current is None:
            _blocked("供方承诺已撤回或不可读，不能重复撤回。")
        if current.category_id != ctx.category_id or current.product_id != run.product_id:
            raise DomainError("FORBIDDEN_SCOPE", "待撤回供方承诺与运行范围不一致。", 403)
        versions = tuple(
            s.scalars(
                select(SupplyCommitmentVersion)
                .where(
                    SupplyCommitmentVersion.tenant_id == ctx.tenant_id,
                    SupplyCommitmentVersion.product_id == current.product_id,
                    SupplyCommitmentVersion.commitment_id == commitment_id,
                )
                .order_by(SupplyCommitmentVersion.revision)
            )
        )
        if not versions or versions[0].revision != 1 or versions[0].action != "create":
            _blocked("供方承诺版本链不完整，不能整次撤回。")
        if versions[0].receipt_id not in ids:
            _blocked("供方承诺在本次运行前已存在，这次运行只改了它，不能整次撤回。")
        if any(
            v.receipt_id not in ids
            or v.actor_id != run.writer_id
            or v.requester_id != run.requester_id
            for v in versions
        ):
            _blocked("供方承诺在本次运行之后已有人续办，不能整次撤回。")
        if current.version_id != versions[-1].id or current.revision != versions[-1].revision:
            _blocked("供方承诺当前版本已变化，不能整次撤回。")
        commitments.append(CommitmentUndo(current=current, versions=versions))
    return SupplyCommitmentPlan(tuple(commitments))


def targets(plan: SupplyCommitmentPlan) -> list[dict]:
    return [{"type": TARGET, "id": str(undo.current.commitment_id)} for undo in plan.commitments]


def apply(s, ctx, plan: SupplyCommitmentPlan) -> list[dict]:
    del ctx
    changes: list[dict] = []
    for undo in plan.commitments:
        changes.append(
            {
                "commitment_id": str(undo.current.commitment_id),
                "removed_revision": undo.current.revision,
                "status": "withdrawn",
            }
        )
        s.delete(undo.current)
    s.flush()
    return changes
