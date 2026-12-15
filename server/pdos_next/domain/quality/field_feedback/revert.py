"""D982: whole-run undo of field feedback a 小Pai run created.

Same shape as supplier commitments (``supply_commitments/revert.py``) and external waits
(D935, D967). 小Pai writes only revision 1 (``field.feedback.create``); locating it,
recording an action and linking a follow-up are confirmed steps that only a named person
takes, and each one is a later continuation that blocks the undo. The undo deletes only
the live ``field_feedback_currents`` pointer. Versions and receipts stay as history.
Every reader (the field feedback page, single reads, enterprise search, project close,
change graphs) goes through the Current, so the undone feedback disappears everywhere.

Refused with ``UNDO_BLOCKED_BY_DEPENDENCY`` when the feedback was located, acted on or
linked after the run, or another record references it or its version (checked atomically
by ``revert_subjects_consumed`` in ``core/run_revert.py``).
"""

from dataclasses import dataclass

from sqlalchemy import select

from pdos_next.errors import DomainError

from .models import CREATE, FieldFeedbackCurrent, FieldFeedbackVersion, FieldResponseRecord

OPERATION = CREATE
TARGET = "field_feedback"


@dataclass(frozen=True)
class FeedbackUndo:
    current: FieldFeedbackCurrent
    version: FieldFeedbackVersion


@dataclass(frozen=True)
class FieldFeedbackPlan:
    feedbacks: tuple[FeedbackUndo, ...]


def _blocked(message: str):
    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", message)


def prepare(s, ctx, run, receipts) -> FieldFeedbackPlan:
    ids = {r.id for r in receipts if r.operation == OPERATION}
    written = list(
        s.scalars(
            select(FieldFeedbackVersion).where(
                FieldFeedbackVersion.tenant_id == ctx.tenant_id,
                FieldFeedbackVersion.category_id == ctx.category_id,
                FieldFeedbackVersion.receipt_id.in_(ids),
            )
        )
    )
    if len(written) != len(ids):
        _blocked("这次运行登记的现场反馈不可读或已不完整。")
    feedbacks: list[FeedbackUndo] = []
    # Lock every pointer in a stable order before checking any chain.
    for version in sorted(written, key=lambda row: str(row.feedback_id)):
        current = s.scalar(
            select(FieldFeedbackCurrent)
            .where(
                FieldFeedbackCurrent.tenant_id == ctx.tenant_id,
                FieldFeedbackCurrent.category_id == ctx.category_id,
                FieldFeedbackCurrent.feedback_id == version.feedback_id,
            )
            .with_for_update()
        )
        if current is None:
            _blocked("现场反馈已撤回或不可读，不能重复撤回。")
        if (
            current.category_id != run.category_id
            or version.product_id != run.product_id
            or version.revision != 1
            or version.actor_id != run.writer_id
            or version.requester_id != run.requester_id
        ):
            raise DomainError("FORBIDDEN_SCOPE", "待撤回现场反馈与运行范围不一致。", 403)
        if current.version_id != version.id or current.revision != 1:
            _blocked("现场反馈在本次运行之后已被定位，不能整次撤回。")
        later = s.scalar(
            select(FieldResponseRecord.id)
            .where(
                FieldResponseRecord.tenant_id == ctx.tenant_id,
                FieldResponseRecord.category_id == ctx.category_id,
                FieldResponseRecord.feedback_id == version.feedback_id,
            )
            .limit(1)
        )
        if later is not None:
            _blocked("现场反馈在本次运行之后已有处置或跟进，不能整次撤回。")
        feedbacks.append(FeedbackUndo(current=current, version=version))
    return FieldFeedbackPlan(tuple(feedbacks))


def targets(plan: FieldFeedbackPlan) -> list[dict]:
    return [{"type": TARGET, "id": str(undo.current.feedback_id)} for undo in plan.feedbacks]


def apply(s, ctx, plan: FieldFeedbackPlan) -> list[dict]:
    del ctx
    changes: list[dict] = []
    for undo in plan.feedbacks:
        changes.append(
            {
                "feedback_id": str(undo.current.feedback_id),
                "removed_revision": undo.current.revision,
                "status": "withdrawn",
            }
        )
        s.delete(undo.current)
    s.flush()
    return changes
