"""Actual provider agreements, skill qualification and MCP admission; no prompt authority."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from pdos_next.agent.session.models import (
    McpConnector,
    McpToolGrant,
    ProviderDataAgreement,
    TenantSkillEnablement,
)
from pdos_next.core.clock import now
from pdos_next.errors import DomainError

PUBLIC = frozenset({"public", "synthetic"})


@dataclass(frozen=True)
class EgressDecision:
    provider: str
    data_categories: tuple[str, ...]
    agreement_id: str | None
    agreement_revision: int | None
    checked_at: datetime
    prompt_cache_allowed: bool = True


def egress(session, scope, provider, *, data_categories=None):
    # data_categories is supplied by the host from projected fields, not by a tool payload.
    categories = frozenset(data_categories or scope.data_categories)
    if not categories:
        raise DomainError("FORBIDDEN_SCOPE", "出站资料性质未登记。")
    agreement = session.scalar(
        select(ProviderDataAgreement)
        .where(
            ProviderDataAgreement.tenant_id == scope.tenant_id,
            ProviderDataAgreement.provider == provider,
        )
        .order_by(ProviderDataAgreement.revision.desc())
        .limit(1)
    )
    current = bool(
        agreement
        and agreement.active
        and agreement.signed_on <= now()
        and agreement.expires_at > now()
    )
    # P26: a registered current agreement restricts categories; its absence never blocks.
    if current and not categories <= set(agreement.data_categories):
        raise DomainError(
            "FORBIDDEN_SCOPE",
            "资料类别超出该服务商已登记协议的许可范围。",
            detail={"reason_key": "provider_agreement_category"},
        )
    # This typed field is the named agreement fact. Never interpret retention prose
    # or make tenant policy depend on access to the administrator's private receipt.
    # P70: inside a current agreement caching is allowed unless it was explicitly closed.
    cache_allowed = not current or agreement.prompt_cache_allowed is not False
    return EgressDecision(
        provider,
        tuple(sorted(categories)),
        str(agreement.id) if current else None,
        agreement.revision if current else None,
        now(),
        cache_allowed,
    )


def skill_enabled(session, scope, skill):
    row = session.scalar(
        select(TenantSkillEnablement).where(
            TenantSkillEnablement.tenant_id == scope.tenant_id,
            TenantSkillEnablement.skill_key == skill.key,
        )
    )
    return bool(row and row.enabled)


def _overlay_qualified(session, scope, row, overlay_digest):
    """D789 (P219): when a category overlay is active, check its per-category digest."""
    if overlay_digest is None:
        return True
    if scope.category_id is None or row is None or not row.qualification_id:
        return False
    from pdos_next.agent.session.models import SkillQualification

    qual = session.get(SkillQualification, row.qualification_id)
    if qual is None or not isinstance(qual.after_snapshot, dict):
        return False
    approved = qual.after_snapshot.get("category_overlays")
    if not isinstance(approved, dict):
        return False
    return approved.get(str(scope.category_id)) == overlay_digest


def _model_matches_qualification(session, scope, row, model_version, model_digest):
    """True when route matches the qualified default or a P235 tier bound to it."""
    if (
        model_digest is not None
        and row.qualified_model_digest == model_digest
        and row.qualified_model_version == model_version
    ):
        return True
    # P241: when P235 task_routing dispatches a run to an evaluated fast/reasoning tier
    # bound to the tenant's qualified baseline model, keep the skill qualification valid.
    run_id = getattr(scope, "run_id", None)
    if run_id is None or not row.qualified_model_digest:
        return False
    from pdos_next.agent.model_configuration.persistence import SessionConfigurationStore
    from pdos_next.agent.session.model_binding import task_routing
    from pdos_next.agent.session.models import AgentRun

    from .qualification_binding import model_identity

    run = session.get(AgentRun, run_id)
    decision = task_routing(run.versions) if run and run.tenant_id == scope.tenant_id else None
    if decision is None or not decision.baseline_digest:
        return False
    head = SessionConfigurationStore(session).current(scope.tenant_id)
    if head is None or not head.enabled or head.binding_digest != decision.baseline_digest:
        return False
    return (
        model_identity(head.metadata) == row.qualified_model_digest
        and head.metadata.model_version == row.qualified_model_version
    )


def qualified(
    session, scope, skill, model_version, *, model_digest=None, tool_digest=None,
    prompt_digest=None, overlay_digest=None, lock=False,
):
    from .skill_qualification import is_pilot

    del prompt_digest  # P241: decouple from global catalog-index system prompt hash.
    query = select(TenantSkillEnablement).where(
        TenantSkillEnablement.tenant_id == scope.tenant_id,
        TenantSkillEnablement.skill_key == skill.key,
    )
    query = query.execution_options(populate_existing=True)
    row = session.scalar(query.with_for_update() if lock else query)
    # P241: admin's recorded qualification stays valid across global prompt updates and
    # P235 multi-tier model routing bound to the qualified baseline model.
    eligible = bool(
        row
        and row.enabled
        and is_pilot(session, scope.tenant_id, lock=lock)
        and row.pilot
        and not row.quality_paused
        and row.qualified_skill_digest == skill.digest
        and tool_digest is not None
        and row.qualified_tool_digest == tool_digest
        and _model_matches_qualification(session, scope, row, model_version, model_digest)
        and not row.qualification_revoked
        and row.qualified_skill_version == skill.version
        and row.reviewed_by
        and row.reviewed_at
        and _overlay_qualified(session, scope, row, overlay_digest)
    )
    if not eligible:
        return False
    # P41 item 8 / P42: a recorded hold or a crossed run-metric threshold steps T0
    # back to one confirmation until a new named qualification; computed from
    # receipts, never by a model. A crossed threshold is recorded as a hold here.
    from .skill_quality import qualification_breach

    return qualification_breach(session, scope.tenant_id, row, persist=True) is None


def mcp_admission(
    session,
    scope,
    connector_id,
    tool,
    *,
    loaded_skills,
    automation_rule_id=None,
    external_write=False,
):
    connector = session.get(McpConnector, connector_id)
    if not connector or connector.tenant_id != scope.tenant_id or not connector.active:
        raise DomainError("FORBIDDEN_SCOPE", "MCP 服务未被当前租户管理员准入。")
    registered = connector.tools.get(tool)
    if not isinstance(registered, dict):
        raise DomainError("FORBIDDEN_SCOPE", "MCP 工具未登记。")
    from pdos_next.agent.subtasks.mcp_binding import connector_binding

    grants = session.scalars(
        select(McpToolGrant).where(
            McpToolGrant.tenant_id == scope.tenant_id,
            McpToolGrant.connector_id == connector.id,
            McpToolGrant.tool == tool,
            McpToolGrant.expires_at > now(),
            McpToolGrant.active.is_(True),
            McpToolGrant.connector_binding_digest == connector_binding(connector, tool),
        )
    ).all()
    valid = [
        g
        for g in grants
        if (g.skill_key is not None and g.skill_key in loaded_skills)
        or (automation_rule_id is not None and g.automation_rule_id == automation_rule_id)
    ]
    write = registered.get("kind") != "read"
    if write:
        if not valid:
            raise DomainError("FORBIDDEN_SCOPE", "MCP 外部写入工具尚无当前技能或规则的明确授权。")
        if not external_write or not any(g.explicit_external_write for g in valid):
            raise DomainError("NAMED_DECISION_REQUIRED", "外部写入须具名决定或该连接器的明确授权。")
    else:
        # P241: read-only tools on an admitted active connector are usable by any active
        # loaded skill or automation without per-tool expiring McpToolGrant ceremony.
        if not loaded_skills and automation_rule_id is None and not valid:
            raise DomainError("FORBIDDEN_SCOPE", "调用 MCP 只读工具须处于已加载技能或规则上下文。")
        if scope.isolation == "main":
            raise DomainError("FORBIDDEN_SCOPE", "MCP 原文须交给只读隔离子任务。")
    return connector, registered, valid
