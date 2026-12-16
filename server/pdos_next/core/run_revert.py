"""Human T1 all-or-none rollback; original execution and receipts remain history."""

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select, text

from pdos_next.core.models import Artifact, Claim, Principal, Receipt, RunRevertedRecord
from pdos_next.core.request_proof import command_inputs_once
from pdos_next.core.service import reversible_claim
from pdos_next.errors import DomainError

# A retained run may contain product-scoped EvidenceLinks. Match their
# Category → Product fence before inspecting or reverting those rows.
category_lifecycle_fence = True

# Receipts ``prepared`` reverts itself, besides the NPI plan operations
# (``domain.projects.npi.automatic.OPERATIONS``) it hands to the NPI withdrawal.
# Category knowledge goes to ``knowledge_revert`` (it restores versioned lineages).
# Every no-qualification T0 write must be covered here or by its own by-run
# reverse; ``tests/agent/kernel/test_run_revert_coverage.py`` holds the gaps (D916).
DIRECT_OPERATIONS = frozenset(
    {
        "evidence.claim.record",
        "evidence.artifact.register",
        "evidence.link.create",
        "product.definition.item.patch",
        "category.knowledge.add",
        "work.external_wait.record",
        "proposal.item.patch",
        "supply.commitment.record",
        "field.feedback.create",
        "release.package.assemble",
    }
)

# P271 (s0_0989) reverted 14 additive/draft T0 operations by writing a side-table tombstone
# (``run_reverted_records``). P276 / D934: only 4 single views read that table; boards,
# attention prompts, automations, figures, gates and 小Pai reads did not, so a "reverted"
# record stayed active everywhere else while the revert returned 200. The set stays empty
# (``tests/agent/kernel/test_run_revert_coverage.py`` locks it): a whole-run undo must change
# the subject's own state, which every reader already respects, and is registered in
# ``DIRECT_OPERATIONS`` or a dedicated revert hook (D935). Runs holding these receipts are
# refused with ``UNDO_BLOCKED_BY_DEPENDENCY`` like any other unsupported result. The table
# and the four view filters stay for tombstones already written on local previews.
UNIVERSAL_REVERT_OPERATIONS: frozenset[str] = frozenset()

# P282 (D982): a public web snapshot is an immutable public reference (P120; even the named
# ``evidence.source.withdraw`` does not cover it). Whole-run undo keeps it, shows it in the
# preview and lists it in the receipt's ``kept_public_snapshots`` (checked by
# ``m3_evidence_run_revert_atom``, ``s0_1029``), and reverts everything the run derived. A run
# whose only results are kept snapshots has nothing to undo and is refused.
KEPT_ON_REVERT = {"research.snapshot.register": "public_web_snapshot"}
# Neutral tense: the same words stand in the preview and in the receipt.
KEPT_SNAPSHOT_REASON = (
    "公开网页快照是不可变的公开引用，整次撤回不删除，"
    "只撤回本次运行产生的可撤回草稿。"
)


def reverted_receipt_ids(s, tenant_id, *, operations=None):
    """Original receipt IDs retracted by ``ai.run.revert`` (P271)."""
    query = select(RunRevertedRecord.original_receipt_id).where(
        RunRevertedRecord.tenant_id == tenant_id
    )
    if operations:
        query = query.where(RunRevertedRecord.operation.in_(tuple(operations)))
    return set(s.scalars(query))


def reverted_subject_ids(s, tenant_id, subject_type):
    """Subject IDs retracted by ``ai.run.revert`` for a given ``subject_type`` (P271)."""
    return set(
        s.scalars(
            select(RunRevertedRecord.subject_id).where(
                RunRevertedRecord.tenant_id == tenant_id,
                RunRevertedRecord.subject_type == subject_type,
            )
        )
    )


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


@dataclass(frozen=True)
class RevertPlan:
    target: object
    receipts: tuple
    subjects: tuple
    epoch: int | None
    item_plan: object | None = None
    npi_plan: object | None = None
    knowledge_plan: object | None = None
    external_wait_plan: object | None = None
    universal_receipts: tuple = ()
    proposal_plan: object | None = None
    supply_commitment_plan: object | None = None
    field_feedback_plan: object | None = None
    release_package_plan: object | None = None
    kept_snapshots: tuple = ()


