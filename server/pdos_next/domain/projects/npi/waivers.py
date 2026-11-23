"""P59 waivers are fixed named project decisions over triggered, optional outcomes."""

from sqlalchemy import select

from pdos_next.core.service import digest
from pdos_next.domain.projects.governance.models import GovernanceEvent


def definition_basis(definition):
    return digest(
        {
            "id": definition["id"],
            "revision": definition["revision"],
            "item_versions": definition["item_versions"],
        }
    )


def current(s, project, framework, definition):
    row = s.scalar(
        select(GovernanceEvent)
        .where(
            GovernanceEvent.tenant_id == project.tenant_id,
            GovernanceEvent.project_id == project.id,
        )
        .order_by(GovernanceEvent.revision.desc())
        .limit(1)
    )
    basis = definition_basis(definition)
    return {
        key: value
        for key, value in (row.body.get("waivers", {}) if row else {}).items()
        if value["framework"] == {"id": str(framework.id), "revision": framework.revision}
        and value["definition_basis"] == basis
    }
