"""Human-owned budget controls preserve the wallet's immutable limits and settlement ledger.

A current tenant administrator configures either their own budget or, with
``member_id``, the budget of one active human member (P47 item 5). Runs keep
binding the requester's own current budget; settlement is unchanged.
"""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator
from sqlalchemy import and_, func, or_, select, text

from pdos_next.agent.model_configuration.commands import CurrentAdministrator
from pdos_next.agent.model_configuration.ports import ManagementContext
from pdos_next.agent.session.models import TenantAdministrator, ValidationBudget
from pdos_next.core.models import Category, Grant, Principal, Receipt, RequestKey
from pdos_next.core.request_proof import command_inputs_once
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

MAX_INTEGER = 2_147_483_647


class Limits(StrictModel):
    limit_micro_usd: int = Field(ge=0, le=MAX_INTEGER)
    input_token_limit: int = Field(ge=1, le=MAX_INTEGER)
    output_token_limit: int = Field(ge=1, le=MAX_INTEGER)
    call_limit: int = Field(ge=1, le=MAX_INTEGER)


class ConfigureBudget(StrictModel):
    action: Literal["allocate", "stop"]
    expected_active_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    limits: Limits | None = None
    member_id: UUID | None = None
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)

    @model_validator(mode="after")
    def shape(self):
        if (self.action == "allocate") != (self.limits is not None):
            raise ValueError("Only allocation carries a new set of limits")
        return self


class BudgetPage(StrictModel):
    page_size: int = Field(default=20, ge=1, le=200)
    cursor: UUID | None = None
    member_id: UUID | None = None


class MemberPage(StrictModel):
    page_size: int = Field(default=50, ge=1, le=200)
    cursor: UUID | None = None


@dataclass
class Plan:
    active: list
    review: dict
    confirmation_id: UUID | None = None


def owned(ctx, owner=None):
    return (
        ValidationBudget.tenant_id == ctx.tenant_id,
        ValidationBudget.requester_id == (owner or ctx.requester_id),
    )


def is_admin(session, ctx):
    return bool(
        session.scalar(
            select(TenantAdministrator.id).where(
                TenantAdministrator.tenant_id == ctx.tenant_id,
                TenantAdministrator.principal_id == ctx.actor_id,
                TenantAdministrator.active.is_(True),
            )
        )
    )


def owner_of(session, ctx, member_id):
    """The budget owner: oneself, or one active human member for a current administrator."""
    if member_id is None or member_id == ctx.requester_id:
        return ctx.requester_id
    member = session.get(Principal, member_id)
    if (
        member is None
        or member.tenant_id != ctx.tenant_id
        or member.kind != "human"
        or not member.active
    ):
        raise DomainError("NOT_FOUND", "这位成员不在当前租户或已停用。", 404)
    return member.id


def control_revision(session, ctx, owner=None):
    return (
        session.scalar(
            select(ValidationBudget.revision)
            .where(*owned(ctx, owner))
            .order_by(ValidationBudget.revision.desc())
            .limit(1)
        )
        or 0
    )


def watermark(rows, revision):
    from pdos_next.core.service import digest

    return digest(
        {
            "control_revision": revision,
            "active": sorted([[str(row.id), row.revision] for row in rows]),
        }
    )


def semantic(payload):
    # Own-budget requests keep the digest they had before member budgets existed.
    hidden = {"confirmation_token"} | ({"member_id"} if payload.member_id is None else set())
    return payload.model_dump(mode="json", exclude=hidden)


