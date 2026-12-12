"""D963 exercises named commands through the category API on shared project material."""

from uuid import UUID, uuid4

import pytest
from builds.start.test_transactions import shared_configuration
from builds.test_builds import build_command
from sqlalchemy.orm import Session

from pdos_next.core.agent_records import TenantAdministrator
from pdos_next.core.models import Grant, Receipt
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from projects.activity_pg.test_activity import assert_activity_receipts
from projects.test_project_governance import command as gate_command
from tests.d47_support import command, confirmed, get, headers_for, preview, team


def administrator_with_category_read(setup, principal):
    from sqlalchemy import select

    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=principal))
        grant = s.scalars(
            select(Grant).where(
                Grant.category_id == setup.category, Grant.principal_id == principal
            )
        ).one()
        grant.can_write = False


@pytest.mark.parametrize("operation", ["build.create", "engineering.bom.revise"])
def test_engineer_writes_shared_build_and_bom(setup, operation):
    config = shared_configuration(setup)
    headers = headers_for(setup, setup.peer)
    if operation == "build.create":
        cmd = build_command(setup, config)
    else:
        with Session(setup.admin) as s:
            bom = s.get(EngineeringConfiguration, UUID(config["engineering"]["subject_id"])).bom_id
        cmd = command(
            setup,
            operation,
            {
                "previous_id": str(bom),
                "expected_previous_revision": 1,
                "visibility": "category",
                "name": "修订电机用量",
                "reason": "核对电机样件后修订",
                "sources": [
                    {
                        "artifact_id": config["source"],
                        "expected_revision": 1,
                        "line": 1,
                        "quote": "Synthetic requirement is unverified",
                    }
                ],
                "lines": [
                    {
                        "key": "motor",
                        "part": {"name": "Motor variant"},
                        "quantity": "3",
                        "unit": "ea",
                        "critical": True,
                    }
                ],
            },
            reads=[{"artifact_id": config["source"], "expected_revision": 1}],
        )
    team(setup, config["project"], {setup.peer: ["procurement_supply"]})
    assert preview(setup, cmd, headers).status_code == 403
    team(setup, config["project"], {setup.peer: ["mechanical"]})
    if operation == "engineering.bom.revise":
        hidden = {**cmd, "payload": {**cmd["payload"], "visibility": "private"}}
        assert preview(setup, hidden, headers).status_code == 403
    saved, _ = confirmed(setup, cmd, headers)
    with Session(setup.admin) as s:
        assert s.get(Receipt, UUID(saved["id"])).actor_id == setup.peer

    if operation == "engineering.bom.revise":
        # The first author may still advance the shared series after an engineer's revision.
        revised = command(
            setup,
            operation,
            {
                **cmd["payload"],
                "previous_id": saved["subject_id"],
                "expected_previous_revision": 2,
                "reason": "再次核对试制用量",
            },
            reads=cmd["source_read_set"],
        )
        team(setup, config["project"], {setup.peer: ["procurement_supply"]})
        assert preview(setup, revised, headers).status_code == 403
        owner_revision, _ = confirmed(setup, revised)
        assert owner_revision["subject_revision"] == 3


def test_administrator_decides_stage_on_behalf(setup):
    config = shared_configuration(setup)
    project = config["project"]

    def cmd(op, revision, **fields):
        return gate_command(setup, [config["source"]], project, op, revision, **fields)

    confirmed(setup, cmd("work.stage.adopt", 0, template="standard@1"))
    current = get(setup, f"projects/{project}/governance").json()
    submitted, _ = confirmed(
        setup, cmd("work.stage.review.submit", 1, stage_id=current["current_stage"]["id"])
    )
    decide = cmd(
        "work.stage.decide",
        2,
        review={"id": submitted["subject_id"], "revision": 2},
        outcome="approved",
    )
    headers = headers_for(setup, setup.peer)
    assert preview(setup, decide, headers).status_code == 403
    administrator_with_category_read(setup, setup.peer)
    assert (
        preview(setup, cmd("work.stage.adopt", 2, template="standard@1"), headers).status_code
        == 403
    )
    saved, _ = confirmed(setup, decide, headers)
    with Session(setup.admin) as s:
        receipt = s.get(Receipt, UUID(saved["id"]))
        assert receipt.actor_id == setup.peer
        assert receipt.result["on_behalf_of"] == str(setup.human)
        assert receipt.result["reason"] == decide["payload"]["reason"]
    (item,) = assert_activity_receipts(setup, project, [saved])
    assert item["actor"]["name"] == "Synthetic peer" and "Synthetic owner" in item["summary"]


