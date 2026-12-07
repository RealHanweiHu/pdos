"""P250 ④: a new workspace starts with the suggested skill packages enabled.

Enabling a skill only lets 小Pai load it; T0 still needs its own qualification and
every write still goes through its tier. The administrator can switch any of them
off afterwards through the usual ``ai.skill.enable`` command.
"""

from uuid import UUID, uuid4

from sqlalchemy import select

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.session.models import TenantSkillEnablement

# The settings page labels these 建议开启 and offers them in one click.
DEFAULT_ENABLED_SKILLS = frozenset(
    {
        "category_framing",
        "competitor_comparison",
        "proposal_drafting",
        "public_research",
        "option_comparison",
        "gap_check",
        "price_band",
        "work_management",
        "progress_intake",
        "test_verification",
        "quality_issue",
        "change_control",
        "build_execution",
        "release_handover",
    }
)


def enable_defaults(session, tenant_id: UUID) -> list[str]:
    """Insert an enabled row for each suggested skill the tenant has never set."""
    catalog = SkillCatalog()
    existing = set(
        session.scalars(
            select(TenantSkillEnablement.skill_key).where(
                TenantSkillEnablement.tenant_id == tenant_id
            )
        )
    )
    enabled = []
    for key in sorted(DEFAULT_ENABLED_SKILLS - existing):
        skill = catalog.configuration(key)
        if skill is None:
            continue
        session.add(
            TenantSkillEnablement(
                id=uuid4(),
                tenant_id=tenant_id,
                skill_key=key,
                enabled=True,
                revision=1,
            )
        )
        enabled.append(key)
    session.flush()
    return enabled
