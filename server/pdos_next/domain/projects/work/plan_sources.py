"""Use a checked plan task as native provenance for its execution facts."""

from uuid import UUID

from sqlalchemy import or_, select

from pdos_next.core.request_proof import request_proof
from pdos_next.core.service import source_for
from pdos_next.domain.categories.preproject.baseline import validate_sources
from pdos_next.domain.categories.preproject.schemas import Reference
from pdos_next.domain.projects.models import PlanProposal, PlanRevision, ProjectTask

from .rules import require


def require_new_execution(s, ctx, project, plan, fixed):
    from .models import WorkTaskCurrent, WorkTaskVersion

    batch = s.info.get("npi_activation_definitions")
    if (
        batch is not None
        and batch["transaction"] is s.get_transaction()
        and batch["scope"] == (ctx.tenant_id, ctx.actor_id, ctx.requester_id, project.product_id)
        and batch["plan_id"] == str(plan.id)
        and project.product_id in request_proof(s).scope_locks
        and fixed.id in batch.get("uncreated_tasks", ())
    ):
        # The batch read this exact absence under the held model gate. Reserve
        # it once. The existing SQL uniqueness and active-identity guards still
        # validate every stored fact at commit, including hidden source rows.
        batch["uncreated_tasks"].remove(fixed.id)
        return
    existing = s.scalar(
        select(WorkTaskVersion.id).where(
            WorkTaskVersion.tenant_id == ctx.tenant_id,
            WorkTaskVersion.project_id == project.id,
            WorkTaskVersion.revision == 1,
            WorkTaskVersion.source_basis["npi_plan_task"]["plan_id"].as_string() == str(plan.id),
            WorkTaskVersion.source_basis["npi_plan_task"]["key"].as_string() == fixed.key,
        ).limit(1)
    )
    require(existing is None, "该计划事项已有执行任务，请继续办理原任务。", "VERSION_CONFLICT")
    active_current = (
        select(WorkTaskCurrent.version_id).where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id == project.id,
            WorkTaskCurrent.state != "cancelled",
        ).cte("active_work_current").prefix_with("MATERIALIZED")
    )
    active = s.scalar(
        select(WorkTaskVersion.id)
        .join(active_current, active_current.c.version_id == WorkTaskVersion.id)
        .where(
            WorkTaskVersion.tenant_id == ctx.tenant_id,
            WorkTaskVersion.project_id == project.id,
            WorkTaskVersion.state != "cancelled",
            or_(
                WorkTaskVersion.source_basis["npi_plan_task"]["key"].as_string() == fixed.key,
                WorkTaskVersion.source_basis["merge_sources"].contains([
                    {"source_basis": {"npi_plan_task": {"key": fixed.key}}},
                ]),
            ),
        ).limit(1)
    )
    require(active is None, "此工作仍有在途执行任务，请维护原任务。", "VERSION_CONFLICT")


def _active_batch(s, ctx, pid):
    batch = s.info.get("npi_activation_definitions")
    if (
        batch is not None
        and batch["transaction"] is s.get_transaction()
        and batch["scope"] == (ctx.tenant_id, ctx.actor_id, ctx.requester_id, pid)
        and pid in request_proof(s).scope_locks
        and s.get_nested_transaction() is None
    ):
        return batch
    return None


def resolve(s, ctx, pid, project_id, task):
    task_id = UUID(str(task["id"]))
    batch = _active_batch(s, ctx, pid)
    row = batch.get("plan_tasks", {}).get(task_id) if batch else None
    if row is not None and batch.get("plan") and row.plan_id == batch["plan"].id:
        plan = batch["plan"]
        proposal = batch.get("proposal")
    else:
        row = s.get(ProjectTask, task_id)
        plan = s.get(PlanRevision, row.plan_id) if row else None
        proposal = s.get(PlanProposal, plan.proposal_id) if plan else None
    checked = (proposal.input_snapshot.get("npi") or {}).get("checked") if proposal else None
    require(
        checked
        and row.tenant_id == ctx.tenant_id
        and row.product_id == pid
        and str(row.project_id) == str(project_id)
        and plan.revision == task["revision"]
        and row.forecast.get("role")
        and row.forecast.get("sources"),
        "需要当前项目中通过框架检查的固定计划任务。",
        "SOURCE_UNAVAILABLE",
    )
    return {
        "project_id": str(row.project_id),
        "task": task,
        "plan_id": str(plan.id),
        "key": row.key,
        "framework": checked["framework"],
        "sources": row.forecast["sources"],
    }


def sources_current(s, ctx, pid, basis):
    from pdos_next.core.service import digest
    from pdos_next.domain.categories.products.definitions import definition_view
    from pdos_next.domain.categories.products.models import DefinitionRevision

    actual = resolve(s, ctx, pid, basis["project_id"], basis["task"])
    require(basis == actual, "固定计划来源已变化。", "SOURCE_STALE")
    batch = _active_batch(s, ctx, pid)
    proof = request_proof(s) if batch is not None else None
    source_key = (pid, proof.source_epoch, digest(basis["sources"])) if batch is not None else None
    if batch is not None and source_key in batch.get("validated_sources", ()):
        return
    refs, definitions = [], []
    for source in basis["sources"]:
        kind, identity, revision = source["kind"], UUID(source["id"]), source["revision"]
        if kind == "artifact":
            source_for(s, ctx, pid, identity, revision)
        elif kind in {"category_knowledge", "parameter", "test_template"}:
            refs.append(
                Reference(
                    type="knowledge" if kind == "category_knowledge" else "parameter",
                    id=identity,
                    version=revision,
                )
            )
        elif kind == "definition":
            definition = s.get(DefinitionRevision, identity)
            require(
                definition and definition.product_id == pid and definition.revision == revision,
                "任务引用的固定型号定义不可读。",
                "SOURCE_UNAVAILABLE",
            )
            definitions.append(definition_view(s, ctx, definition))
    validate_sources(s, ctx, None, extra_refs=refs)
    for item in definitions:
        validate_sources(s, ctx, item)
    if batch is not None:
        batch.setdefault("validated_sources", set()).add(source_key)
