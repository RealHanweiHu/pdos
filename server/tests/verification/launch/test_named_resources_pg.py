"""P277 D950a+b integrate on real PG without configuring any external fact issuer."""

import json
from contextvars import ContextVar
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from builds.start import test_transactions as builds
from builds.test_build_demand import compute
from projects.test_project_first_plan import accepted, post
from sqlalchemy.orm import Session

from pdos_next.core import clock
from pdos_next.core.agent_records import TenantAdministrator
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Grant
from pdos_next.core.service import Context
from pdos_next.domain.builds.operational_facts.schemas import OperationalScope
from pdos_next.domain.builds.test_resources.schemas import TestPlanBinding
from pdos_next.domain.verification.launch.schemas import ExecutionPlan
from pdos_next.errors import DomainError
from tests.categories.preproject.test_category_policy_defaults_pg import (
    check_project_policies,
    create_category,
)
from tests.d47_support import command, confirmed, person
from verification.handoff import fixtures as handoff
from verification.launch import fixtures as runs


def test_named_build_and_lab_without_external_issuers(setup, monkeypatch):
    setup.category = create_category(setup, process_template="structural_accessory")
    setup.ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    manager = person(setup, "研发管理员")
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=manager.id))
        s.add(
            Grant(
                tenant_id=setup.tenant,
                category_id=setup.category,
                principal_id=setup.peer,
                can_write=True,
            )
        )
    cfg = compute(setup, builds.shared_configuration(setup))
    at = clock.now()
    work = SimpleNamespace(
        setup=setup,
        config=cfg,
        build_id=cfg["build_id"],
        at=at,
        scope=OperationalScope(
            purpose="Verify preparation",
            quantity="10",
            unit="ea",
            site="Lab",
            window={
                "start": at - timedelta(minutes=1),
                "finish": at + timedelta(minutes=20),
                "original_timezone": "UTC",
            },
        ),
    )

    def grant(work, role, kind, subject_id=None, operations=(), **_):
        value = command(
            setup,
            "professional.grant.record",
            dict(
                subject_id=str(subject_id or setup.human),
                role=role,
                kind=kind,
                operations=sorted(operations),
                purposes=[work.scope.purpose],
                valid_from=(at - timedelta(hours=1)).isoformat(),
                valid_until=(at + timedelta(hours=2)).isoformat(),
                reason="具名确认本项目专业职责与资质",
            ),
        )
        value["product_id"] = None
        value["expected_revision"] = setup.client.get(
            f"/v1/categories/{setup.category}/metadata", headers=setup.headers
        ).json()["revision"]
        return confirmed(setup, value, manager.headers)[0]

    for role, ops in (
        ("engineering", ["build.engineering.authorize", "release.policy.import"]),
        ("manufacturing", ["build.manufacturing.authorize", "build.start"]),
        ("quality", ["change.policy.import"]),
    ):
        for kind in ("duty", "qualification"):
            grant(work, role, kind, operations=ops)
    assessment = post(setup, builds.assessment_command(work))
    assert assessment.status_code == 200, assessment.text
    work.assessment = next(
        v for v in builds.view(work)["assessments"] if v["id"] == assessment.json()["subject_id"]
    )
    # Replace only the upstream test fixture's importer with actual authenticated grant commands.
    monkeypatch.setattr(handoff, "import_authority", grant)
    flow = runs.accepted_work.__wrapped__(work, monkeypatch)
    next(flow)
    try:
        captured = clock.now()
        monkeypatch.setattr(clock, "_clock", ContextVar("lab_plan_time", default=lambda: captured))
        base = f"/v1/categories/{setup.category}/products/{setup.product}"
        url = f"{base}/verification-launch/confirm-resources"
        equipment = handoff.artifact(
            work.quality, "LAB-01，本次时段可用，容量一。", "实验室设备台账"
        )
        calibration = handoff.artifact(
            work.quality, "LAB-01，量具已验收，校准覆盖本次窗口。", "量具校准记录"
        )
        data = {
            "request_id": str(work.request_id),
            "expected_request_revision": work.accepted_request["revision"],
            "run_id": str(uuid4()),
            "window": {
                "start": (captured + timedelta(seconds=1)).isoformat(),
                "finish": (captured + timedelta(minutes=20)).isoformat(),
                "original_timezone": "UTC",
            },
            "environment": "常温实验室",
            "conditions": "20 °C",
            "equipment_tag": "LAB-01",
            "equipment": equipment,
            "calibration": calibration,
            "decision": "已核对设备验收、校准及维护，本人与设备在此时段可用",
            "reason": "执行人已核对本次测试窗口、设备可用和校准记录",
            "idempotency_key": str(uuid4()),
        }
        response = setup.client.post(url, headers=work.quality.headers, json=data)
        assert response.status_code == 200, response.text
        receipt = response.json()
        assert receipt["result"]["tier"] == "T1"
        assert (
            setup.client.post(url, headers=work.quality.headers, json=data).json()["id"]
            == receipt["id"]
        )
        fact = next(
            item
            for item in runs.listing(work)["resource_facts"]
            if item["id"] == receipt["subject_id"]
        )
        assert fact["nature"] == "real" and fact["owner_id"] == str(work.quality.human)
        work.binding = TestPlanBinding.model_validate(fact["binding"])
        work.plan = ExecutionPlan(
            **work.binding.model_dump(
                include={
                    "window",
                    "executor_id",
                    "equipment",
                    "calibration",
                    "environment",
                    "conditions",
                }
            ),
            resource_fact_id=UUID(fact["id"]),
            expected_resource_fact_revision=fact["revision"],
        )
        runs.started(work, monkeypatch)
        assert runs.fixed_run(work)["status"] == "running"
        remaining = [
            pair
            for pair in work.accepted_request["offered_coverage"]
            if pair not in work.accepted_request["accepted_coverage"]
        ]
        accepted(
            work.quality,
            handoff.handoff(work, operation="verification.handoff.accept", coverage=remaining),
        )
        current = handoff.current(work)
        assert len(current["accepted_coverage"]) > len(remaining)
        subsequent = {
            **data,
            "run_id": str(uuid4()),
            "idempotency_key": str(uuid4()),
            "expected_request_revision": current["revision"],
            "window": {
                "start": (captured + timedelta(minutes=21)).isoformat(),
                "finish": (captured + timedelta(minutes=30)).isoformat(),
                "original_timezone": "UTC",
            },
            "coverage": remaining,
        }
        response = setup.client.post(url, headers=work.quality.headers, json=subsequent)
        assert response.status_code == 200, response.text
        subset = next(
            item
            for item in runs.listing(work)["resource_facts"]
            if item["id"] == response.json()["subject_id"]
        )
        assert [
            {"sample_id": p["sample"]["id"], "item_id": p["item_id"]}
            for p in subset["binding"]["pairs"]
        ] == remaining
        args = check_project_policies(setup, cfg)
        check_private_project_override(setup, args)
        check_private_change_override(setup, args)
    finally:
        flow.close()


