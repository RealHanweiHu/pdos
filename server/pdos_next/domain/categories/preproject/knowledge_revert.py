"""D916: whole-run undo of the category knowledge one Xiaopai run wrote (P241 T0).

Each lineage the run touched goes back to what it was before the run: a lineage the
run created is withdrawn, one it superseded gets its previous version back as a new
version. History is append-only, as with ``category.knowledge.withdraw``; nothing is
deleted. The appended version is the confirming person's own act (``s0_0986`` checks it
against the run). A lineage someone changed after the run, an entry a person confirmed,
or a verified answer that would need its answer proof again blocks the whole undo.
"""

from dataclasses import dataclass

from sqlalchemy import select

from pdos_next.errors import DomainError

from .category_models import KnowledgeCurrent, KnowledgeEntry

OPERATION = "category.knowledge.add"


@dataclass(frozen=True)
class LineageUndo:
    current: KnowledgeCurrent
    last: KnowledgeEntry
    base: KnowledgeEntry | None  # The version before the run; None if the run created it.


@dataclass(frozen=True)
class KnowledgePlan:
    lineages: tuple


def _blocked(message):
    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", message)


def prepare(s, ctx, run, receipts):
    ids = {r.id for r in receipts if r.operation == OPERATION}
    written = s.scalars(
        select(KnowledgeEntry).where(
            KnowledgeEntry.tenant_id == ctx.tenant_id, KnowledgeEntry.receipt_id.in_(ids)
        )
    ).all()
    if len(written) != len(ids):
        _blocked("这次运行写下的品类资料不可读或已不完整。")
    lineages = []
    for lineage in sorted({row.lineage_id for row in written}):
        current = s.scalar(
            select(KnowledgeCurrent)
            .where(
                KnowledgeCurrent.tenant_id == ctx.tenant_id,
                KnowledgeCurrent.lineage_id == lineage,
            )
            .with_for_update()
        )
        if not current or current.category_id != ctx.category_id:
            raise DomainError("FORBIDDEN_SCOPE", "待撤回资料与运行范围不一致。", 403)
        own = sorted((row for row in written if row.lineage_id == lineage), key=lambda r: r.version)
        first = own[0].version
        later = s.scalars(
            select(KnowledgeEntry).where(
                KnowledgeEntry.tenant_id == ctx.tenant_id,
                KnowledgeEntry.lineage_id == lineage,
                KnowledgeEntry.version >= first,
            )
        ).all()
        if {row.id for row in later} != {row.id for row in own} or current.current_entry_id != own[
            -1
        ].id:
            _blocked("品类资料在这次运行之后已有修改，不能整次撤回。")
        if any(row.origin != "ai_draft" or row.run_id != run.id or row.confirmed_by for row in own):
            _blocked("品类资料已由人确认，请单独撤回该条资料。")
        base = (
            s.scalar(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.tenant_id == ctx.tenant_id,
                    KnowledgeEntry.lineage_id == lineage,
                    KnowledgeEntry.version == first - 1,
                )
            )
            if first > 1
            else None
        )
        if first > 1 and base is None:
            _blocked("品类资料的上一版本不可读。")
        if base is not None and base.action != "withdraw" and base.kind == "verified_answer":
            _blocked("已核实问答的上一版本须单独恢复。")
        lineages.append(LineageUndo(current, own[-1], base))
    return KnowledgePlan(tuple(lineages))


def apply(s, ctx, plan, receipt_id, run_id):
    from uuid import uuid4

    from .category_service import _context_hints

    changes = []
    for undo in plan.lineages:
        current, last, base = undo.current, undo.last, undo.base
        version = current.current_version + 1
        restore = base is not None and base.action != "withdraw"
        source = base if restore else last
        row = KnowledgeEntry(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            lineage_id=current.lineage_id,
            version=version,
            action="supersede" if restore else "withdraw",
            kind=source.kind,
            content=source.content,
            answer_sources=source.answer_sources,
            regions=source.regions,
            source_refs=source.source_refs,
            withdraw_reason=None
            if restore
            else (base.withdraw_reason if base is not None else f"整次撤回小Pai 运行 {run_id}"),
            # The person who confirmed the undo restores or withdraws it: their own
            # version from then on, so a later AI change needs their confirmation.
            origin="human",
            writer_id=ctx.requester_id,
            receipt_id=receipt_id,
        )
        s.add(row)
        s.flush([row])
        current.current_entry_id, current.current_version = row.id, version
        current.status = "active" if restore else "withdrawn"
        current.origin = row.origin
        _context_hints(s, ctx, "category_knowledge", current.lineage_id, version)
        changes.append(
            {
                "lineage_id": str(current.lineage_id),
                "version": version,
                "restored_version": base.version if restore else None,
                "status": current.status,
            }
        )
    return changes
