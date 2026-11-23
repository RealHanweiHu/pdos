"""Server-owned eligibility for the six approved pre-baseline NPI operations."""

from sqlalchemy import select

from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.core.models import Principal
from pdos_next.domain.categories.preproject.access import fail
from pdos_next.domain.projects.governance.models import GovernanceEvent
from pdos_next.domain.projects.models import PlanProposal, PlanRevision
from pdos_next.domain.projects.work.models import WorkTaskVersion
from pdos_next.errors import DomainError

OPERATIONS = frozenset(
    {
        "work.task.create",
        "work.task.assign",
        "work.task.revise",
        "work.plan.apply",
        "work.stage.adopt",
        "work.stage.milestone.bind",
    }
)


def prebaseline(session, project):
    return bool(
        project
        and project.framework_id
        and not session.scalar(
            select(GovernanceEvent.id)
            .where(
                GovernanceEvent.tenant_id == project.tenant_id,
                GovernanceEvent.project_id == project.id,
                GovernanceEvent.operation == "work.baseline.approve",
            )
            .limit(1)
        )
    )


def needs_confirmation(message):
    fail("CONFIRMATION_REQUIRED", "npi_automatic_scope", message, allow_prepare_fallback=True)


def require_context(session, ctx, project, operation):
    """Core execution has already checked the actual model output and qualification."""
    if operation not in OPERATIONS or not prebaseline(session, project):
        needs_confirmation("本次操作超出基线前项目计划情形，请由负责人核对。")
    run = session.get(AgentRun, ctx.agent_run_id) if ctx.agent_run_id else None
    call = session.get(AgentToolCall, ctx.agent_call_id) if ctx.agent_call_id else None
    writer = session.get(Principal, ctx.actor_id)
    binding = call.execution_binding if call else {}
    if run and run.versions.get("work_followup_action") is not None:
        needs_confirmation("答复后的跟进办理保留本人一次确认。")
    if not (
        run
        and call
        and writer
        and writer.kind == "agent"
        and writer.active
        and run.tenant_id == project.tenant_id == ctx.tenant_id
        and run.category_id == project.category_id == ctx.category_id
        and run.product_id == project.product_id
        and run.project_id == project.id
        and run.requester_id == project.owner_id == ctx.requester_id
        and run.writer_id == ctx.actor_id
        and call.run_id == run.id
        and call.tenant_id == ctx.tenant_id
        and call.tool == operation
        and call.state == "started"
        and binding.get("operation") == operation
        and binding.get("skill", {}).get("key") == "work_management"
    ):
        raise DomainError(
            "FORBIDDEN_SCOPE", "自动计划写入须绑定实际项目、技能和注册工具调用。", 403
        )


def require_own_unaccepted(session, ctx, project, task):
    from pdos_next.domain.projects.work.changes import pending_reference

    if pending_reference(session, ctx.tenant_id, project.id, task.task_id, task.revision):
        needs_confirmation("此版任务正在具名变更核对中，请由负责人办理原请求。")
    if task.state not in {"proposed", "assigned"}:
        needs_confirmation("任务已经承接，请由承接人本人确认范围或日期变更。")
    created = session.scalar(
        select(WorkTaskVersion).where(
            WorkTaskVersion.tenant_id == project.tenant_id,
            WorkTaskVersion.project_id == project.id,
            WorkTaskVersion.task_id == task.task_id,
            WorkTaskVersion.revision == 1,
        )
    )
    from .origins import task_is_candidate

    if created is None or not (
        created.actor_id == ctx.actor_id or task_is_candidate(session, ctx, created, ctx.actor_id)
    ):
        needs_confirmation("小Pai只能直接维护自己建立且尚未承接的任务。")
    if task.actor_id != ctx.actor_id and not task_is_candidate(session, ctx, task, ctx.actor_id):
        needs_confirmation("该任务已由人维护，请由负责人核对本次候选。")


def execution_recipient(session, project):
    plan = session.get(PlanRevision, project.current_plan_id) if project.current_plan_id else None
    proposal = session.get(PlanProposal, plan.proposal_id) if plan else None
    return proposal.input_snapshot.get("execution_recipient_id") if proposal else None