def check_private_project_override(setup, args):
    from pdos_next.domain.manufacturing.release.policy_owner import ActualReleasePolicyOwner
    from pdos_next.domain.manufacturing.release.policy_schemas import PolicyMaterial

    project = args["scope"]["project_id"]
    policy = {
        "schema_version": "pdos-release-policy-v1",
        "scope": args["scope"],
        "subject_config": args["subject_config"],
        "release_scope": args["release_scope"],
        "purpose": args["purpose"],
        "policy_version": "batch-approval-v1",
        "category_id": setup.category,
        "publisher_id": setup.human,
        "owner_id": setup.human,
        "visibility": "private",
        "nature": "real",
        "status": "active",
        "valid_from": None,
        "valid_until": None,
        "rules": [],
    }
    source = register_policy_source(
        setup, PolicyMaterial.model_validate(policy), "项目专用放行政策"
    )
    owner = ActualReleasePolicyOwner(setup.engine)

    with scoped_session(setup, setup.human) as s:
        owner.import_policy(
            s,
            setup.ctx,
            setup.product,
            {
                "project_id": project,
                "source": source,
                "reason": "本项目采用独立的批次审批政策",
            },
            command_id=uuid4(),
            request_key=str(uuid4()),
        )
    with scoped_session(setup, setup.human) as s:
        assert (
            owner.read(s, setup.ctx, setup.product, **args).policy.version
            == policy["policy_version"]
        )
    with scoped_session(setup, setup.peer) as s:
        peer = Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category)
        view = owner.read(s, peer, setup.product, **args)
        assert view.policy is None and view.gaps == ("RELEASE_POLICY_MISSING",)


def register_policy_source(setup, material, title):
    line = json.dumps(material.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    source = handoff.artifact(setup, line, title)
    return {
        "kind": "artifact",
        "id": source["artifact_id"],
        "revision": 1,
        "position": "line:1;quote_sha256:" + sha256(line.encode()).hexdigest(),
    }


def scoped_session(setup, person):
    return tenant_session(setup.engine, setup.tenant, actor_id=person, category_id=setup.category)


def check_private_change_override(setup, args):
    from pdos_next.domain.change.controlled_owner import import_policy, policy_callback
    from pdos_next.domain.change.controlled_schemas import PolicyMaterial
    from pdos_next.schemas.verification.contracts import Scope

    at = clock.now()
    scope = Scope.model_validate(args["scope"])
    material = PolicyMaterial(
        schema_version="pdos-controlled-change-policy-v1",
        scope=scope,
        purpose=args["purpose"],
        owner_id=setup.human,
        publisher_id=setup.human,
        visibility="private",
        required_disciplines=("engineering", "manufacturing"),
        valid_from=at - timedelta(minutes=1),
        valid_until=at + timedelta(hours=1),
        nature="real",
    )
    source = register_policy_source(setup, material, "项目专用变更会签政策")
    payload = dict(
        project_id=scope.project_id,
        purpose=material.purpose,
        source=source,
        reason="项目变更由工程与制造两专业共同签署",
    )
    with scoped_session(setup, setup.human) as s:
        import_policy(
            s, setup.ctx, setup.product, payload, command_id=uuid4(), request_key=str(uuid4())
        )
    query = dict(scope=scope, purpose=material.purpose, request=None)
    with scoped_session(setup, setup.human) as s:
        result = policy_callback(s, setup.ctx, setup.product, **query)
        assert (
            result.visibility == "private"
            and result.required_disciplines == material.required_disciplines
        )
    with scoped_session(setup, setup.peer) as s:
        peer = Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category)
        with pytest.raises(DomainError) as denied:
            policy_callback(s, peer, setup.product, **query)
        assert denied.value.reason == "CHANGE_POLICY_OWNER_REQUIRED"
