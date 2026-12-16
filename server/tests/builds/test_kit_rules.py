"""P279 / D974: who may confirm kit (offline)."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.domain.builds import kit
from pdos_next.domain.builds.schemas import BuildKitConfirmPayload
from pdos_next.errors import DomainError

OWNER, PROJECT_OWNER, OTHER = uuid4(), uuid4(), uuid4()


def _session(status="active"):
    project = SimpleNamespace(owner_id=PROJECT_OWNER, status=status)
    return SimpleNamespace(get=lambda _model, _id: project)


@pytest.mark.parametrize(
    ("person", "status", "allowed"),
    [
        (OWNER, "active", True),  # the trial's owner
        (PROJECT_OWNER, "active", True),  # the project's current owner (trials never move)
        (OTHER, "active", False),  # anyone else, even with write access
        (OWNER, "closed", False),  # a closed project takes no new confirmation
    ],
)
def test_only_the_trial_or_project_owner_of_an_active_project_may_confirm(
    person, status, allowed
):
    build = SimpleNamespace(owner_id=OWNER, project_id=uuid4())
    ctx = SimpleNamespace(requester_id=person)
    assert kit.may_confirm(_session(status), ctx, build) is allowed


def test_the_payload_pins_its_predecessor_and_lists_each_commitment_once():
    build = uuid4()
    BuildKitConfirmPayload(build_id=build, expected_build_revision=1)
    with pytest.raises(ValueError):
        BuildKitConfirmPayload(
            build_id=build, expected_build_revision=1, previous_confirmation_id=uuid4()
        )
    commitment = {"commitment_id": str(uuid4()), "revision": 1}
    with pytest.raises(ValueError):
        BuildKitConfirmPayload(
            build_id=build, expected_build_revision=1, commitments=[commitment, commitment]
        )


def test_the_project_owner_confirms_a_trial_someone_else_created(monkeypatch):
    # agy D974 review, blocker 1: the trial is read, not owner-written, so the project's owner
    # reaches the "who may confirm" rule instead of an owner-only write gate.
    from pdos_next.domain.builds.start import service as starts

    build = SimpleNamespace(
        id=uuid4(), owner_id=OWNER, project_id=uuid4(), revision=1, status="planned",
        visibility="category",
    )
    seen = {}

    def read_build(_s, _ctx, _pid, _bid, **kwargs):
        seen.update(kwargs)
        return build

    monkeypatch.setattr(kit, "_human", lambda *_a, **_k: None)
    monkeypatch.setattr(kit, "_build", read_build)
    monkeypatch.setattr(starts, "_start", lambda *_a: None)
    monkeypatch.setattr(kit, "current", lambda *_a, **_k: None)
    ctx = SimpleNamespace(requester_id=PROJECT_OWNER, run_id=None, agent_run_id=None)
    command = SimpleNamespace(expected_revision=1)
    product = SimpleNamespace(id=uuid4(), revision=1)
    payload = BuildKitConfirmPayload(build_id=build.id, expected_build_revision=1)
    assert kit.validate(_session(), ctx, command, product, payload) == (build, None)
    assert seen.get("write") is not True
    other = SimpleNamespace(requester_id=OTHER, run_id=None, agent_run_id=None)
    with pytest.raises(DomainError) as refused:
        kit.validate(_session(), other, command, product, payload)
    assert refused.value.reason == "NAMED_DECISION_REQUIRED"


def test_an_unpinned_start_keeps_the_intent_digest_of_starts_saved_before_the_kit_pin():
    # agy D974 review, blocker 2: replay of a start saved before D974 matches its intent.
    from datetime import UTC, datetime

    from pdos_next.domain.builds.start.schemas import BuildStartPayload
    from pdos_next.domain.builds.start.service import semantic

    base = {
        "assessment_id": str(uuid4()),
        "expected_assessment_revision": 1,
        "expected_assessment_sha256": "a" * 64,
        "engineering_authorization_id": str(uuid4()),
        "expected_engineering_authorization_revision": 1,
        "manufacturing_authorization_id": str(uuid4()),
        "expected_manufacturing_authorization_revision": 1,
        "occurred_at": datetime.now(UTC).isoformat(),
        "occurred_timezone": "UTC",
        "reason": "Synthetic start",
    }
    unpinned = semantic(BuildStartPayload.model_validate(base))
    assert "kit_confirmation_id" not in unpinned
    assert "expected_kit_confirmation_revision" not in unpinned
    pinned = semantic(
        BuildStartPayload.model_validate(
            {**base, "kit_confirmation_id": str(uuid4()), "expected_kit_confirmation_revision": 2}
        )
    )
    assert pinned["expected_kit_confirmation_revision"] == 2
