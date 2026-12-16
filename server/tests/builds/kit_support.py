"""P279 / D974 test support: the owner's named kit confirmation before ``build.start``."""

from uuid import UUID

from projects.test_project_first_plan import accepted, cmd
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.domain.builds.models import Build, BuildKitConfirmation


def confirm_kit(setup, build_id, *, shortages=(), commitments=(), note="Synthetic kit confirmed"):
    """Confirm kit as ``setup``'s person (the trial or project owner), one confirmation."""
    with Session(setup.admin) as s:
        build = s.get(Build, UUID(str(build_id)))
        current = s.scalar(
            select(BuildKitConfirmation)
            .where(BuildKitConfirmation.build_id == build.id)
            .order_by(BuildKitConfirmation.revision.desc())
            .limit(1)
        )
        revision = build.revision
    return accepted(
        setup,
        cmd(
            setup,
            "build.kit.confirm",
            {
                "build_id": str(build_id),
                "expected_build_revision": revision,
                "previous_confirmation_id": str(current.id) if current else None,
                "expected_previous_revision": current.revision if current else 0,
                "shortages": list(shortages),
                "commitments": list(commitments),
                "note": note,
            },
        ),
    )


def ensure_kit(setup, build_id):
    """Confirm kit once for the trial's current revision; later start commands reuse it."""
    with Session(setup.admin) as s:
        build = s.get(Build, UUID(str(build_id)))
        current = s.scalar(
            select(BuildKitConfirmation)
            .where(BuildKitConfirmation.build_id == build.id)
            .order_by(BuildKitConfirmation.revision.desc())
            .limit(1)
        )
        if current is not None and current.build_revision == build.revision:
            return None
    return confirm_kit(setup, build_id)
