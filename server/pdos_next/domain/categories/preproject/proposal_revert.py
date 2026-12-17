"""D982: whole-run undo of the proposal items one Xiaopai run wrote (P241 T0).

Every item the run touched goes back to what it was before the run, as a new version
appended by the person who confirms the undo: an item the run created gets a removed
version, an item it changed gets an exact copy of the version before the run. Item
versions, revisions and receipts are never rewritten; the proposal gains one revision.
Sources are recounted from the document at commit, as the evidence-link undo does.

The whole undo is refused (``UNDO_BLOCKED_BY_DEPENDENCY``) when the proposal is no
longer an editable draft of the confirming person, an item was changed or confirmed
after the run, the proposal was submitted after the run, another current item refers to
an item the run created, or evidence someone else linked would silently drop. ``s0_1022``
checks the same facts at commit.
"""

import json
from dataclasses import dataclass

from sqlalchemy import select

from pdos_next.core.service import digest
from pdos_next.errors import DomainError

OPERATION = "proposal.item.patch"


@dataclass(frozen=True)
class ItemUndo:
    pointer: object
    last: object
    base: object | None  # The version before the run; None if the run created the item.
    first_version: int


@dataclass(frozen=True)
class ProposalPlan:
    proposal: object
    items: tuple

    def covers_link(self, item_id, target_version):
        """A link of the run on the base or a run version of an item this undo compensates."""
        return any(
            undo.pointer.id == item_id
            and undo.first_version - 1 <= target_version <= undo.last.version
            for undo in self.items
        )


def _blocked(message):
    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", message)


def targets(plan):
    """Consumer-scan targets: one per item; ``s0_1022`` derives the same set."""
    return [{"type": "proposal_item", "id": str(undo.pointer.id)} for undo in plan.items]


def prepare(s, ctx, run, receipts):
    from pdos_next.domain.categories.preproject.evidence_models import EvidenceLink

    from .access import proposal
    from .models import ProposalItem, ProposalItemVersion, ProposalSubmission

    own = [r for r in receipts if r.operation == OPERATION]
    if any(
        r.agent_run_id != run.id
        # A prepared candidate is confirmed by the requester: blocked below, not out of scope.
        or r.actor_id not in {run.writer_id, run.requester_id}
        or r.requester_id != run.requester_id
        or r.category_id != ctx.category_id
        or r.subject_type != "proposal"
        or r.subject_id != run.proposal_id
        for r in own
    ):
        raise DomainError("FORBIDDEN_SCOPE", "回执不属于这次运行的立项书。", 403)
    row = proposal(s, ctx, run.proposal_id, lock=True)
    if row.owner_id != ctx.requester_id or row.status not in {"draft", "returned"}:
        _blocked("立项书已提交评审或不再由你编辑，不能整次撤回。")
    written = s.scalars(
        select(ProposalItemVersion).where(
            ProposalItemVersion.tenant_id == ctx.tenant_id,
            ProposalItemVersion.receipt_id.in_({r.id for r in own}),
        )
    ).all()
    if not written or {v.receipt_id for v in written} != {r.id for r in own}:
        _blocked("这次运行写下的立项书条目不可读或已不完整。")
    if any(
        v.proposal_id != row.id
        or v.origin != "ai_draft"
        or v.run_id != run.id
        or v.writer_id != run.writer_id
        or v.confirmed_by is not None
        for v in written
    ) or any(r.actor_id != run.writer_id for r in own):
        _blocked("立项书条目已由人确认，请单独修改该条目。")
    # Revisions, not clocks: a submission freezes the revision it saw, and every patch
    # receipt carries the revision it produced (s0_1022 compares the same numbers).
    started = min(r.subject_revision for r in own)
    if s.scalar(
        select(ProposalSubmission.id)
        .where(
            ProposalSubmission.tenant_id == ctx.tenant_id,
            ProposalSubmission.proposal_id == row.id,
            ProposalSubmission.revision >= started,
        )
        .limit(1)
    ):
        _blocked("立项书在这次运行之后提交过评审，不能整次撤回。")
    run_receipts = {r.id for r in receipts}
    undo = []
    for item_id in sorted({v.item_id for v in written}, key=str):
        pointer = s.scalar(
            select(ProposalItem)
            .where(ProposalItem.tenant_id == ctx.tenant_id, ProposalItem.id == item_id)
            .with_for_update()
        )
        mine = sorted((v for v in written if v.item_id == item_id), key=lambda v: v.version)
        first = mine[0].version
        later = s.scalars(
            select(ProposalItemVersion.id).where(
                ProposalItemVersion.tenant_id == ctx.tenant_id,
                ProposalItemVersion.item_id == item_id,
                ProposalItemVersion.version >= first,
            )
        ).all()
        if (
            not pointer
            or pointer.proposal_id != row.id
            or set(later) != {v.id for v in mine}
            or pointer.current_version != mine[-1].version
        ):
            _blocked("立项书条目在这次运行之后已有修改，不能整次撤回。")
        base = (
            s.scalar(
                select(ProposalItemVersion).where(
                    ProposalItemVersion.tenant_id == ctx.tenant_id,
                    ProposalItemVersion.item_id == item_id,
                    ProposalItemVersion.version == first - 1,
                )
            )
            if first > 1
            else None
        )
        if first > 1 and base is None:
            _blocked("立项书条目的上一版本不可读。")
        # Evidence on the restored version or on the run's versions would drop silently;
        # the run's own links are reverted with it.
        if s.scalar(
            select(EvidenceLink.id)
            .where(
                EvidenceLink.tenant_id == ctx.tenant_id,
                EvidenceLink.target_type == "proposal_item",
                EvidenceLink.target_id == item_id,
                EvidenceLink.target_version >= first - 1,
                EvidenceLink.reverted_by_receipt_id.is_(None),
                EvidenceLink.receipt_id.notin_(run_receipts),
            )
            .limit(1)
        ):
            _blocked("立项书条目已关联其他依据，请先处理这些关联。")
        undo.append(ItemUndo(pointer, mine[-1], base, first))
    created = {str(u.pointer.id) for u in undo if u.base is None}
    if created:
        touched = {u.pointer.id for u in undo}
        others = s.execute(
            select(ProposalItemVersion.content, ProposalItemVersion.source_refs)
            .join(
                ProposalItem,
                (ProposalItem.tenant_id == ProposalItemVersion.tenant_id)
                & (ProposalItem.id == ProposalItemVersion.item_id)
                & (ProposalItem.current_version == ProposalItemVersion.version),
            )
            .where(
                ProposalItem.tenant_id == ctx.tenant_id,
                ProposalItem.proposal_id == row.id,
                ProposalItem.removed.is_(False),
                ProposalItem.id.notin_(touched),
            )
        ).all()
        cited = json.dumps([list(row) for row in others])
        if any(identity in cited for identity in created):
            _blocked("其他条目引用了这次运行新建的条目，不能整次撤回。")
    return ProposalPlan(row, tuple(undo))


