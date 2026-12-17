"""P279 / P283 / D974 on real PostgreSQL: the owner confirms kit by name; start reserves nothing.

Acceptance (P279): a trial with no inventory records starts after the owner's named kit
confirmation and creates no material hold or equipment occupancy; without the confirmation
it is refused with the shortage list; someone else, or after the start, cannot confirm;
historical holds stay readable while the app can no longer write new ones.
"""

# ruff: noqa: F811 - imported pytest fixtures are intentional

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.test_project_first_plan import cmd, post
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from builds.kit_support import confirm_kit
from builds.operational_facts.fixtures import (  # noqa: F401 - required imported fixtures
    configuration,
    definition,
    imported,
    known_configuration,
    operational_work,
    project,
)
from builds.start import test_transactions as starts
from builds.start.test_transactions import approved, ready_work, view  # noqa: F401
from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.builds.models import BuildKitConfirmation
from pdos_next.domain.builds.operational_facts.models import MaterialHold, ResourceOccupancy
from pdos_next.domain.builds.start import service as start_service
from pdos_next.domain.builds.start.models import BuildStart


def _start_command(work):
    """A start command without the helper's automatic kit confirmation."""
    engineering, _ = approved(work, "engineering")
    manufacturing, _ = approved(work, "manufacturing")
    original = starts.ensure_kit
    starts.ensure_kit = lambda *_: None
    try:
        return starts.start_command(work, engineering, manufacturing)
    finally:
        starts.ensure_kit = original


def _starts(work):
    with Session(work.setup.admin) as s:
        return s.scalars(select(BuildStart).where(BuildStart.build_id == UUID(work.build_id))).all()


def _peer(setup):
    return SimpleNamespace(
        **{
            **vars(setup),
            "human": setup.peer,
            "ctx": Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category),
            "headers": {"Authorization": f"Bearer {setup.tokens[setup.peer]}"},
        }
    )


def test_without_a_kit_confirmation_the_start_is_refused_with_the_shortage_list(ready_work):
    command = _start_command(ready_work)
    refused = post(ready_work.setup, command)
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["detail"]["reason"] == "KIT_CONFIRMATION_REQUIRED"
    shortages = body["detail"]["shortages"]
    assert shortages and all(row["status"] == "未核对" for row in shortages)
    assert _starts(ready_work) == []
    caps = view(ready_work)["capabilities_by_build"][ready_work.build_id]
    assert caps["start"] is False
    assert any(item["code"] == "KIT_CONFIRMATION_REQUIRED" for item in caps["blockers"])


def test_the_owner_confirms_kit_by_name_and_the_start_reserves_nothing(ready_work):
    before = starts.counts(ready_work)
    receipt, _ = confirm_kit(
        ready_work.setup,
        ready_work.build_id,
        shortages=[{"material": "外壳 ABS", "quantity": "20", "unit": "pcs"}],
    )
    assert receipt["operation"] == "build.kit.confirm"
    kit = view(ready_work)["kit_by_build"][ready_work.build_id]
    assert kit["current_for_revision"] is True and kit["current"]["revision"] == 1
    assert kit["current"]["shortages"][0]["material"] == "外壳 ABS"
    started = post(ready_work.setup, _start_command(ready_work))
    assert started.status_code == 200, started.text
    after = starts.counts(ready_work)
    assert after["operational_material_holds"] == before["operational_material_holds"]
    assert after["operational_resource_occupancies"] == before["operational_resource_occupancies"]
    (start,) = _starts(ready_work)
    assert start.reservations["allocation"] == "unmanaged"
    assert start.reservations["kit_confirmation"] == {
        "id": kit["current"]["id"],
        "revision": 1,
    }
    # Kit is fixed at the start: no new confirmation afterwards.
    late = post(
        ready_work.setup,
        cmd(
            ready_work.setup,
            "build.kit.confirm",
            {
                "build_id": ready_work.build_id,
                "expected_build_revision": start.build_revision,
                "previous_confirmation_id": kit["current"]["id"],
                "expected_previous_revision": 1,
            },
        ),
    )
    assert late.status_code == 409 and "BUILD_ALREADY_STARTED" in late.text