def _kept_snapshot(s, ctx, run, receipt):
    from pdos_next.core.agent_records import PublicWebSnapshot

    row = s.get(PublicWebSnapshot, receipt.subject_id)
    if (
        receipt.subject_type != KEPT_ON_REVERT[receipt.operation]
        or receipt.subject_revision != 1
        or row is None
        or row.tenant_id != ctx.tenant_id
        or row.category_id != ctx.category_id
        or row.receipt_id != receipt.id
        or row.registered_by_run_id != run.id
        or row.owner_id != run.requester_id
    ):
        raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", "公开网页快照的登记与本次运行不一致。")
    return {
        "receipt_id": str(receipt.id),
        "snapshot_id": str(row.id),
        "reason_code": "immutable_public_snapshot",
        "reason": KEPT_SNAPSHOT_REASON,
    }


def only_kept(kept, receipts):
    """A run whose every result is a kept snapshot has nothing to undo (P282)."""
    return bool(kept) and len(kept) == len(receipts)


def kept_public_snapshots(plan):
    return list(plan.kept_snapshots)


@command_inputs_once
def prepared(s, ctx, command, scope, payload):
    actor = s.get(Principal, ctx.actor_id)
    if ctx.run_id or ctx.agent_run_id or ctx.actor_id != ctx.requester_id or actor.kind != "human":
        raise DomainError("NAMED_DECISION_REQUIRED", "撤回须由当前授权本人确认。", 403)
    if payload.receipt_id:
        receipt, claim = reversible_claim(s, ctx, payload.receipt_id, scope.id)
        if command.expected_revision != claim.revision:
            raise DomainError("VERSION_CONFLICT", "待撤回记录已变化。")
        return RevertPlan(claim, (receipt,), (claim,), None)
    from pdos_next.agent.session.run_store import prepare_run_revert
    from pdos_next.domain.categories.preproject.evidence_models import EvidenceLink

    run, receipts = prepare_run_revert(s, ctx, payload.run_id, lock=True)
    if (
        run.product_id != scope.id
        or run.reverted_at
        or command.expected_revision != run.cancel_epoch + 1
    ):
        raise DomainError("VERSION_CONFLICT", "运行范围或撤回状态已变化，请重新核对。")
    from pdos_next.domain.projects.npi.automatic import OPERATIONS as NPI_AUTOMATIC

    if any(receipt.operation in NPI_AUTOMATIC for receipt in receipts):
        from pdos_next.domain.projects.npi.withdrawal import prepare

        return RevertPlan(
            run,
            tuple(receipts),
            (),
            run.cancel_epoch,
            npi_plan=prepare(s, ctx, command, run, receipts),
        )
    from pdos_next.domain.categories.products import definition_items

    item_plan = (
        definition_items.prepare_revert(s, ctx, run, receipts)
        if any(r.operation == "product.definition.item.patch" for r in receipts)
        else None
    )
    from pdos_next.domain.categories.preproject import knowledge_revert

    knowledge_plan = (
        knowledge_revert.prepare(s, ctx, run, receipts)
        if any(r.operation == knowledge_revert.OPERATION for r in receipts)
        else None
    )
    from pdos_next.domain.projects.external_wait import revert as external_wait_revert

    external_wait_plan = (
        external_wait_revert.prepare(s, ctx, run, receipts)
        if any(r.operation == external_wait_revert.OPERATION for r in receipts)
        else None
    )
    from pdos_next.domain.categories.preproject import proposal_revert

    proposal_plan = (
        proposal_revert.prepare(s, ctx, run, receipts)
        if any(r.operation == proposal_revert.OPERATION for r in receipts)
        else None
    )
    from pdos_next.domain.manufacturing.supply_commitments import (
        revert as supply_commitment_revert,
    )
    from pdos_next.domain.manufacturing.supply_commitments.schemas import (
        OPERATION as SUPPLY_COMMITMENT,
    )

    supply_commitment_plan = (
        supply_commitment_revert.prepare(s, ctx, run, receipts)
        if any(r.operation == SUPPLY_COMMITMENT for r in receipts)
        else None
    )
    from pdos_next.domain.quality.field_feedback import revert as field_feedback_revert

    field_feedback_plan = (
        field_feedback_revert.prepare(s, ctx, run, receipts)
        if any(r.operation == field_feedback_revert.OPERATION for r in receipts)
        else None
    )
    from pdos_next.domain.manufacturing.release import revert as release_revert

    release_package_plan = (
        release_revert.prepare(s, ctx, run, receipts)
        if any(r.operation == release_revert.OPERATION for r in receipts)
        else None
    )
    subjects = []
    universal_receipts = []
    kept_snapshots = []
    own_receipt_ids = {r.id for r in receipts}
    # Lock the complete target set in a stable order before applying any effect.
    for receipt in sorted(receipts, key=lambda r: (r.subject_type, str(r.subject_id))):
        if receipt.operation in {
            "product.definition.item.patch",
            knowledge_revert.OPERATION,
            external_wait_revert.OPERATION,
            proposal_revert.OPERATION,
            SUPPLY_COMMITMENT,
            field_feedback_revert.OPERATION,
            release_revert.OPERATION,
        }:
            continue
        if receipt.operation in KEPT_ON_REVERT:
            kept_snapshots.append(_kept_snapshot(s, ctx, run, receipt))
            continue
        if receipt.operation in UNIVERSAL_REVERT_OPERATIONS:
            if receipt.category_id != ctx.category_id or (
                run.product_id is not None and receipt.product_id != run.product_id
            ):
                raise DomainError("FORBIDDEN_SCOPE", "待撤回对象与回执范围不一致。", 403)
            already = s.scalar(
                select(RunRevertedRecord.id).where(
                    RunRevertedRecord.tenant_id == ctx.tenant_id,
                    RunRevertedRecord.original_receipt_id == receipt.id,
                )
            )
            if already is not None:
                raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", "该记录已经撤回，不能重复撤回。")
            later_receipt = s.scalar(
                select(Receipt.id)
                .where(
                    Receipt.tenant_id == ctx.tenant_id,
                    Receipt.subject_type == receipt.subject_type,
                    Receipt.subject_id == receipt.subject_id,
                    Receipt.id.notin_(own_receipt_ids),
                    Receipt.created_at >= receipt.created_at,
                )
                .limit(1)
            )
            if later_receipt is not None:
                raise DomainError(
                    "UNDO_BLOCKED_BY_DEPENDENCY", "运行结果已有后续办理，不能整次撤回。"
                )
            universal_receipts.append(receipt)
            continue
        if receipt.operation == "evidence.claim.record":
            _, subject = reversible_claim(s, ctx, receipt.id, receipt.product_id)
        elif receipt.operation == "evidence.artifact.register":
            subject = s.scalar(
                select(Artifact).where(Artifact.id == receipt.subject_id).with_for_update()
            )
            if (
                not subject
                or subject.status != "active"
                or subject.revision != receipt.subject_revision
                or subject.owner_id != ctx.requester_id
                or subject.original_id is not None
            ):
                raise DomainError(
                    "UNDO_BLOCKED_BY_DEPENDENCY", "资料已改变或不是本次运行的独立草稿。"
                )
        elif receipt.operation == "evidence.link.create":
            subject = s.scalar(
                select(EvidenceLink).where(EvidenceLink.id == receipt.subject_id).with_for_update()
            )
            if (
                not subject
                or subject.reverted_by_receipt_id
                or subject.run_id != run.id
                or subject.origin != "ai_draft"
                or subject.writer_id != run.writer_id
            ):
                raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", "关联已变化或不属于本次运行。")
            if subject.target_type == "proposal_item":
                from pdos_next.domain.categories.preproject.access import proposal
                from pdos_next.domain.categories.preproject.models import ProposalItem

                item = s.get(ProposalItem, subject.target_id)
                owner = proposal(s, ctx, item.proposal_id, lock=True) if item else None
                # D982: the same run may have changed or removed the linked item; its
                # undo restores the item, so the link only needs a base or run version.
                compensated = proposal_plan is not None and proposal_plan.covers_link(
                    subject.target_id, subject.target_version
                )
                if (
                    not owner
                    or owner.owner_id != ctx.requester_id
                    or owner.status not in {"draft", "returned"}
                    or (
                        not compensated
                        and (item.removed or item.current_version != subject.target_version)
                    )
                ):
                    raise DomainError(
                        "UNDO_BLOCKED_BY_DEPENDENCY", "关联条目已有人工修改或已提交。"
                    )
            elif subject.target_type == "definition_spec":
                from pdos_next.domain.categories.products.models import (
                    DefinitionRevision,
                    DefinitionSpecCurrent,
                    DefinitionSpecRow,
                )

                spec = s.get(DefinitionSpecRow, subject.target_id)
                definition = s.get(DefinitionRevision, spec.definition_id) if spec else None
                pointer = (
                    s.scalar(
                        select(DefinitionSpecCurrent).where(
                            DefinitionSpecCurrent.tenant_id == ctx.tenant_id,
                            DefinitionSpecCurrent.item_id == spec.item_id,
                        )
                    )
                    if spec
                    else None
                )
                if (
                    not definition
                    or definition.sealed
                    or definition.status != "draft"
                    or not pointer
                    or pointer.current_row_id != spec.id
                    or pointer.removed
                ):
                    raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", "关联定义已固定或不可读。")
        else:
            raise DomainError(
                "UNDO_BLOCKED_BY_DEPENDENCY",
                "运行含已发布、具名决定或尚不支持撤回的结果，不能部分撤回。",
            )
        if subject.category_id != ctx.category_id or (
            getattr(subject, "product_id", receipt.product_id) != receipt.product_id
        ):
            raise DomainError("FORBIDDEN_SCOPE", "待撤回对象与回执范围不一致。", 403)
        subjects.append(subject)
    if item_plan:
        subjects.extend(item_plan.original_rows)
    if only_kept(kept_snapshots, receipts):
        raise DomainError(
            "UNDO_BLOCKED_BY_DEPENDENCY",
            "本次运行只登记了不可撤回的公开网页快照，没有可撤回的草稿结果。",
        )
    kept_snapshots.sort(key=lambda item: item["receipt_id"])
    import json

    from pdos_next.domain.categories.products.models import DefinitionSpecRow

    legacy_receipts = [r for r in receipts if r.operation not in UNIVERSAL_REVERT_OPERATIONS]
    if legacy_receipts and s.scalar(
        text(
            "SELECT revert_subjects_consumed(:tenant,:category,"
            "CAST(:targets AS jsonb),CAST(:receipts AS uuid[]))"
        ),
        {
            "tenant": ctx.tenant_id,
            "category": ctx.category_id,
            "targets": json.dumps(
                [
                    {
                        "type": "claim"
                        if isinstance(row, Claim)
                        else (
                            "definition_spec"
                            if isinstance(row, DefinitionSpecRow)
                            else "evidence_link"
                            if isinstance(row, EvidenceLink)
                            else "artifact"
                        ),
                        "id": str(row.id),
                    }
                    for row in subjects
                ]
                + [
                    {"type": "category_knowledge", "id": str(undo.current.lineage_id)}
                    for undo in (knowledge_plan.lineages if knowledge_plan else ())
                ]
                + [
                    {"type": "external_wait", "id": str(undo.current.wait_id)}
                    for undo in (external_wait_plan.waits if external_wait_plan else ())
                ]
                + (proposal_revert.targets(proposal_plan) if proposal_plan else [])
                + (
                    supply_commitment_revert.targets(supply_commitment_plan)
                    if supply_commitment_plan
                    else []
                )
                + (
                    field_feedback_revert.targets(field_feedback_plan)
                    if field_feedback_plan
                    else []
                )
                + (release_revert.targets(release_package_plan) if release_package_plan else [])
            ),
            "receipts": [row.id for row in legacy_receipts],
        },
    ):
        raise DomainError("UNDO_BLOCKED_BY_DEPENDENCY", "运行结果已有后续消费，不能部分撤回。")
    return RevertPlan(
        run,
        tuple(receipts),
        tuple(subjects),
        run.cancel_epoch,
        item_plan,
        knowledge_plan=knowledge_plan,
        external_wait_plan=external_wait_plan,
        universal_receipts=tuple(universal_receipts),
        proposal_plan=proposal_plan,
        supply_commitment_plan=supply_commitment_plan,
        field_feedback_plan=field_feedback_plan,
        release_package_plan=release_package_plan,
        kept_snapshots=tuple(kept_snapshots),
    )


