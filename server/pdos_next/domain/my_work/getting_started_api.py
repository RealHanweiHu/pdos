"""Authenticated self-service onboarding guide (D90, P230); no AI tool or business command."""

from sqlalchemy.exc import OperationalError

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.my_work.getting_started import OnboardingAction, read, read_hints, save
from pdos_next.errors import DomainError


def register_routes(app, engine, auth_dependency):
    def perform(ctx, action, *, writing=False):
        try:
            with tenant_session(
                engine, ctx.tenant_id, actor_id=ctx.actor_id,
                requester_id=ctx.requester_id, read_snapshot=not writing,
            ) as session:
                return action(session)
        except OperationalError:
            raise DomainError("SOURCE_UNAVAILABLE", "起步指引暂不可用，请重新读取。", 503) from None

    @app.get("/v1/personal/getting-started")
    def getting_started(ctx: Context = auth_dependency):
        return perform(ctx, lambda session: read(session, ctx))

    @app.get("/v1/personal/getting-started/hints")
    def getting_started_hints(ctx: Context = auth_dependency):
        return perform(ctx, lambda session: read_hints(session, ctx))

    @app.post("/v1/personal/getting-started")
    def getting_started_save(data: OnboardingAction, ctx: Context = auth_dependency):
        return perform(ctx, lambda session: save(session, ctx, data), writing=True)
