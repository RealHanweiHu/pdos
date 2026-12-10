"""Project-scoped work reads and inputs; writes use the shared Command endpoint."""

from uuid import UUID

from fastapi import Request

from pdos_next.core.contracts import Command
from pdos_next.core.database import category_transaction, tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.manufacturing.baseline.api import _query

from . import relief


def register_routes(app, engine, auth_dependency):
    def session(ctx, *, reading=False):
        return tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=reading,
        )

    @app.get("/v1/categories/{category_id}/products/{product_id}/project-work")
    def project_work(
        request: Request, product_id: UUID, project_id: UUID, ctx: Context = auth_dependency
    ):
        from .service import workspace

        _query(request, {"project_id"})
        with session(ctx, reading=True) as s:
            return workspace(s, ctx, product_id, project_id)

    @app.post("/v1/categories/{category_id}/products/{product_id}/project-work/inputs")
    def project_work_inputs(
        request: Request, product_id: UUID, data: Command, ctx: Context = auth_dependency
    ):
        from .service import inputs

        _query(request, set())
        with session(ctx) as s:
            return inputs(s, ctx, product_id, data)

    @app.get("/v1/categories/{category_id}/products/{product_id}/project-work/status-cadence")
    def status_cadence(
        request: Request, product_id: UUID, project_id: UUID, ctx: Context = auth_dependency
    ):
        """P34-6/P65: the cadence timing and "项目周报缺失", for anyone who sees the project."""
        from .status_cadence import cadence_view

        _query(request, {"project_id"})
        with session(ctx, reading=True) as s:
            return cadence_view(s, ctx, product_id, project_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/project-work/status-draft")
    def status_draft(
        request: Request,
        product_id: UUID,
        project_id: UUID,
        timezone: str | None = None,
        ctx: Context = auth_dependency,
    ):
        """D812 / P239: a status update drafted by rules from the period's recorded facts.

        ``timezone`` is the reader's own zone, so the dates in the text match their pages.
        """
        from .status_draft import read

        _query(request, {"project_id", "timezone"})
        with session(ctx, reading=True) as s:
            return read(s, ctx, product_id, project_id, timezone)

    @app.get("/v1/categories/{category_id}/products/{product_id}/project-work/templates")
    def work_templates(
        request: Request, product_id: UUID, project_id: UUID, ctx: Context = auth_dependency
    ):
        from .owner import project
        from .templates import catalog

        _query(request, {"project_id"})
        with session(ctx, reading=True) as s:
            project(s, ctx, product_id, project_id)
            return {**catalog(), "reference_only": True, "retired_for_creation": True}

    # P251 items 7 and 9 (D821): a named person's own small facts, never 小Pai's.
    @app.post(
        "/v1/categories/{category_id}/products/{product_id}/project-work/objections",
        status_code=201,
    )
    def object_to_change(
        request: Request,
        product_id: UUID,
        project_id: UUID,
        data: relief.ObjectionIn,
        ctx: Context = auth_dependency,
    ):
        """The executor objects to the project owner's direct change of their started task."""
        _query(request, {"project_id"})
        return category_transaction(
            engine, ctx, lambda s: relief.object_to_change(s, ctx, product_id, project_id, data)
        )

    @app.post(
        "/v1/categories/{category_id}/products/{product_id}/project-work/objections/"
        "{objection_id}/keep",
        status_code=201,
    )
    def keep_change(
        request: Request,
        product_id: UUID,
        project_id: UUID,
        objection_id: UUID,
        data: relief.KeepIn,
        ctx: Context = auth_dependency,
    ):
        """The project owner keeps the change and says why."""
        _query(request, {"project_id"})
        return category_transaction(
            engine,
            ctx,
            lambda s: relief.keep_change(s, ctx, product_id, project_id, objection_id, data),
        )

    @app.post("/v1/categories/{category_id}/products/{product_id}/project-work/status-delegate")
    def status_delegate(
        request: Request,
        product_id: UUID,
        project_id: UUID,
        data: relief.DelegateIn,
        ctx: Context = auth_dependency,
    ):
        """The project owner names (or clears) the member who may publish the weekly report."""
        _query(request, {"project_id"})
        return category_transaction(
            engine, ctx, lambda s: relief.set_delegate(s, ctx, product_id, project_id, data)
        )
