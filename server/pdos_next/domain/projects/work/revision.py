"""Named maintenance keeps the active framework's promised execution coverage."""

from sqlalchemy import select

from pdos_next.domain.projects.models import PlanRevision, ProjectTask
from pdos_next.errors import DomainError

from .models import WorkCommitmentCurrent, WorkCommitmentVersion
from .owner import current_task_query
from .rules import require


def validate_revision(s, ctx, project, before, after, *, removed_task_ids=(), source_basis=None):
    if ctx.agent_run_id:
        from pdos_next.domain.projects.npi.automatic import require_context

        require_context(s, ctx, project, "work.task.revise")
    else:
        require(not ctx.run_id, "任务维护须通过当前注册运行。", "FORBIDDEN_SCOPE", 403)
    require(
        ctx.requester_id == project.owner_id
        or (before.state in {"accepted", "in_progress"} and ctx.requester_id == before.assignee_id),
        "未承接任务由项目负责人维护，已承接任务由承接人确认。",
        "FORBIDDEN_SCOPE",
        403,
    )
    if after.state != "cancelled":
        promised = s.scalars(
            select(WorkCommitmentVersion)
            .join(
                WorkCommitmentCurrent, WorkCommitmentCurrent.version_id == WorkCommitmentVersion.id
            )
            .where(
                WorkCommitmentVersion.tenant_id == ctx.tenant_id,
                WorkCommitmentVersion.project_id == project.id,
                WorkCommitmentVersion.task_id == before.task_id,
            )
        )
        keys = {value.key for value in after.outcomes}
        require(
            all(set(value.outcome_keys) <= keys for value in promised),
            "现有个人承诺仍引用这些成果，请先由承诺人办理范围调整。",
            "VERSION_CONFLICT",
        )
    plan = s.get(PlanRevision, project.current_plan_id) if project.current_plan_id else None
    if plan is None or not project.framework_id:
        return
    planned = list(s.scalars(select(ProjectTask).where(ProjectTask.plan_id == plan.id)))
    current = list(s.scalars(current_task_query(ctx.tenant_id, project.id)))
    # A plan item without execution work remains an explicit predecessor. Once it
    # has execution work, only the retained non-cancelled work can cover it.
    instantiated = {
        row.source_basis["npi_plan_task"]["key"]
        for row in current
        if row.source_basis.get("npi_plan_task")
    }
    covered = {
        key
        for task in planned
        if task.key not in instantiated
        for key in task.forecast.get("outcome_keys", ())
    }
    mappings = {task.key: set(task.forecast.get("outcome_keys", ())) for task in planned}
    active_keys = set()
    for row in current:
        if row.task_id in removed_task_ids:
            continue
        body = after.model_dump(mode="json") if row.task_id == before.task_id else row.body
        if body["state"] != "cancelled":
            basis = (
                (source_basis or row.source_basis)
                if row.task_id == before.task_id
                else row.source_basis
            )
            bases = [basis, *(item["source_basis"] for item in basis.get("merge_sources", ()))]
            mapped = {
                key
                for item in bases
                if item.get("npi_plan_task")
                for key in mappings.get(item["npi_plan_task"]["key"], ())
            }
            active_keys.update(
                item["npi_plan_task"]["key"] for item in bases if item.get("npi_plan_task")
            )
            actual = {item["key"] for item in body["outcomes"] if item["required"]}
            actual.update(
                link["source_key"]
                for link in body.get("merged_outcome_links", ())
                if link["target_key"] in actual
            )
            covered.update(actual & mapped)
    required = {key for task in planned for key in task.forecast.get("outcome_keys", ())}
    missing = sorted(required - covered)
    if missing:
        raise DomainError(
            "MISSING_REQUIRED_EVIDENCE",
            "任务维护会造成当前计划成果缺口，请先确认覆盖这些成果的新计划。",
            422,
            detail={
                "framework_id": str(project.framework_id),
                "plan_id": str(plan.id),
                "issues": [{"code": "OUTCOME_UNCOVERED", "key": key} for key in missing],
            },
        )
    instantiated_here = {
        row.source_basis["npi_plan_task"]["key"]
        for row in current
        if row.source_basis.get("npi_plan_task", {}).get("plan_id") == str(plan.id)
    }
    missing_chain = sorted((instantiated_here & mappings.keys()) - active_keys)
    if missing_chain:
        raise DomainError(
            "MISSING_REQUIRED_EVIDENCE",
            "任务维护会中断已检查的阶段前置链，请先确认接续计划。",
            422,
            detail={
                "plan_id": str(plan.id),
                "issues": [
                    {"code": "PLAN_PREDECESSOR_UNCOVERED", "key": key} for key in missing_chain
                ],
            },
        )