def validate(s, ctx, command, scope, payload):
    prepared(s, ctx, command, scope, payload)


def confirmation_subject(s, ctx, command, scope, payload):
    plan = prepared(s, ctx, command, scope, payload)
    return ("agent_run" if payload.run_id else "claim"), plan.target


def preview_view(s, ctx, command, scope, payload):
    plan = prepared(s, ctx, command, scope, payload)
    return {
        "payload": semantic(payload),
        "run_id": str(payload.run_id) if payload.run_id else None,
        "receipts": [
            {
                "id": str(r.id),
                "operation": r.operation,
                "subject_id": str(r.subject_id),
                "revision": r.subject_revision,
            }
            for r in plan.receipts
        ],
        **({"npi": plan.npi_plan.body} if plan.npi_plan else {}),
        **(
            {"kept_public_snapshots": kept_public_snapshots(plan)}
            if plan.kept_snapshots
            else {}
        ),
        "effect": (
            "逐项撤回符合条件的生成计划、任务与阶段设置，所列受保护结果及原始回执保留。"
            if plan.npi_plan
            else "撤回全部尚未被后续工作消费的草稿，原文、运行结果与历史回执保留。"
            + (
                f"本次登记的 {len(plan.kept_snapshots)} 份公开网页快照"
                "是不可变的公开引用，保留不删除。"
                if plan.kept_snapshots
                else ""
            )
        ),
    }


