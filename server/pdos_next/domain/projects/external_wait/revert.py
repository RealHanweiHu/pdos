"""P276 / D935: whole-run undo of external waits created by one 小Pai run.

Deletes only the live ``external_wait_currents`` pointer; immutable ``external_wait_versions``
and action receipts remain history. Every active reader (boards, cockpit, attention prompts,
automations, blocked-task derivations, inbox reminders, handover, tooling progress, enterprise
search, and 小Pai ``work.external_wait.read``) joins ``external_wait_currents``, so the
undone wait disappears everywhere without tombstones or per-view filters.

Refused with ``UNDO_BLOCKED_BY_DEPENDENCY`` when:
- the run only modified a pre-existing wait (revision 1 was not created by this run),
- any later receipt touched the wait, or
- any other record references the wait id or version id (enforced atomically by
  ``revert_subjects_consumed`` in ``core/run_revert.py``).
"""

from dataclasses import dataclass

from sqlalchemy import select

from pdos_next.errors import DomainError

from .models import OPERATION, ExternalWaitCurrent, ExternalWaitVersion
from .owner import lock_identity


@dataclass(frozen=True)
class WaitUndo:
    current: ExternalWaitCurrent
    versions: tuple[ExternalWaitVersion, ...]


@dataclass(frozen=True)
class ExternalWaitPlan:
    waits: tuple[WaitUndo, ...]


def _blocked(message: str):
    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", message)


def prepare(s, ctx, run, receipts) -> ExternalWaitPlan:
    ids = {r.id for r in receipts if r.operation == OPERATION}
    written = list(
        s.scalars(
            select(ExternalWaitVersion).where(
                ExternalWaitVersion.tenant_id == ctx.tenant_id,
                ExternalWaitVersion.receipt_id.in_(ids),
            )
        )
    )
    if len(written) != len(ids):
        _blocked("这次运行登记的外部等待不可读或已不完整。")
    waits: list[WaitUndo] = []
    for wait_id in sorted({row.wait_id for row in written}):
        lock_identity(s, ctx.tenant_id, wait_id)
        current = s.scalar(
            select(ExternalWaitCurrent)
            .where(
                ExternalWaitCurrent.tenant_id == ctx.tenant_id,
                ExternalWaitCurrent.wait_id == wait_id,
            )
            .with_for_update()
        )
        if current is None:
            _blocked("外部等待已撤回或不存在，不能重复撤回。")
        if current.category_id != ctx.category_id or (
            run.product_id is not None and current.product_id != run.product_id
        ):
            raise DomainError("FORBIDDEN_SCOPE", "待撤回外部等待与运行范围不一致。", 403)
        versions = tuple(
            s.scalars(
                select(ExternalWaitVersion)
                .where(
                    ExternalWaitVersion.tenant_id == ctx.tenant_id,
                    ExternalWaitVersion.product_id == current.product_id,
                    ExternalWaitVersion.wait_id == wait_id,
                )
                .order_by(ExternalWaitVersion.revision)
            )
        )
        if not versions or versions[0].revision != 1 or versions[0].action != "create":
            _blocked("外部等待版本链不完整，不能整次撤回。")
        if versions[0].receipt_id not in ids:
            _blocked("外部等待在本次运行前已存在，不能整次撤回。")
        if any(
            v.receipt_id not in ids
            or v.actor_id != run.writer_id
            or v.requester_id != run.requester_id
            for v in versions
        ):
            _blocked("外部等待在本次运行之后已有后续办理，不能整次撤回。")
        if current.version_id != versions[-1].id or current.revision != versions[-1].revision:
            _blocked("外部等待当前指针已变化，不能整次撤回。")
        waits.append(WaitUndo(current=current, versions=versions))
    return ExternalWaitPlan(tuple(waits))


def apply(s, ctx, plan: ExternalWaitPlan) -> list[dict]:
    del ctx
    changes: list[dict] = []
    for undo in plan.waits:
        changes.append(
            {
                "wait_id": str(undo.current.wait_id),
                "removed_revision": undo.current.revision,
                "status": "withdrawn",
            }
        )
        s.delete(undo.current)
    s.flush()
    return changes
