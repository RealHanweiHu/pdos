"""Professional project roles for daily writes on shared product and build records (P277)."""

from sqlalchemy import or_, select

from pdos_next.core.models import Grant, Principal, now
from pdos_next.domain.projects.models import Project

from .models import MemberRole, ProjectMember

ENGINEERING = frozenset(
    {"engineering", "industrial_design", "mechanical", "electronics", "software", "battery_safety"}
)
BUILD = ENGINEERING | {"process_factory", "manufacturing", "test_engineering"}
SUPPLY = frozenset({"procurement_supply", "process_factory", "manufacturing"})
COST = SUPPLY | {"product_manager", "finance", "cost"}


def role_rows(s, ctx, product_id, project_ids=None):
    """Read the caller's current roles with a current writable grant in this product."""
    if ctx.actor_id != ctx.requester_id or ctx.run_id or ctx.agent_run_id:
        return []
    query = (
        select(Project.id, MemberRole.role_key)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .join(MemberRole, MemberRole.member_id == ProjectMember.id)
        .join(Principal, Principal.id == ProjectMember.principal_id)
        .join(
            Grant, (Grant.principal_id == Principal.id) & (Grant.category_id == Project.category_id)
        )
        .where(
            Project.tenant_id == ctx.tenant_id,
            Project.status == "active",
            ProjectMember.tenant_id == ctx.tenant_id,
            MemberRole.tenant_id == ctx.tenant_id,
            Grant.tenant_id == ctx.tenant_id,
            Principal.id == ctx.actor_id,
            Principal.kind == "human",
            Principal.active,
            ProjectMember.left_at.is_(None),
            Grant.can_write,
            or_(Grant.expires_at.is_(None), Grant.expires_at > now()),
        )
    )
    if product_id is not None:
        query = query.where(
            Project.product_id == product_id, Project.category_id == ctx.category_id
        )
    if project_ids is not None:
        query = query.where(Project.id.in_(project_ids))
    return s.execute(query).all()


def allowed(s, ctx, product_id, project_id, roles):
    return any(
        role in roles
        for _, role in role_rows(s, ctx, product_id, [project_id] if project_id else None)
    )


def by_project(s, ctx, project_ids, product_id=None):
    result = {}
    if project_ids:
        for project_id, role in role_rows(s, ctx, product_id, project_ids):
            result.setdefault(project_id, set()).add(role)
    return result