def test_someone_who_owns_neither_the_trial_nor_the_project_cannot_confirm(ready_work):
    peer = _peer(ready_work.setup)
    with Session(ready_work.setup.admin) as s:
        from pdos_next.domain.builds.models import Build

        revision = s.get(Build, UUID(ready_work.build_id)).revision
    refused = post(
        peer,
        cmd(
            peer,
            "build.kit.confirm",
            {"build_id": ready_work.build_id, "expected_build_revision": revision},
        ),
    )
    # This trial is private to its owner, so the colleague cannot even see it; on a shared
    # trial the same request stops at "named decision" (``kit.may_confirm``, unit-tested).
    assert refused.status_code == 403, refused.text
    with Session(ready_work.setup.admin) as s:
        assert not s.scalars(
            select(BuildKitConfirmation).where(
                BuildKitConfirmation.build_id == UUID(ready_work.build_id)
            )
        ).all()


def test_a_start_pinned_to_an_old_kit_version_is_refused(ready_work):
    confirm_kit(ready_work.setup, ready_work.build_id)
    command = _start_command(ready_work)
    with Session(ready_work.setup.admin) as s:
        first = s.scalar(
            select(BuildKitConfirmation).where(
                BuildKitConfirmation.build_id == UUID(ready_work.build_id)
            )
        )
    command["payload"]["kit_confirmation_id"] = str(first.id)
    command["payload"]["expected_kit_confirmation_revision"] = 1
    confirm_kit(ready_work.setup, ready_work.build_id, note="Second look: still short")
    refused = post(ready_work.setup, command)
    assert refused.status_code == 409 and "KIT_CONFIRMATION_VERSION_CONFLICT" in refused.text
    assert _starts(ready_work) == []


def test_the_database_refuses_a_start_without_the_current_kit_confirmation(
    ready_work, monkeypatch
):
    # The app checks are bypassed: the start guard itself must refuse it.
    command = _start_command(ready_work)
    fake = SimpleNamespace(id=uuid4(), revision=1)
    monkeypatch.setattr(start_service, "_kit", lambda *_: fake)
    refused = post(ready_work.setup, command)
    assert refused.status_code == 422, refused.text
    assert "CONSTRAINT_VALIDATION_FAILED" in refused.text
    assert _starts(ready_work) == []


def test_material_holds_are_read_only_history_and_occupancies_only_for_test_runs(ready_work):
    with tenant_session(
        ready_work.setup.engine,
        ready_work.setup.tenant,
        actor_id=ready_work.setup.human,
        requester_id=ready_work.setup.human,
        category_id=ready_work.setup.category,
    ) as s:
        with pytest.raises(DBAPIError) as denied:
            s.execute(text("INSERT INTO operational_material_holds(id) VALUES (gen_random_uuid())"))
        assert "permission denied" in str(denied.value)
    with tenant_session(
        ready_work.setup.engine,
        ready_work.setup.tenant,
        actor_id=ready_work.setup.human,
        requester_id=ready_work.setup.human,
        category_id=ready_work.setup.category,
    ) as s:
        policy = s.scalar(
            text(
                "SELECT with_check FROM pg_policies"
                " WHERE tablename='operational_resource_occupancies'"
                " AND policyname='test_run_only' AND permissive='RESTRICTIVE'"
            )
        )
        assert policy is not None and "test_run" in policy
        # Whatever history exists stays readable to the app.
        s.scalars(select(MaterialHold).limit(1)).all()
        s.scalars(select(ResourceOccupancy).limit(1)).all()


@pytest.fixture
def bare_work(operational_work):
    """A trial with no inventory ledger imported and no category default policy relied on."""
    work = operational_work
    receipt = post(work.setup, starts.assessment_command(work))
    assert receipt.status_code == 200, receipt.text
    work.assessment = next(
        item for item in view(work)["assessments"] if item["id"] == receipt.json()["subject_id"]
    )
    work.professional_issuer = starts.authority.configure_local_synthetic(
        work.setup.engine,
        tenant_id=work.setup.tenant,
        product_id=work.setup.product,
        project_id=UUID(work.config["project"]),
        key=f"synthetic-professional-{work.setup.product}",
        enabled=True,
    )
    work.credentials = {
        (role, kind): starts.import_authority(work, role, kind)
        for role in ("engineering", "manufacturing")
        for kind in ("duty", "qualification")
    }
    yield work
    starts.authority.disable_issuer(work.setup.engine, work.professional_issuer.key)
    work.setup.engine._pdos_professional_synthetic = False


def test_a_trial_without_any_inventory_record_starts_after_the_named_kit_confirmation(bare_work):
    # P279's first criterion: nothing about stock is known; the owner's word is the kit.
    assert bare_work.assessment["result"]["operational_state"] == "READY"
    confirm_kit(bare_work.setup, bare_work.build_id, note="试制件都在，按清单核过")
    started = post(bare_work.setup, _start_command(bare_work))
    assert started.status_code == 200, started.text
    with Session(bare_work.setup.admin) as s:
        assert not s.scalars(
            select(MaterialHold).where(MaterialHold.build_id == UUID(bare_work.build_id))
        ).all()
        assert not s.scalars(
            select(ResourceOccupancy).where(
                ResourceOccupancy.build_id == UUID(bare_work.build_id)
            )
        ).all()