def apply(s, ctx, command, scope, payload):
    plan = prepared(s, ctx, command, scope, payload)
    if plan.npi_plan:
        from pdos_next.domain.projects.npi.withdrawal import apply as withdraw_planning

        changes = withdraw_planning(s, ctx, command, scope, plan.npi_plan)
        return (
            SimpleNamespace(
                id=plan.target.id,
                revision=plan.epoch + 1,
                status="reverted",
                npi_prepared=plan.npi_plan,
                action_result={
                    "receipt_ids": [str(receipt.id) for receipt in plan.receipts],
                    "execution_state": plan.target.state,
                    "npi_changes": changes,
                    "retained_items": plan.npi_plan.body["retained"],
                },
            ),
            "agent_run",
            "private",
        )
    from pdos_next.domain.categories.preproject.evidence_models import EvidenceLink

    receipt_id = uuid4()
    from pdos_next.domain.categories.products import definition_items
    from pdos_next.domain.categories.products.models import DefinitionSpecRow

    changed_rows = (
        definition_items.apply_revert(s, ctx, plan.item_plan, receipt_id) if plan.item_plan else []
    )
    knowledge_changes = []
    if plan.knowledge_plan:
        from pdos_next.domain.categories.preproject import knowledge_revert

        knowledge_changes = knowledge_revert.apply(
            s, ctx, plan.knowledge_plan, receipt_id, payload.run_id
        )
    external_wait_changes = []
    if plan.external_wait_plan:
        from pdos_next.domain.projects.external_wait import revert as external_wait_revert

        external_wait_changes = external_wait_revert.apply(s, ctx, plan.external_wait_plan)
    supply_commitment_changes = []
    if plan.supply_commitment_plan:
        from pdos_next.domain.manufacturing.supply_commitments import (
            revert as supply_commitment_revert,
        )

        supply_commitment_changes = supply_commitment_revert.apply(
            s, ctx, plan.supply_commitment_plan
        )
    field_feedback_changes = []
    if plan.field_feedback_plan:
        from pdos_next.domain.quality.field_feedback import revert as field_feedback_revert

        field_feedback_changes = field_feedback_revert.apply(s, ctx, plan.field_feedback_plan)
    release_package_changes = []
    if plan.release_package_plan:
        from pdos_next.domain.manufacturing.release import revert as release_revert

        release_package_changes = release_revert.apply(s, ctx, plan.release_package_plan)
    for subject in plan.subjects:
        if isinstance(subject, DefinitionSpecRow):
            continue
        if isinstance(subject, EvidenceLink):
            subject.reverted_by_receipt_id = receipt_id
            continue
        subject.status = "reverted" if isinstance(subject, Claim) else "withdrawn"
        subject.revision += 1
    proposal_changes = None
    if plan.proposal_plan:
        # After the run's links are reverted: the source recount sees only what stays.
        from pdos_next.domain.categories.preproject import proposal_revert

        proposal_changes = proposal_revert.apply(s, ctx, plan.proposal_plan, receipt_id)
    if payload.run_id:
        # The technical owner is stamped only after this Human receipt is flushed.
        subject = SimpleNamespace(
            id=plan.target.id,
            revision=plan.epoch + 1,
            status="reverted",
            prepared_receipt_id=receipt_id,
            universal_receipts=plan.universal_receipts,
            action_result={
                "receipt_ids": [str(r.id) for r in plan.receipts],
                "execution_state": plan.target.state,
                "definition_item_changes": [definition_items._change(row) for row in changed_rows],
                "retained_items": list(plan.item_plan.retained) if plan.item_plan else [],
                **({"knowledge_changes": knowledge_changes} if knowledge_changes else {}),
                **(
                    {"external_wait_changes": external_wait_changes}
                    if external_wait_changes
                    else {}
                ),
                **({"proposal_item_changes": proposal_changes} if proposal_changes else {}),
                **(
                    {"supply_commitment_changes": supply_commitment_changes}
                    if supply_commitment_changes
                    else {}
                ),
                **(
                    {"field_feedback_changes": field_feedback_changes}
                    if field_feedback_changes
                    else {}
                ),
                **(
                    {"release_package_changes": release_package_changes}
                    if release_package_changes
                    else {}
                ),
                **(
                    {"kept_public_snapshots": kept_public_snapshots(plan)}
                    if plan.kept_snapshots
                    else {}
                ),
                **(
                    {
                        "reverted_records": [
                            {
                                "original_receipt_id": str(r.id),
                                "operation": r.operation,
                                "subject_type": r.subject_type,
                                "subject_id": str(r.subject_id),
                                "subject_revision": r.subject_revision,
                            }
                            for r in plan.universal_receipts
                        ]
                    }
                    if plan.universal_receipts
                    else {}
                ),
            },
        )
        return subject, "agent_run", "private"
    return plan.target, "claim", plan.target.visibility


