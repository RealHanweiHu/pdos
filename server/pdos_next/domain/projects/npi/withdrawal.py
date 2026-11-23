"""Named partial withdrawal of generated planning facts under current object locks."""

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import UUID, uuid5

from sqlalchemy import select

from pdos_next.core.contracts import Command
from pdos_next.core.models import now
from pdos_next.domain.projects.discussions.models import DiscussionThread
from pdos_next.domain.projects.forecast_refresh.models import WorkForecastRefresh
from pdos_next.domain.projects.governance.models import GovernanceEvent
from pdos_next.domain.projects.models import PlanProposal, PlanRevision
from pdos_next.domain.projects.work import owner, rules
from pdos_next.domain.projects.work.changes import pending_reference
from pdos_next.domain.projects.work.models import (
    ProjectStatusUpdate,
    WorkCommitmentVersion,
    WorkTaskVersion,
)
from pdos_next.domain.projects.work.revision import validate_revision
from pdos_next.domain.projects.work.schemas import TaskRevisePayload, TaskSnapshot
from pdos_next.errors import DomainError

from .automatic import OPERATIONS, prebaseline
from .withdrawal_models import PlanningWithdrawal


@dataclass(frozen=True)
class Prepared:
    project: object
    body: dict
    tasks: tuple


def _candidate_task(s, ctx, row, writer_id):
    from .origins import task_is_candidate

    return task_is_candidate(s, ctx, row, writer_id)


def stage_withdrawals(s, project):
    return {
        identity: str(fact.receipt_id)
        for fact in s.scalars(
            select(PlanningWithdrawal).where(
                PlanningWithdrawal.tenant_id == project.tenant_id,
                PlanningWithdrawal.project_id == project.id,
            )
        )
        for identity in fact.body["stage_event_ids"]
    }


