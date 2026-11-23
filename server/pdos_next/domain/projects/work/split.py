"""A checked replacement plan precedes the explicit retirement of split work."""

from uuid import UUID

from pdos_next.domain.projects.models import ProjectTask

from . import owner
from .rules import require


def validate(s, ctx, project, before, payload):
    if payload.action != "split":
        return
    require(project.current_plan_id is not None and project.framework_id is not None,
            "先核对并采用包含接续工作的框架计划。", "MISSING_REQUIRED_EVIDENCE", 422)
    covered = set()
    for ref in sorted(payload.split_into, key=lambda value: str(value.id)):
        row, snapshot, _ = owner.task(s, ctx, project.product_id, ref.id,
                                     revision=ref.revision, lock=True)
        require(row.project_id == project.id and snapshot.state != "cancelled",
                "拆分接续任务须为本项目的有效工作。", "FORBIDDEN_SCOPE", 403)
        basis = row.source_basis.get("npi_plan_task")
        planned = s.get(ProjectTask, UUID(basis["task"]["id"])) if basis else None
        require(planned is not None and planned.plan_id == project.current_plan_id,
                "接续任务须来自当前已检查的新计划。", "VERSION_CONFLICT")
        owner.sources_current(s, ctx, project.product_id, row.source_basis)
        if ctx.agent_run_id:
            from pdos_next.domain.projects.npi.automatic import require_own_unaccepted

            require_own_unaccepted(s, ctx, project, row)
        covered.update(item.key for item in snapshot.outcomes if item.required)
    require({item.key for item in before.outcomes if item.required} <= covered,
            "拆分接续任务须覆盖原任务全部必需成果。", "MISSING_REQUIRED_EVIDENCE", 422)
