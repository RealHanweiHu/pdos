"""P277 B-14/B-15. Exercise human commands and the shared capacity port on PG."""

from uuid import UUID

import pytest
from projects.activity_pg.test_activity import assert_activity_receipts
from projects.test_project_first_plan import accepted, cmd, post
from sqlalchemy import select, text

from builds.start.test_transactions import (  # noqa: F401 - pytest fixture dependencies
    configuration,
    definition,
    known_configuration,
    operational_work,
    project,
    ready_work,
    record_deviation,
    started,
    view,
)
from builds.test_builds import build_command, listed
from pdos_next.core.database import tenant_session
from pdos_next.domain.builds.operational_facts.models import MaterialHold, ResourceOccupancy


def end(work, status):
    return cmd(
        work.setup,
        "build.end",
        {
            "build_id": work.build_id,
            "expected_build_revision": 1,
            "status": status,
            "reason": "本轮样件已清点并交接，释放本轮占用",
        },
    )


def capacity(work, model, kind):
    setup = work.setup
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        ids = list(s.scalars(select(model.asset_id).where(model.build_id == UUID(work.build_id))))
        assert ids
        return s.scalar(
            text("select physical_capacity_summary(:t,:c,:p,:k,CAST(:ids AS uuid[]),NULL,'build')"),
            dict(t=setup.tenant, c=setup.category, p=setup.product, k=kind, ids=ids),
        )


def plant_history(work):
    """A hold and an occupancy as a start before P279 / D974 saved them (owner connection).

    New starts reserve nothing and the app may no longer write either kind; rows saved
    earlier stay readable and are still released by ``build.end``.
    """
    from sqlalchemy.orm import Session

    from pdos_next.domain.builds.operational_facts.models import OperationalAsset
    from pdos_next.domain.builds.start.models import BuildStart

    with Session(work.setup.admin) as s, s.begin():
        start = s.scalar(select(BuildStart).where(BuildStart.build_id == UUID(work.build_id)))
        assets = {
            asset.kind: asset
            for asset in s.scalars(
                select(OperationalAsset).where(OperationalAsset.tenant_id == work.setup.tenant)
            )
        }
        scope = dict(
            tenant_id=start.tenant_id,
            category_id=start.category_id,
            product_id=start.product_id,
            project_id=start.project_id,
            build_id=start.build_id,
            owner_execution_id=start.id,
            intent_digest="h" * 64,
        )
        s.add(
            MaterialHold(
                **scope,
                asset_id=assets["material"].id,
                bom_item_id="history",
                quantity=22,
                unit="ea",
            )
        )
        s.add(
            ResourceOccupancy(
                **scope,
                owner_kind="build",
                build_start_id=start.id,
                asset_id=assets["resource"].id,
                resource_id=assets["resource"].id,
                resource_revision=assets["resource"].revision,
                window_start=start.occurred_at,
                window_finish=start.occurred_at.replace(year=start.occurred_at.year + 1),
                units=1,
                reservation={"history": True},
            )
        )


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_named_end_releases_material_and_resource_holds(ready_work, status):  # noqa: F811
    w = ready_work
    started(w)
    plant_history(w)  # P279 / D974: only history can hold anything now
    assert capacity(w, MaterialHold, "material") and capacity(w, ResourceOccupancy, "resource")
    receipt, replay = accepted(w.setup, end(w, status))
    assert post(w.setup, replay).json()["id"] == receipt["id"]
    decision = next(
        row["end_decision"] for row in listed(w.setup)["items"] if row["id"] == w.build_id
    )
    assert decision["actor_id"] == str(w.setup.human)
    assert decision["receipt_id"] == receipt["id"]
    assert decision["reason"] == replay["payload"]["reason"]
    assert view(w)["capabilities_by_build"][w.build_id]["execution_status"] == status
    assert not capacity(w, MaterialHold, "material") and not capacity(
        w, ResourceOccupancy, "resource"
    )
    assert post(w.setup, end(w, status), True).status_code == 409


def test_pilot_creation_offers_supported_human_path(setup, configuration):  # noqa: F811
    res = post(setup, build_command(setup, configuration, type="pilot"), True)
    assert res.status_code == 409 and res.json()["detail"]["reason"] == "PILOT_BASELINE_REQUIRED"
    assert "npi.pilot.create" in res.text


def test_human_acceptance_binds_one_actual_deviation(ready_work, configuration):  # noqa: F811
    w = ready_work
    started(w)
    actual, _ = record_deviation(w, configuration)
    assert view(w)["capabilities_by_build"][w.build_id]["stop_required"]
    receipt, _ = accepted(
        w.setup,
        cmd(
            w.setup,
            "build.deviation.accept",
            {
                "build_id": w.build_id,
                "actual_configuration_id": actual["subject_id"],
                "expected_actual_revision": 1,
                "reason": "工程已核对本件替换料，仅本记录适用",
            },
            w.config["source"],
        ),
    )
    assert not view(w)["capabilities_by_build"][w.build_id]["stop_required"]
    assert_activity_receipts(w.setup, w.config["project"], [receipt], hidden_from=w.setup.peer)