def _as_admin(work, sql, **values):
    with Session(work.setup.admin) as s, s.begin():
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.execute(text(sql), values)


def test_a_start_after_the_confirmer_lost_ownership_is_refused_as_missing_kit(ready_work):
    # The app refuses it (409 with the shortage list) instead of the database guard (422).
    work, peer = ready_work, _peer(ready_work.setup)
    command = _start_command(work)
    with Session(work.setup.admin) as s:
        from pdos_next.domain.builds.models import Build

        build = s.get(Build, UUID(work.build_id))
        values = dict(
            id=uuid4(),
            tenant_id=build.tenant_id,
            category_id=build.category_id,
            product_id=build.product_id,
            project_id=build.project_id,
            build_id=build.id,
            build_revision=build.revision,
            actor_id=peer.human,
            visibility=build.visibility,
        )
    _as_admin(
        work,
        "INSERT INTO build_kit_confirmations(id,tenant_id,category_id,product_id,project_id,"
        "build_id,build_revision,revision,actor_id,visibility,shortages,commitments,created_at)"
        " VALUES (:id,:tenant_id,:category_id,:product_id,:project_id,:build_id,:build_revision,"
        "1,:actor_id,:visibility,'[]','[]',now())",
        **values,
    )
    refused = post(work.setup, command)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "KIT_CONFIRMATION_REQUIRED"


def test_an_ended_trial_takes_no_kit_confirmation(ready_work):
    from projects.test_project_first_plan import accepted

    from builds.test_build_lifecycle_pg import end

    accepted(ready_work.setup, end(ready_work, "cancelled"))
    with Session(ready_work.setup.admin) as s:
        from pdos_next.domain.builds.models import Build

        revision = s.get(Build, UUID(ready_work.build_id)).revision
    refused = post(
        ready_work.setup,
        cmd(
            ready_work.setup,
            "build.kit.confirm",
            {"build_id": ready_work.build_id, "expected_build_revision": revision},
        ),
    )
    assert refused.status_code == 409 and "BUILD_ENDED" in refused.text


def test_history_stays_readable_and_the_app_cannot_add_a_build_occupancy(ready_work):
    from builds.test_build_lifecycle_pg import plant_history

    confirm_kit(ready_work.setup, ready_work.build_id)
    assert post(ready_work.setup, _start_command(ready_work)).status_code == 200
    plant_history(ready_work)  # as a start saved before P279 would have left them
    with tenant_session(
        ready_work.setup.engine,
        ready_work.setup.tenant,
        actor_id=ready_work.setup.human,
        requester_id=ready_work.setup.human,
        category_id=ready_work.setup.category,
    ) as s:
        held = s.scalars(
            select(MaterialHold).where(MaterialHold.build_id == UUID(ready_work.build_id))
        ).all()
        occupied = s.scalars(
            select(ResourceOccupancy).where(
                ResourceOccupancy.build_id == UUID(ready_work.build_id)
            )
        ).all()
        assert len(held) == 1 and len(occupied) == 1
        row = SimpleNamespace(
            **{
                key: getattr(occupied[0], key)
                for key in (
                    "tenant_id", "category_id", "product_id", "project_id", "build_id",
                    "build_start_id", "asset_id", "resource_id", "resource_revision",
                    "window_start", "window_finish",
                )
            }
        )
    with pytest.raises(DBAPIError) as refused:
        with tenant_session(
            ready_work.setup.engine,
            ready_work.setup.tenant,
            actor_id=ready_work.setup.human,
            requester_id=ready_work.setup.human,
            category_id=ready_work.setup.category,
        ) as s:
            s.add(
                ResourceOccupancy(
                    tenant_id=row.tenant_id,
                    category_id=row.category_id,
                    product_id=row.product_id,
                    project_id=row.project_id,
                    build_id=row.build_id,
                    owner_kind="build",
                    owner_execution_id=uuid4(),
                    build_start_id=row.build_start_id,
                    asset_id=row.asset_id,
                    resource_id=row.resource_id,
                    resource_revision=row.resource_revision,
                    window_start=row.window_start,
                    window_finish=row.window_finish,
                    units=1,
                    intent_digest="x" * 64,
                    reservation={"new": True},
                )
            )
            s.flush()
    assert "row-level security" in str(refused.value)
