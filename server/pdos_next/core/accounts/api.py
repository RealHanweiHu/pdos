"""Sign-in, cloud self-registration, and account routes (D214 / P78 / P227).

Session tokens go to the web BFF only, never to page code.
"""

from typing import Literal
from uuid import UUID

from fastapi import Header
from pydantic import Field

from pdos_next.core.database import tenant_session
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import Context
from pdos_next.errors import DomainError

from . import management, sign_in

InviteRole = Literal["member_read", "member_write", "product_manager"]


class SignInInput(StrictModel):
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class InvitationInput(StrictModel):
    token: str = Field(min_length=1, max_length=128)


class InvitationAccept(InvitationInput):
    password: str = Field(min_length=1, max_length=128)


class WorkspaceRegisterInput(StrictModel):
    display_name: str = Field(min_length=1, max_length=160)
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    workspace_name: str | None = Field(default=None, max_length=160)


class WorkspaceInviteRegisterInput(StrictModel):
    token: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=160)
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class AccountCreate(StrictModel):
    display_name: str = Field(min_length=1, max_length=160)
    login_name: str = Field(min_length=1, max_length=64)
    category_ids: list[UUID] = Field(default_factory=list, max_length=50)
    role: InviteRole = "member_write"
    provision_default_budget: bool = True


class WorkspaceInviteCreate(StrictModel):
    label: str = Field(min_length=1, max_length=120)
    role: InviteRole = "member_write"
    category_ids: list[UUID] = Field(default_factory=list, max_length=50)
    max_uses: int = Field(default=10, ge=1, le=200)
    expires_in_hours: int = Field(default=72, ge=1, le=168)


class AdministratorChange(StrictModel):
    administrator: bool


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise DomainError("UNAUTHENTICATED", "需要有效会话。", 401)
    return authorization[7:]


def register_routes(app, engine, auth_engine, auth_dependency):
    def scope(ctx: Context):
        return tenant_session(
            engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id
        )

    @app.get("/v1/auth/registration-config")
    def auth_registration_config():
        return sign_in.registration_config()

    @app.post("/v1/auth/sign-in")
    def auth_sign_in(
        data: SignInInput,
        x_pdos_client_address: str | None = Header(default=None, max_length=200),
    ):
        return sign_in.sign_in(auth_engine, data.login_name, data.password, x_pdos_client_address)

    @app.post("/v1/auth/sign-out")
    def auth_sign_out(authorization: str | None = Header(default=None)):
        # Ending one's own session never needs more than the token itself.
        ended = sign_in.end_session(auth_engine, _bearer(authorization))
        return {"status": "signed_out" if ended else "already_ended"}

    @app.post("/v1/auth/register", status_code=201)
    def auth_register(
        data: WorkspaceRegisterInput,
        x_pdos_client_address: str | None = Header(default=None, max_length=200),
    ):
        return sign_in.register_workspace(
            auth_engine,
            data.display_name,
            data.login_name,
            data.password,
            data.workspace_name,
            x_pdos_client_address,
            engine=engine,
        )

    @app.post("/v1/auth/invitations/inspect")
    def auth_invitation_inspect(data: InvitationInput):
        return sign_in.inspect_invitation(auth_engine, data.token)

    @app.post("/v1/auth/invitations/accept")
    def auth_invitation_accept(data: InvitationAccept):
        return sign_in.accept_invitation(auth_engine, data.token, data.password)

    @app.post("/v1/auth/workspace-invites/inspect")
    def auth_workspace_invite_inspect(data: InvitationInput):
        return sign_in.inspect_workspace_invite(auth_engine, data.token)

    @app.post("/v1/auth/workspace-invites/register", status_code=201)
    def auth_workspace_invite_register(
        data: WorkspaceInviteRegisterInput,
        x_pdos_client_address: str | None = Header(default=None, max_length=200),
    ):
        return sign_in.register_with_workspace_invite(
            auth_engine,
            data.token,
            data.display_name,
            data.login_name,
            data.password,
            x_pdos_client_address,
        )

    @app.get("/v1/accounts")
    def accounts(ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return {
                "items": management.listing(s, ctx),
                "grantable_categories": management.grantable_categories(s, ctx),
                "workspace_invites": management.list_workspace_invites(s, ctx),
                "default_budget": dict(sign_in.DEFAULT_ONBOARDING_BUDGET),
            }

    @app.post("/v1/accounts", status_code=201)
    def account_create(data: AccountCreate, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.create_account(
                s,
                ctx,
                data.display_name,
                data.login_name,
                category_ids=data.category_ids,
                role=data.role,
                provision_default_budget=data.provision_default_budget,
            )

    @app.post("/v1/accounts/workspace-invites", status_code=201)
    def account_workspace_invite_create(
        data: WorkspaceInviteCreate, ctx: Context = auth_dependency
    ):
        with scope(ctx) as s:
            return management.create_workspace_invite(
                s,
                ctx,
                label=data.label,
                role=data.role,
                category_ids=data.category_ids,
                max_uses=data.max_uses,
                expires_in_hours=data.expires_in_hours,
            )

    @app.post("/v1/accounts/workspace-invites/{invite_id}/revoke")
    def account_workspace_invite_revoke(invite_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.revoke_workspace_invite(s, ctx, invite_id)

    @app.post("/v1/accounts/{principal_id}/invitation")
    def account_invitation(principal_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.reissue_invitation(s, ctx, principal_id)

    @app.post("/v1/accounts/{principal_id}/password-reset")
    def account_password_reset(principal_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.reset_password(s, ctx, principal_id)

    @app.post("/v1/accounts/{principal_id}/deactivate")
    def account_deactivate(principal_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.deactivate(s, ctx, principal_id)

    @app.post("/v1/accounts/{principal_id}/reactivate")
    def account_reactivate(principal_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.reactivate(s, ctx, principal_id)

    @app.post("/v1/accounts/{principal_id}/sessions/revoke")
    def account_sessions_revoke(principal_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as s:
            return management.revoke_sessions(s, ctx, principal_id)

    @app.post("/v1/accounts/{principal_id}/administrator")
    def account_administrator(
        principal_id: UUID, data: AdministratorChange, ctx: Context = auth_dependency
    ):
        with scope(ctx) as s:
            return management.set_administrator(s, ctx, principal_id, data.administrator)
