"""Project overview, manager cockpit and concept-stage tracking routes."""

from uuid import UUID

from pdos_next.core.database import category_transaction, tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.projects import tracking

from .overview import overview
from .portfolio import cockpit


def register_routes(app, engine, auth_dependency):
    @app.get("/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/overview")
    def project_overview(product_id: UUID, project_id: UUID, ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return overview(s, ctx, product_id, project_id)

    tracking_path = (
        "/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/tracking"
    )

    @app.get(tracking_path)
    def project_issues(product_id: UUID, project_id: UUID, ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return tracking.issues(s, ctx, product_id, project_id)

    @app.get(
        "/v1/categories/{category_id}/products/{product_id}/projects/{project_id}/tooling-progress"
    )
    def project_tooling_progress(
        product_id: UUID, project_id: UUID, ctx: Context = auth_dependency
    ):
        # D806 B3 / P232: read-only composition of tasks, tool trials and external waits.
        from pdos_next.domain.projects import tooling_progress

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return tooling_progress.read(s, ctx, product_id, project_id)

    @app.post(tracking_path, status_code=201)
    def record_tracking(
        product_id: UUID,
        project_id: UUID,
        data: tracking.TrackingInput,
        ctx: Context = auth_dependency,
    ):
        return category_transaction(
            engine, ctx, lambda s: tracking.record(s, ctx, product_id, project_id, data)
        )

    @app.get("/v1/personal/project-cockpit/weekly")
    def project_cockpit_weekly(timezone: str | None = None, ctx: Context = auth_dependency):
        """D812 / P240: the cockpit's rows as one page for the week, with plain text."""
        from .weekly import brief

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            read_snapshot=True,
        ) as s:
            return brief(s, ctx, timezone)

    @app.get("/v1/personal/project-cockpit")
    def project_cockpit(ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            read_snapshot=True,
        ) as s:
            return cockpit(s, ctx)