def finalize_receipt(s, ctx, command, scope, payload, subject, receipt):
    if getattr(subject, "npi_prepared", None):
        from pdos_next.domain.projects.npi.withdrawal import finalize

        finalize(s, ctx, command, subject.npi_prepared, receipt)
    universal = getattr(subject, "universal_receipts", ())
    if universal and payload.run_id:
        for orig in universal:
            s.add(
                RunRevertedRecord(
                    id=uuid4(),
                    tenant_id=ctx.tenant_id,
                    category_id=ctx.category_id,
                    product_id=orig.product_id,
                    run_id=payload.run_id,
                    revert_receipt_id=receipt.id,
                    original_receipt_id=orig.id,
                    operation=orig.operation,
                    subject_type=orig.subject_type,
                    subject_id=orig.subject_id,
                    subject_revision=orig.subject_revision,
                    reverted_by=ctx.requester_id,
                )
            )
        s.flush()
    if payload.run_id:
        from pdos_next.agent.session.run_store import finish_run_revert

        finish_run_revert(
            s,
            ctx,
            payload.run_id,
            revert_receipt_id=receipt.id,
            expected_cancel_epoch=command.expected_revision - 1,
        )
    # P41 item 8 / P109: a withdrawal can push a pilot T0 qualification over its
    # threshold; the database records the hold from the facts in this transaction.
    from pdos_next.agent.governance.skill_quality import record_breaches

    record_breaches(s, ctx.tenant_id)