def prepare(s, ctx, command, run, receipts):
    rules.require(
        receipts and any(receipt.operation in OPERATIONS for receipt in receipts),
        "本运行没有可核对的项目计划动作。",
        "UNDO_BLOCKED_BY_DEPENDENCY",
    )
    project = owner.project(s, ctx, run.product_id, run.project_id, lock=True)
    rules.require(
        project.owner_id == ctx.requester_id,
        "计划撤回由当前项目负责人确认。",
        "FORBIDDEN_SCOPE",
        403,
    )
    by_receipt = {receipt.id: receipt for receipt in receipts}
    current = list(
        s.scalars(
            owner.current_task_query(ctx.tenant_id, project.id, lock=True)
            .order_by(WorkTaskVersion.task_id)
        )
    )
    births = {
        row.task_id: row
        for row in s.scalars(
            select(WorkTaskVersion).where(
                WorkTaskVersion.tenant_id == ctx.tenant_id,
                WorkTaskVersion.project_id == project.id,
                WorkTaskVersion.revision == 1,
            )
        )
    }
    task_rows = {
        row.id: row
        for row in s.scalars(
            select(WorkTaskVersion).where(
                WorkTaskVersion.tenant_id == ctx.tenant_id,
                WorkTaskVersion.receipt_id.in_(by_receipt),
            )
        )
    }
    retained_tasks, candidates = {}, []
    for row in current:
        birth = births[row.task_id]
        if birth.receipt_id not in by_receipt:
            continue
        reason = None
        if row.state not in {"proposed", "assigned"}:
            reason = "任务已承接、提交、完成或取消，保留实际记录。"
        elif row.actor_id != run.writer_id and not _candidate_task(s, ctx, row, run.writer_id):
            reason = "任务已经由人维护。"
        elif pending_reference(s, ctx.tenant_id, project.id, row.task_id, row.revision):
            reason = "任务已被待办理的具名变更请求引用。"
        elif s.scalar(
            select(DiscussionThread.id)
            .where(
                DiscussionThread.tenant_id == ctx.tenant_id,
                DiscussionThread.project_id == project.id,
                DiscussionThread.subject_type == "work_task",
                DiscussionThread.subject_id == row.task_id,
            )
            .limit(1)
        ):
            reason = "任务已经有具名讨论或评论。"
        elif s.scalar(
            select(WorkCommitmentVersion.id)
            .where(
                WorkCommitmentVersion.tenant_id == ctx.tenant_id,
                WorkCommitmentVersion.task_id == row.task_id,
            )
            .limit(1)
        ):
            reason = "任务已经有个人承诺或履行记录。"
        elif s.scalar(
            select(ProjectStatusUpdate.id)
            .where(
                ProjectStatusUpdate.tenant_id == ctx.tenant_id,
                ProjectStatusUpdate.project_id == project.id,
                ProjectStatusUpdate.command["envelope"]["payload"]["task_refs"].contains(
                    [
                        {"id": str(row.task_id)},
                    ]
                ),
            )
            .limit(1)
        ):
            reason = "任务已经被具名项目状态引用。"
        elif s.scalar(
            select(GovernanceEvent.id)
            .where(
                GovernanceEvent.tenant_id == ctx.tenant_id,
                GovernanceEvent.project_id == project.id,
                GovernanceEvent.review["follow_ups"].contains([{"task": {"id": str(row.task_id)}}]),
            )
            .limit(1)
        ):
            reason = "任务已经被阶段决定引用。"
        try:
            owner.sources_current(s, ctx, run.product_id, row.source_basis)
        except DomainError as error:
            reason = error.message
        if reason:
            retained_tasks[row.task_id] = reason
        else:
            candidates.append(row)
    from pdos_next.domain.projects.governance.service import events

    history = events(s, ctx, project.id)
    stage_rows = [
        row
        for row in history
        if row.receipt_id in by_receipt
        and row.operation in {"work.stage.adopt", "work.stage.milestone.bind"}
        and not getattr(row, "withdrawal_receipt_id", None)
    ]
    stage_ids, stage_reason = [], "阶段设置已有后续具名办理，保留阶段历史。"
    if (
        stage_rows
        and prebaseline(s, project)
        and all(
            row.receipt_id in by_receipt
            for row in history
            if row.revision >= stage_rows[0].revision
            and not getattr(row, "withdrawal_receipt_id", None)
        )
    ):
        stage_ids = [str(row.id) for row in stage_rows]
    active_stages = [
        row
        for row in history
        if str(row.id) not in stage_ids and not getattr(row, "withdrawal_receipt_id", None)
    ]
    applied = next(
        (
            receipt
            for receipt in receipts
            if receipt.operation == "work.plan.apply"
            and receipt.subject_id == project.current_plan_id
        ),
        None,
    )
    restore_id, withdraw_plan, plan_reason = None, None, "计划已有后续版本或被当前工作消费。"
    forecast_consumed = applied and s.scalar(
        select(WorkForecastRefresh.id)
        .where(
            WorkForecastRefresh.tenant_id == ctx.tenant_id,
            WorkForecastRefresh.plan_id == applied.subject_id,
        )
        .limit(1)
    )
    if applied and prebaseline(s, project) and not active_stages and not forecast_consumed:
        linked = [
            row
            for row in current
            if row.state != "cancelled"
            and row.source_basis.get("npi_plan_task", {}).get("plan_id") == str(applied.subject_id)
        ]
        if all(row in candidates for row in linked):
            plan = s.get(PlanRevision, applied.subject_id)
            proposal = s.get(PlanProposal, plan.proposal_id)
            withdraw_plan, restore_id = str(plan.id), proposal.base_plan_id
    projected = SimpleNamespace(
        id=project.id,
        tenant_id=project.tenant_id,
        framework_id=project.framework_id,
        owner_id=project.owner_id,
        current_plan_id=restore_id if withdraw_plan else project.current_plan_id,
    )
    selected = []
    for row in candidates:
        before = TaskSnapshot.model_validate(row.body)
        cancellation = TaskRevisePayload(
            project_id=project.id,
            task={"id": row.task_id, "revision": row.revision},
            action="cancel",
            sources=row.sources,
            reason=f"按运行 {run.id} 撤回尚未承接的生成任务。",
        )
        after = rules.transition(
            "work.task.revise", cancellation, current=before, actor_id=ctx.requester_id, at=now()
        )
        try:
            validate_revision(
                s,
                ctx,
                projected,
                before,
                after,
                removed_task_ids={item.task_id for item in candidates},
            )
        except DomainError as error:
            retained_tasks[row.task_id] = error.message
        else:
            selected.append(row)
    if withdraw_plan and len(selected) != len(candidates):
        # Re-evaluate the retained plan normally, keeping its outcome protection.
        withdraw_plan, restore_id = None, None
        projected.current_plan_id = project.current_plan_id
        selected = []
        for row in candidates:
            before = TaskSnapshot.model_validate(row.body)
            cancellation = TaskRevisePayload(
                project_id=project.id,
                task={"id": row.task_id, "revision": row.revision},
                action="cancel",
                sources=row.sources,
                reason=f"按运行 {run.id} 撤回生成任务。",
            )
            after = rules.transition(
                "work.task.revise",
                cancellation,
                current=before,
                actor_id=ctx.requester_id,
                at=now(),
            )
            try:
                validate_revision(
                    s,
                    ctx,
                    projected,
                    before,
                    after,
                    removed_task_ids={item.task_id for item in candidates},
                )
            except DomainError as error:
                retained_tasks[row.task_id] = error.message
            else:
                retained_tasks.pop(row.task_id, None)
                selected.append(row)
    retained = []
    selected_ids = {row.task_id for row in selected}
    for receipt in receipts:
        reason = None
        if receipt.operation not in OPERATIONS:
            reason = "此条属于其他领域，保留原内容及回执，按该领域的撤回规则办理。"
        elif receipt.operation.startswith("work.task."):
            row = task_rows[receipt.subject_id]
            if row.task_id not in selected_ids:
                reason = retained_tasks.get(row.task_id, "原任务建立于其他运行，保留原任务历史。")
        elif receipt.operation == "work.plan.apply" and str(receipt.subject_id) != withdraw_plan:
            reason = plan_reason
        elif (
            receipt.operation.startswith("work.stage.") and str(receipt.subject_id) not in stage_ids
        ):
            reason = stage_reason
        if reason:
            retained.append(
                {
                    "receipt_id": str(receipt.id),
                    "operation": receipt.operation,
                    "subject_id": str(receipt.subject_id),
                    "reason": reason,
                }
            )
    return Prepared(
        project,
        {
            "project_id": str(project.id),
            "project_revision": project.revision,
            "current_plan_id": str(project.current_plan_id) if project.current_plan_id else None,
            "withdraw_plan_id": withdraw_plan,
            "restore_plan_id": str(restore_id) if restore_id else None,
            "stage_event_ids": stage_ids,
            "tasks": [{"id": str(row.task_id), "revision": row.revision} for row in selected],
            "retained": retained,
        },
        tuple(selected),
    )


