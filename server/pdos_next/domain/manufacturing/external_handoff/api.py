"""Project-scoped handoff reads; business writes use the common Command path."""

from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Request

from pdos_next.core.contracts import Command
from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.manufacturing.baseline.api import _query


def register_routes(app: FastAPI, engine, auth_dependency):
    def session(ctx, *, reading=False):
        return tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=reading,
        )

    @app.get("/v1/categories/{category_id}/products/{product_id}/external-handoffs")
    def handoff_history(
        request: Request,
        product_id: UUID,
        project_id: UUID,
        history_cursor: str | None = None,
        operation: Literal["integration.handoff.authorize", "customer.sample.send"] = (
            "integration.handoff.authorize"
        ),
        ctx: Context = auth_dependency,
    ):
        from .service import list_handoffs

        _query(request, {"project_id", "history_cursor", "operation"})
        with session(ctx, reading=True) as s:
            return list_handoffs(
                s, ctx, product_id, project_id=project_id, history_cursor=history_cursor,
                operation=operation,
            )

    @app.get("/v1/categories/{category_id}/products/{product_id}/external-handoffs/{handoff_id}")
    def handoff_detail(
        request: Request,
        product_id: UUID,
        handoff_id: UUID,
        ctx: Context = auth_dependency,
    ):
        from .service import get_handoff

        _query(request, set())
        with session(ctx, reading=True) as s:
            return get_handoff(s, ctx, product_id, handoff_id)[1]

    @app.get(
        "/v1/categories/{category_id}/products/{product_id}/external-handoffs/{handoff_id}/receipts"
    )
    def handoff_receipts(
        request: Request,
        product_id: UUID,
        handoff_id: UUID,
        before_sequence: int | None = None,
        ctx: Context = auth_dependency,
    ):
        from .service import list_receipts

        _query(request, {"before_sequence"})
        with session(ctx, reading=True) as s:
            return list_receipts(s, ctx, product_id, handoff_id, before_sequence=before_sequence)

    @app.post("/v1/categories/{category_id}/products/{product_id}/external-handoff/inputs")
    def handoff_inputs(
        request: Request,
        product_id: UUID,
        data: Command,
        ctx: Context = auth_dependency,
    ):
        from .service import inputs

        _query(request, set())
        with session(ctx) as s:
            return inputs(s, ctx, product_id, data)