@command_inputs_once
def prepared(session, ctx, command, scope, payload):
    from pdos_next.core.service import digest

    if command.product_id is not None or command.source_read_set:
        raise DomainError("FORBIDDEN_SCOPE", "预算仅按本人当前租户办理。", 403)
    if not CurrentAdministrator(session, ctx).is_current_human_admin(
        ManagementContext(ctx.tenant_id, ctx.actor_id)
    ):
        raise DomainError("NAMED_DECISION_REQUIRED", "预算变更须当前租户管理员本人确认。", 403)
    owner = owner_of(session, ctx, payload.member_id)
    key = int(digest(["agent-budget-control", ctx.tenant_id, owner])[:16], 16)
    session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": key if key < 2**63 else key - 2**64}
    )
    rows = list(
        session.scalars(
            select(ValidationBudget)
            .where(
                *owned(ctx, owner),
                ValidationBudget.active.is_(True),
            )
            .order_by(ValidationBudget.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    revision = control_revision(session, ctx, owner)
    if watermark(rows, revision) != payload.expected_active_digest:
        raise DomainError("VERSION_CONFLICT", "当前活动预算已变化，请重新读取和预览。")
    if payload.action == "stop" and not rows:
        raise DomainError("VERSION_CONFLICT", "当前没有活动预算，无需重复停用。")
    return Plan(
        rows,
        {
            "action": payload.action,
            "control_revision": revision,
            "next_revision": revision + 1,
            "scope": "requester" if owner == ctx.requester_id else "member",
            "requester_id": str(owner),
            "assigned_by": str(ctx.actor_id),
            "expected_active_digest": payload.expected_active_digest,
            "limits": payload.limits.model_dump() if payload.limits else None,
            "retired_budgets": [
                {
                    "id": str(row.id),
                    "previous_revision": row.revision,
                    "next_revision": revision + 1,
                }
                for row in rows
            ],
            "existing_usage_preserved": True,
        },
    )


def validate(session, ctx, command, scope, payload):
    return prepared(session, ctx, command, scope, payload)


def preview_view(session, ctx, command, scope, payload):
    return prepared(session, ctx, command, scope, payload).review


def apply_validated(session, ctx, command, scope, payload, plan):
    receipt_id = uuid4()
    for row in plan.active:
        row.active, row.revision, row.receipt_id = False, plan.review["next_revision"], receipt_id
    if payload.action == "allocate":
        subject = ValidationBudget(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            requester_id=UUID(plan.review["requester_id"]),
            active=True,
            revision=plan.review["next_revision"],
            receipt_id=receipt_id,
            **payload.limits.model_dump(),
        )
    else:
        subject = max(plan.active, key=lambda row: (row.created_at, -row.id.int))
    subject.prepared_receipt_id = receipt_id
    subject.confirmation_id = plan.confirmation_id
    subject.status = "active" if subject.active else "stopped"
    subject.action_result = {
        **plan.review,
        "allocated_budget_id": str(subject.id) if payload.action == "allocate" else None,
    }
    return subject, "agent_budget", "private"


def view(row):
    return {
        "id": str(row.id),
        "revision": row.revision,
        "active": row.active,
        "development_unlimited": row.development_unlimited,
        "created_at": row.created_at.isoformat(),
        "receipt_id": str(row.receipt_id) if row.receipt_id else None,
        **{
            name: getattr(row, name)
            for name in (
                "limit_micro_usd",
                "input_token_limit",
                "output_token_limit",
                "call_limit",
                "calls",
                "held_micro_usd",
                "spent_micro_usd",
                "held_input_tokens",
                "used_input_tokens",
                "held_output_tokens",
                "used_output_tokens",
            )
        },
    }


USAGE_DAYS = 30
TRIGGER_LABELS = {
    "conversation": "对话",
    "page_action": "页面按钮",
    "event": "事件触发",
    "schedule": "定时",
    "automation_manual": "自动化（手动运行）",
    "automation_service": "自动化",
}


def usage(session, budget, *, now):
    """D914: what this budget was spent on — charged cost per local day and per trigger.

    Sums the charged cost of the model calls of runs that drew on this budget (the same
    amounts that make up `spent_micro_usd`); days are calendar days in the default work
    calendar zone. Read with the reader's own access, so it is offered for one's own budget.
    """
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from sqlalchemy import func

    from pdos_next.agent.session.models import AgentRun, AgentToolCall
    from pdos_next.domain.work_calendar.rules import DEFAULT_TIMEZONE

    zone = ZoneInfo(DEFAULT_TIMEZONE)
    today = now.astimezone(zone).date()
    first = today - timedelta(days=USAGE_DAYS - 1)
    local_day = func.date(func.timezone(DEFAULT_TIMEZONE, AgentToolCall.created_at))
    joined = (
        select()
        .select_from(AgentToolCall)
        .join(AgentRun, AgentRun.id == AgentToolCall.run_id)
        .where(
            AgentToolCall.tenant_id == budget.tenant_id,
            AgentRun.tenant_id == budget.tenant_id,
            AgentRun.validation_budget_id == budget.id,
        )
    )
    daily = {
        day: (cost or 0, calls)
        for day, cost, calls in session.execute(
            joined.add_columns(
                local_day, func.sum(AgentToolCall.cost_charged_micro_usd), func.count()
            )
            .where(local_day >= first)
            .group_by(local_day)
        )
    }
    by_trigger = session.execute(
        joined.add_columns(
            AgentRun.trigger,
            func.sum(AgentToolCall.cost_charged_micro_usd),
            func.count(func.distinct(AgentRun.id)),
        )
        .group_by(AgentRun.trigger)
        .order_by(func.sum(AgentToolCall.cost_charged_micro_usd).desc())
    )
    return {
        "available": True,
        "timezone": DEFAULT_TIMEZONE,
        "window_days": USAGE_DAYS,
        "days": [
            {
                "date": (first + timedelta(days=offset)).isoformat(),
                "micro_usd": int(daily.get(first + timedelta(days=offset), (0, 0))[0]),
                "calls": int(daily.get(first + timedelta(days=offset), (0, 0))[1]),
            }
            for offset in range(USAGE_DAYS)
        ],
        "by_trigger": [
            {
                "trigger": trigger,
                "label": TRIGGER_LABELS.get(trigger, trigger),
                "micro_usd": int(cost or 0),
                "runs": int(runs),
            }
            for trigger, cost, runs in by_trigger
        ],
    }


def reading(session, ctx, page):
    owner = ctx.requester_id
    if page.member_id is not None and page.member_id != ctx.requester_id:
        if not is_admin(session, ctx):
            raise DomainError("FORBIDDEN_SCOPE", "只有当前租户管理员可查看成员预算。", 403)
        owner = owner_of(session, ctx, page.member_id)
    active = list(
        session.scalars(
            select(ValidationBudget)
            .where(
                *owned(ctx, owner),
                ValidationBudget.active.is_(True),
            )
            .order_by(ValidationBudget.created_at.desc(), ValidationBudget.id)
        )
    )
    query = select(ValidationBudget).where(*owned(ctx, owner))
    if page.cursor:
        anchor = session.get(ValidationBudget, page.cursor)
        if not anchor or anchor.tenant_id != ctx.tenant_id or anchor.requester_id != owner:
            raise DomainError("VALIDATION_FAILED", "预算分页位置无效，请重新读取。", 422)
        query = query.where(
            or_(
                ValidationBudget.created_at < anchor.created_at,
                and_(
                    ValidationBudget.created_at == anchor.created_at,
                    ValidationBudget.id > anchor.id,
                ),
            )
        )
    rows = list(
        session.scalars(
            query.order_by(
                ValidationBudget.created_at.desc(),
                ValidationBudget.id,
            ).limit(page.page_size + 1)
        )
    )
    admin = is_admin(session, ctx)
    write = session.scalar(
        select(Grant.can_write).where(
            Grant.tenant_id == ctx.tenant_id,
            Grant.category_id == ctx.category_id,
            Grant.principal_id == ctx.actor_id,
        )
    )
    category = session.get(Category, ctx.category_id)
    revision = control_revision(session, ctx, owner)
    from .development_budget import current as development_budget

    return {
        "can_edit": bool(admin and write),
        "development_unlimited": development_budget(session, ctx),
        "category_revision": category.revision,
        "requester_id": str(owner),
        "member_id": str(owner) if owner != ctx.requester_id else None,
        "active_digest": watermark(active, revision),
        "control_revision": revision,
        "selected_budget_id": str(active[0].id) if active else None,
        "active_budgets": [view(row) for row in active],
        # D914: spending detail only for the reader's own budget; another person's runs
        # are not all readable here, so a partial sum would mislead.
        "usage": (
            usage(session, active[0], now=session.scalar(select(func.transaction_timestamp())))
            if active and owner == ctx.requester_id
            else {
                "available": False,
                "reason": "只显示你本人预算的用量明细。" if active else "还没有可用预算。",
            }
        ),
        "items": [view(row) for row in rows[: page.page_size]],
        "next_cursor": str(rows[page.page_size - 1].id) if len(rows) > page.page_size else None,
    }


def members(session, ctx, page):
    """Active human members of this tenant with their current budget, for administrators."""
    if not is_admin(session, ctx):
        raise DomainError("FORBIDDEN_SCOPE", "只有当前租户管理员可查看成员预算。", 403)
    query = select(Principal).where(
        Principal.tenant_id == ctx.tenant_id,
        Principal.kind == "human",
        Principal.active.is_(True),
    )
    if page.cursor:
        anchor = session.get(Principal, page.cursor)
        if not anchor or anchor.tenant_id != ctx.tenant_id:
            raise DomainError("VALIDATION_FAILED", "成员分页位置无效，请重新读取。", 422)
        query = query.where(
            or_(
                Principal.name > anchor.name,
                and_(Principal.name == anchor.name, Principal.id > anchor.id),
            )
        )
    people = list(
        session.scalars(query.order_by(Principal.name, Principal.id).limit(page.page_size + 1))
    )
    shown = people[: page.page_size]
    current = {}
    if shown:
        for row in session.scalars(
            select(ValidationBudget)
            .where(
                ValidationBudget.tenant_id == ctx.tenant_id,
                ValidationBudget.requester_id.in_([person.id for person in shown]),
                ValidationBudget.active.is_(True),
            )
            .order_by(ValidationBudget.created_at.desc(), ValidationBudget.id)
        ):
            current.setdefault(row.requester_id, row)
    return {
        "items": [
            {
                "principal_id": str(person.id),
                "name": person.name,
                "self": person.id == ctx.requester_id,
                "budget": view(current[person.id]) if person.id in current else None,
            }
            for person in shown
        ],
        "next_cursor": str(shown[-1].id) if len(people) > page.page_size else None,
    }


def recover(session, ctx, command):
    from pdos_next.core.service import command_digest, receipt_view

    if (
        command.operation != "ai.budget.configure"
        or command.product_id is not None
        or command.source_read_set
    ):
        raise DomainError("VALIDATION_FAILED", "这里只核对原预算请求。", 422)
    if command.category_id != ctx.category_id:
        raise DomainError("FORBIDDEN_SCOPE", "原请求与当前品类不一致。", 403)
    ConfigureBudget.model_validate(command.payload)
    key = session.scalar(
        select(RequestKey).where(
            RequestKey.tenant_id == ctx.tenant_id,
            RequestKey.actor_id == ctx.actor_id,
            RequestKey.key == command.idempotency_key,
        )
    )
    if key is None:
        return None
    if key.digest != command_digest(command):
        raise DomainError("DUPLICATE_INTENT_CONFLICT", "原预算请求编号已绑定不同内容。")
    row = session.get(Receipt, key.receipt_id)
    if row is None or row.operation != command.operation or row.category_id != ctx.category_id:
        raise DomainError("FORBIDDEN_SCOPE", "原预算回执不在当前可读范围。", 403)
    return receipt_view(row)