def apply(s, ctx, plan, receipt_id):
    """Append compensation, recount sources and record one proposal revision."""
    from uuid import uuid4

    from .models import ProposalItemVersion, ProposalRevision
    from .views import document

    row = plan.proposal
    changes = []
    for undo in plan.items:
        pointer, last, base = undo.pointer, undo.last, undo.base
        restore = base is not None
        pointer.current_version += 1
        pointer.removed = base.removed if restore else True
        version = ProposalItemVersion(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            proposal_id=row.id,
            item_id=pointer.id,
            version=pointer.current_version,
            kind=(base or last).kind,
            content=(base or last).content,
            # A removed item cites nothing: its sources leave the document with it.
            source_refs=base.source_refs if restore else [],
            # The person who confirmed the undo owns the result, so a later AI change
            # to a restored item needs their confirmation.
            origin="human",
            writer_id=ctx.actor_id,
            run_id=None,
            confirmed_by=None,
            prepared_candidate_id=None,
            receipt_id=receipt_id,
            removed=pointer.removed,
        )
        s.add(version)
        changes.append(
            {
                "item_id": str(pointer.id),
                "version": pointer.current_version,
                "restored_version": base.version if restore else None,
                "removed": pointer.removed,
            }
        )
    s.flush()
    # Sources are recounted at commit by s0_1022's guard (definer), after link reverts.
    row.context_hint = True
    row.revision += 1
    s.flush()
    s.add(
        ProposalRevision(
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            proposal_id=row.id,
            revision=row.revision,
            changed_items=[{"item_id": c["item_id"], "version": c["version"]} for c in changes],
            actor_id=ctx.actor_id,
            run_id=None,
            receipt_id=receipt_id,
            document_digest=digest(document(s, row)),
        )
    )
    s.flush()
    return {"proposal_id": str(row.id), "revision": row.revision, "items": changes}