def apply(s, ctx, command, product, prepared):
    from pdos_next.core.service import execute, preview_command

    project, body = prepared.project, prepared.body
    if body["withdraw_plan_id"]:
        project.current_plan_id = UUID(body["restore_plan_id"]) if body["restore_plan_id"] else None
    project.revision += 1
    s.flush([project])
    changes = []
    for row in prepared.tasks:
        identity = uuid5(command.command_id, "withdraw-task:" + str(row.task_id))
        request = Command(
            command_id=identity,
            idempotency_key=str(identity),
            operation="work.task.revise",
            category_id=ctx.category_id,
            product_id=product.id,
            expected_revision=product.revision,
            source_read_set=row.reads,
            payload=TaskRevisePayload(
                project_id=project.id,
                task={"id": row.task_id, "revision": row.revision},
                action="cancel",
                sources=row.sources,
                reason=f"按运行 {command.payload['run_id']} 撤回尚未承接的生成任务。",
            ).model_dump(mode="json"),
        )
        preview = preview_command(s, ctx, request)
        saved = execute(s, ctx, Command.model_validate(preview["command"]))
        changes.append(
            {
                "kind": "task",
                "id": str(row.task_id),
                "revision": saved["subject_revision"],
                "receipt_id": saved["id"],
                "state": "cancelled",
            }
        )
    if body["withdraw_plan_id"]:
        changes.append(
            {
                "kind": "plan",
                "id": body["withdraw_plan_id"],
                "state": "withdrawn",
                "restored_plan_id": body["restore_plan_id"],
            }
        )
    changes.extend(
        {"kind": "stage_setup", "id": identity, "state": "withdrawn"}
        for identity in body["stage_event_ids"]
    )
    return changes


def finalize(s, ctx, command, prepared, receipt):
    s.add(
        PlanningWithdrawal(
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            product_id=receipt.product_id,
            project_id=prepared.project.id,
            run_id=receipt.subject_id,
            actor_id=ctx.actor_id,
            command_id=command.command_id,
            receipt_id=receipt.id,
            confirmation_id=receipt.confirmation_id,
            body=prepared.body,
            changes=receipt.result["npi_changes"],
        )
    )
