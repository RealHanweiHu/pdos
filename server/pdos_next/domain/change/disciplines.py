"""Change disciplines that a professional role can currently sign off (D26)."""

from typing import get_args

from pdos_next.domain.builds.professional_authority.schemas import FactInput
from pdos_next.errors import DomainError

SIGNING_ROLES = frozenset(get_args(FactInput.model_fields["role"].annotation))


def require_signing_roles(disciplines):
    """Every required discipline must have a grantable professional role."""
    unsupported = sorted(set(disciplines) - SIGNING_ROLES)
    if unsupported:
        raise DomainError(
            "CHANGE_DISCIPLINE_UNSUPPORTED",
            "此变更政策含未配置签核职责的专业。",
            422,
            detail={"disciplines": unsupported},
        )