def test_administrator_approves_plan_baseline_on_behalf(setup):
    from projects.test_project_first_plan import cmd, proposal_command
    from tests.d47_support import post

    config = shared_configuration(setup)
    project, source = config["project"], config["source"]
    proposal = proposal_command(setup, [source], project)
    for task in proposal["payload"]["schedule"]["tasks"]:
        task.update(duration_min_minutes=60, duration_max_minutes=120, estimate_source="synthetic")
    candidate = post(setup, proposal)
    assert candidate.status_code == 200, candidate.text
    plan, _ = confirmed(
        setup,
        cmd(
            setup,
            "work.plan.apply",
            {
                "project_id": project,
                "proposal_id": candidate.json()["subject_id"],
                "expected_project_revision": 1,
            },
            source,
        ),
    )
    baseline = gate_command(
        setup,
        [source],
        project,
        "work.baseline.approve",
        0,
        expected_project_revision=2,
        plan={"id": plan["subject_id"], "revision": 1},
    )
    headers = headers_for(setup, setup.peer)
    assert preview(setup, baseline, headers).status_code == 403
    administrator_with_category_read(setup, setup.peer)
    saved, _ = confirmed(setup, baseline, headers)
    with Session(setup.admin) as s:
        receipt = s.get(Receipt, UUID(saved["id"]))
        assert receipt.actor_id == setup.peer
        assert receipt.result["on_behalf_of"] == str(setup.human)
        assert receipt.result["reason"] == baseline["payload"]["reason"]
    (item,) = assert_activity_receipts(setup, project, [saved])
    assert item["actor"]["name"] == "Synthetic peer" and "Synthetic owner" in item["summary"]


def test_administrator_approves_g0_for_named_reviewer(setup, monkeypatch):
    from tests import g0_fixture

    administrator = g0_fixture.add_category_human(setup)
    administrator_with_category_read(setup, administrator)
    run = g0_fixture.run_command

    def submit(setup, operation, payload, **kwargs):
        if operation == "proposal.g0.decide":
            kwargs["actor"] = administrator
        return run(setup, operation, payload, **kwargs)

    monkeypatch.setattr(g0_fixture, "run_command", submit)
    project = g0_fixture.create_g0_project(setup, visibility="category")
    assert project.receipt["result"]["on_behalf_of"] == str(setup.peer)
    assert project.receipt["result"]["reason"] == project.command["payload"]["rationale"]
    (item,) = assert_activity_receipts(setup, project.project_id, [project.receipt])
    assert item["actor"]["id"] == str(administrator) and "Synthetic peer" in item["summary"]


def test_administrator_manages_category_members(setup):
    administrator_with_category_read(setup, setup.peer)
    path = f"/v1/categories/{setup.category}/members"
    headers = headers_for(setup, setup.peer)
    view = setup.client.get(path, headers=headers).json()
    assert view["can_manage"]
    grant = {
        "principal_id": str(setup.agent),
        "expected_revision": view["category_revision"],
        "can_write": False,
        "decision": "批准",
        "idempotency_key": str(uuid4()),
    }
    added = setup.client.post(path, json=grant, headers=headers)
    assert added.status_code == 200, added.text
    grant.pop("can_write")
    grant.update(expected_revision=added.json()["subject_revision"], idempotency_key=str(uuid4()))
    removed = setup.client.post(path + "/revoke", json=grant, headers=headers)
    assert removed.status_code == 200, removed.text


def test_team_records_build_outputs_samples_supply_and_cost(setup):
    from builds.test_build_demand import compute
    from builds.test_build_execution import actual_command, allocation_command, output_command
    from manufacturing import test_cost_execution as costs
    from manufacturing import test_supply_execution as supply

    from tests.d47_support import post

    config = shared_configuration(setup)
    work = compute(setup, config)
    work["build"] = {"subject_id": work["build_id"]}
    headers = headers_for(setup, setup.peer)
    team(setup, config["project"], {setup.peer: ["process_factory"]})
    actual, _ = confirmed(setup, actual_command(setup, work))
    lot, _ = confirmed(setup, output_command(setup, work, actual), headers)
    sample, _ = confirmed(setup, allocation_command(setup, work, lot), headers)
    assert sample["writer_id"] == str(setup.peer)
    team(setup, config["project"], {setup.peer: ["procurement_supply"]})
    assert preview(setup, output_command(setup, work, actual), headers).status_code == 403
    work.update(
        supply_source=config["source"],
        cost_source=config["source"],
        source_text="Synthetic requirement is unverified",
    )
    capture = supply.capture_input(work)
    capture["records"][0]["sources"][0]["quote"] = work["source_text"]
    prepared = supply.prepare(setup, work, capture, headers=headers)
    assert prepared.status_code == 200, prepared.text
    snapshot, _ = confirmed(setup, supply.snapshot_command(setup, work, prepared.json()), headers)
    kit = post(
        setup,
        supply.kit_command(
            setup, work, snapshot, reads=prepared.json()["required_source_read_set"]
        ),
        headers,
    )
    assert kit.status_code == 200, kit.text
    prepared = costs.prepare(setup, work, costs.capture_input(work), headers=headers)
    assert prepared.status_code == 200, prepared.text
    inputs, _ = confirmed(setup, costs.inputs_command(setup, prepared.json()), headers)
    estimate = post(setup, costs.estimate_command(setup, work, inputs, prepared.json()), headers)
    assert estimate.status_code == 200, estimate.text
    path = (
        f"/v1/categories/{setup.category}/products/{setup.product}"
        f"/projects/{config['project']}/tracking"
    )
    data = {
        "kind": "cost",
        "expected_revision": 0,
        "currency": "CNY",
        "estimate": "42.20",
        "basis": "已核对本轮物料成本",
        "request_key": str(uuid4()),
    }
    saved = setup.client.post(path, json=data, headers=headers)
    assert saved.status_code == 201, saved.text
    assert setup.client.post(path, json=data, headers=headers).json() == saved.json()
    with Session(setup.admin) as s:
        assert s.get(Receipt, UUID(saved.json()["receipt_id"])).actor_id == setup.peer
