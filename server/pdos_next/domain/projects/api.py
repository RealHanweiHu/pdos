"""Scoped, read-only comparison of actual stored plan candidates."""

from uuid import UUID

from sqlalchemy import select

from pdos_next.core.database import category_transaction, tenant_session
from pdos_next.core.models import Category, Grant
from pdos_next.core.service import Context, require_access
from pdos_next.errors import DomainError

from .models import PlanProposal, PlanRevision
from .npi.continuation import Retry
from .npi.rules import ProjectType
from .resources import analyze, catalog, compare
from .service import _project


def register_routes(app, engine, auth_dependency):
    @app.get("/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/specification")
    def project_specification(product_id: UUID, project_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.categories.products.freeze import readable_material

        with tenant_session(
            engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id,
            category_id=ctx.category_id, read_snapshot=True,
        ) as s:
            product = require_access(s, ctx, product_id)
            project, _, value = readable_material(s, ctx, product_id, project_id)
            return {**value, "project_id": str(project.id), "product_revision": product.revision}

    @app.get("/v1/categories/{category_id}/npi-frameworks/{project_type}/settings")
    def npi_framework_settings(project_type: ProjectType, ctx: Context = auth_dependency):
        from pdos_next.core.category_scope import category_scope

        from .npi import catalog as framework_catalog
        from .npi.recommend import recommend as framework_recommend
        from .npi.rules import BUILTIN_ATTRIBUTES
        from .npi.starter import presets as framework_presets
        from .npi.starter import starter as framework_starter
        from .team.roles import _administrator
        from .team.roles import current as current_roles

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            category = category_scope(s, ctx)
            return {
                "category_revision": category.revision,
                "can_manage": _administrator(s, ctx)
                and bool(
                    s.scalar(
                        select(Grant.can_write).where(
                            Grant.tenant_id == ctx.tenant_id,
                            Grant.category_id == ctx.category_id,
                            Grant.principal_id == ctx.requester_id,
                        )
                    )
                ),
                "items": (items := framework_catalog.history(s, ctx, project_type)),
                # P137 / P152: offer category presets and visual role/attribute catalog.
                "starter": None if items else framework_starter(project_type),
                "presets": framework_presets(project_type),
                # P254: the preset this category's own name and purpose point to.
                "recommended": framework_recommend(
                    category.name,
                    s.scalar(
                        select(Category.purpose).where(
                            Category.tenant_id == ctx.tenant_id, Category.id == ctx.category_id
                        )
                    ),
                ),
                "builtin_attributes": [
                    {"key": key, "name": label, "affects_full_path": full}
                    for key, label, full in BUILTIN_ATTRIBUTES
                ],
                "roles": [r for r in current_roles(s, ctx.tenant_id)["roles"] if r["active"]],
            }

    @app.get("/v1/categories/{category_id}/npi-frameworks/{project_type}")
    def npi_framework_history(
        project_type: ProjectType,
        before_revision: int | None = None,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.core.category_scope import category_scope

        from .npi import catalog as framework_catalog

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            category_scope(s, ctx)
            return framework_catalog.history(s, ctx, project_type, before_revision)

    @app.get("/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/npi")
    def project_npi(product_id: UUID, project_id: UUID, ctx: Context = auth_dependency):
        from .npi.planning import read

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            require_access(s, ctx, product_id)
            project, link, _ = _project(s, ctx, product_id, project_id)
            return read(s, ctx, project, link)

    @app.post("/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/npi/retry")
    def retry_project_npi(
        product_id: UUID,
        project_id: UUID,
        data: Retry,
        ctx: Context = auth_dependency,
    ):
        from .npi.continuation import retry

        return category_transaction(
            engine, ctx, lambda s: retry(s, ctx, product_id, project_id, data)
        )

    @app.get(
        "/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/plan-comparison"
    )
    def planning_comparison(
        product_id: UUID,
        project_id: UUID,
        proposal_id: UUID | None = None,
        ctx: Context = auth_dependency,
    ):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            require_access(s, ctx, product_id)
            project, _, _ = _project(s, ctx, product_id, project_id)
            current = (
                s.get(PlanRevision, project.current_plan_id) if project.current_plan_id else None
            )
            proposal = (
                s.get(PlanProposal, proposal_id or (current.proposal_id if current else None))
                if proposal_id or current
                else None
            )
            if proposal_id and (
                proposal is None
                or proposal.project_id != project.id
                or proposal.product_id != product_id
                or proposal.tenant_id != ctx.tenant_id
            ):
                raise DomainError("FORBIDDEN_SCOPE", "计划候选不在当前项目范围。", 403)
            from pdos_next.domain.projects.governance.service import promise_facts

            from .models import ProjectTask

            promises = promise_facts(s, ctx, product_id, project_id)
            for promise in promises:
                original_task = (
                    s.get(ProjectTask, UUID(promise["plan_task"]["id"]))
                    if promise["plan_task"]
                    else None
                )
                predicted = (
                    next(
                        (
                            t
                            for t in proposal.forecast["tasks"]
                            if original_task and t["key"] == original_task.key
                        ),
                        None,
                    )
                    if proposal
                    else None
                )
                promise["forecast"] = predicted["latest_finish"] if predicted else None
                promise["task_title"] = original_task.title if original_task else "未关联计划任务"
                from .resources import instant

                promise["impact"] = (
                    "unknown"
                    if not promise["forecast"] or not promise["promised_at"]
                    else "later"
                    if instant(promise["forecast"]) > instant(promise["promised_at"])
                    else "within"
                )
            return {
                "commitments": promises,
                "project_id": str(project.id),
                "project_revision": project.revision,
                "catalog": catalog(s, ctx, product_id, project_id),
                "current_plan": {
                    "id": str(current.id),
                    "revision": current.revision,
                    "forecast": current.forecast,
                }
                if current
                else None,
                "proposal_id": str(proposal.id) if proposal else None,
                "comparison": compare(current.forecast if current else None, proposal.forecast)
                if proposal
                else [],
                "resources": analyze(
                    s, ctx, product_id, project, proposal.forecast, proposal.resource_demands
                )
                if proposal
                else None,
                "role_capacity": _role_capacity(s, ctx),
            }

    @app.get("/v1/categories/{category_id}/role-capacity")
    def category_role_capacity_view(ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return _role_capacity(s, ctx)


def _role_capacity(s, ctx):
    from .team.capacity import category_role_capacity

    return category_role_capacity(s, ctx)
