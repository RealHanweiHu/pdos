"""D950b: create and edit a category's policy through authenticated production routes."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.core.database import tenant_session
from pdos_next.core.models import Audit, Outbox, Receipt
from pdos_next.core.service import Context
from pdos_next.errors import DomainError


def create_category(setup, **changes):
    response = setup.client.post(
        "/v1/categories",
        headers=setup.headers,
        json={
            "key": f"category-{uuid4().hex}",
            "name": "医疗监测设备",
            "purpose": "医疗器械研发",
            "idempotency_key": str(uuid4()),
            **changes,
        },
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["subject_id"])


def test_created_category_policy_edit_replay_and_agent_denial(setup):
    cid = create_category(setup, allow_xiaopai=True)
    url = f"/v1/categories/{cid}/policy-defaults"
    read = setup.client.get(url, headers=setup.headers)
    assert read.status_code == 200, read.text
    initial = read.json()
    assert initial["template"] == "regulated_safety"
    assert initial["settings"]["risk"] == "high"
    request = {
        "expected_revision": 1,
        "settings": {**initial["settings"], "risk": "critical"},
        "reason": "提高本品类产品的质量风险等级",
        "idempotency_key": str(uuid4()),
    }
    updated = setup.client.post(url, headers=setup.headers, json=request)
    assert updated.status_code == 200, updated.text
    receipt_id = UUID(updated.json()["id"])
    from pdos_next.core.agent_records import TenantAdministrator
    from tests.d47_support import person

    setup.category = cid
    member = person(setup, "研发成员")
    assert setup.client.get(url, headers=member.headers).json()["can_edit"] is False
    assert setup.client.post(url, headers=member.headers, json=request).status_code == 403
    with Session(setup.admin) as s, s.begin():
        from pdos_next.core.models import Grant

        s.scalar(
            select(Grant).where(Grant.category_id == cid, Grant.principal_id == member.id)
        ).can_write = False
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=member.id))
    assert setup.client.get(url, headers=member.headers).json()["can_edit"] is True
    assert setup.client.post(url, headers=setup.headers, json=request).json()["id"] == str(
        receipt_id
    )
    stale = setup.client.post(
        url,
        headers=setup.headers,
        json={**request, "reason": "按旧版本申请其他修改", "idempotency_key": str(uuid4())},
    )
    assert stale.status_code == 409
    assert setup.client.get(url, headers=setup.headers).json()["settings"]["risk"] == "critical"
    with Session(setup.admin) as s:
        from pdos_next.agent.domain_bindings.tools import HUMAN_ONLY
        from pdos_next.core.models import Confirmation

        record = s.get(Receipt, receipt_id)
        assert record.operation in HUMAN_ONLY
        assert (
            record.result["tier"] == "T1" and s.get(Confirmation, record.confirmation_id).consumed
        )
        assert s.scalar(select(Audit.id).where(Audit.receipt_id == receipt_id))
        assert s.scalar(select(Outbox.id).where(Outbox.receipt_id == receipt_id))
    admin_edit = {**request, "expected_revision": 2, "idempotency_key": str(uuid4())}
    assert setup.client.post(url, headers=member.headers, json=admin_edit).json()[
        "writer_id"
    ] == str(member.id)
    from pdos_next.domain.categories.policy_defaults import Edit, update
    from pdos_next.domain.categories.policy_defaults import read as read_defaults
    from tests.agent.kernel.test_transactions import run

    setup.ctx = Context(setup.tenant, setup.human, setup.human, category_id=cid)
    _, bound = run(setup)
    ctx = Context(
        setup.tenant, setup.agent, setup.human, agent_run_id=bound.run_id, category_id=cid
    )
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        category_id=cid,
    ) as session:
        assert read_defaults(session, ctx)["can_edit"] is False
        with pytest.raises(DomainError) as rejected:
            update(session, ctx, Edit.model_validate(request))
        assert rejected.value.status == 403


def test_project_build_and_release_use_category_defaults(setup):
    from datetime import timedelta

    from builds.operational_facts.fixtures import known_configuration
    from builds.test_build_demand import compute
    from builds.test_builds import configuration
    from projects.test_project_first_plan import definition

    from pdos_next.core.clock import now
    from pdos_next.core.models import Grant
    from pdos_next.domain.builds.operational_facts.schemas import OperationalScope

    # P279 / D974: the policy fallback is a ledger-mode rule; new starts skip the ledger.
    from pdos_next.domain.builds.operational_facts.service import (
        load_ledger_bundle as load_bundle,
    )

    setup.category = create_category(setup, process_template="structural_accessory")
    setup.ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    with Session(setup.admin) as s, s.begin():
        s.add(
            Grant(
                tenant_id=setup.tenant,
                category_id=setup.category,
                principal_id=setup.peer,
                can_write=True,
            )
        )
    fixed = definition.__wrapped__(setup)
    cfg = configuration.__wrapped__(setup, fixed, setup.g0.project_id)
    cfg = compute(setup, known_configuration.__wrapped__(setup, cfg))
    bid, pid = UUID(cfg["build_id"]), setup.product
    at = now()
    scope = OperationalScope(
        purpose="Verify preparation",
        quantity="10",
        unit="ea",
        site="Lab",
        window={
            "start": at - timedelta(minutes=1),
            "finish": at + timedelta(hours=1),
            "original_timezone": "UTC",
        },
    )
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as session:
        assert load_bundle(session, setup.ctx, pid, bid, scope, at).state == "READY"
    check_project_policies(setup, cfg)


def check_project_policies(setup, cfg):
    from pdos_next.core.clock import now
    from pdos_next.domain.categories import policy_defaults
    from pdos_next.domain.manufacturing.release.policy_owner import ActualReleasePolicyOwner
    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.quality.execution.policy import assess

    pid, project_id, at = setup.product, UUID(str(cfg["project"])), now()
    owner = ActualReleasePolicyOwner(setup.engine)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        purpose = s.get(Project, project_id).purpose
        assert assess(s, setup.ctx, pid, project_id, purpose)["risk"] == "medium"
        source = policy_defaults.current(s, setup.ctx, pid)
        assert source.template == "structural_accessory"
        from pdos_next.domain.builds.configurations.models import (
            EngineeringConfiguration,
            ProcessRevision,
        )
        from pdos_next.domain.builds.models import Build

        build = s.get(Build, UUID(str(cfg["build_id"])))
        engineering = s.get(EngineeringConfiguration, build.engineering_configuration_id)
        manufacturing = s.get(ProcessRevision, build.manufacturing_configuration_id)
        args = dict(
            scope={"tenant_id": setup.tenant, "product_id": pid, "project_id": project_id},
            purpose=purpose,
            subject_config={
                "definition": {
                    "id": str(engineering.definition_id),
                    "revision": engineering.definition_revision,
                },
                "engineering_configuration": {
                    "id": str(engineering.id),
                    "revision": engineering.revision,
                },
                "manufacturing_configuration": {
                    "id": str(manufacturing.id),
                    "revision": manufacturing.revision,
                },
            },
            release_scope={"quantity": "1", "unit": "ea"},
            facts=(),
            at=at,
        )
        from pdos_next.domain.change.controlled_owner import policy_callback
        from pdos_next.schemas.verification.contracts import Scope

        scope_ref = Scope.model_validate(args["scope"])
        change = policy_callback(s, setup.ctx, pid, scope=scope_ref, purpose=purpose, request=None)
        assert change.required_disciplines == ("engineering", "manufacturing")
        initial = owner.read(s, setup.ctx, pid, **args)
        assert not initial.gaps and all(c.state == "unknown" for c in initial.checks)
        mark = initial.source_basis
        assert owner.current(s, setup.ctx, pid, mark)
        declaration = release_declaration(s, setup, cfg, args)

    from projects.test_project_first_plan import post

    command, assessments = release_inputs(setup, declaration)
    assert {role: item["state"] for role, item in assessments.items()} == {
        "engineering": "READY",
        "manufacturing": "READY",
    }
    saved = post(setup, command)
    assert saved.status_code == 200, saved.text
    package = saved.json()
    url_package = (
        f"/v1/categories/{setup.category}/products/{pid}/release-packages/{package['subject_id']}"
    )
    assert setup.client.get(url_package, headers=setup.headers).json()["applicability"] == "current"
    edited = {
        **source.settings.model_dump(),
        "release_publication_required": True,
        "change_quality_signature": True,
        "risk": "high",
    }
    url = f"/v1/categories/{setup.category}/policy-defaults"
    assert (
        setup.client.post(
            url,
            headers=setup.headers,
            json=dict(
                expected_revision=1,
                settings=edited,
                idempotency_key=str(uuid4()),
                reason="量产交接需经受控制造发布",
            ),
        ).status_code
        == 200
    )

    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        assert not owner.current(s, setup.ctx, pid, mark)
        assert assess(s, setup.ctx, pid, project_id, purpose)["risk"] == "high"
        with pytest.raises(DomainError) as stale:
            policy_callback(
                s, setup.ctx, pid, scope=scope_ref, purpose=purpose, request=None, previous=change
            )
        assert stale.value.reason == "SOURCE_STALE"
        assert policy_callback(
            s, setup.ctx, pid, scope=scope_ref, purpose=purpose, request=None
        ).required_disciplines == ("engineering", "manufacturing", "quality")
    assert (
        setup.client.get(url_package, headers=setup.headers).json()["applicability"]
        == "needs_recheck"
    )
    declaration["previous"] = {"id": package["subject_id"], "revision": package["subject_revision"]}
    _, assessments = release_inputs(setup, declaration)
    assert {role: item["state"] for role, item in assessments.items()} == {
        "engineering": "READY",
        "manufacturing": "UNKNOWN",
    }
    return args


def release_inputs(setup, declaration):
    from projects.test_project_first_plan import cmd

    command = cmd(setup, "release.package.assemble", declaration)
    response = setup.client.post(
        f"/v1/categories/{setup.category}/products/{setup.product}/release/inputs",
        headers=setup.headers,
        json=command,
    )
    assert response.status_code == 200, response.text
    prepared = response.json()
    command.update(
        payload=prepared["payload"], source_read_set=prepared["required_source_read_set"]
    )
    return command, prepared["assessments"]


def release_declaration(s, setup, cfg, args):
    from pdos_next.core.models import Artifact
    from pdos_next.domain.builds.professional_authority.schemas import DefinitionReference
    from pdos_next.domain.quality.execution.evidence import refs_from_exact

    pid = setup.product
    artifact = s.get(Artifact, UUID(cfg["source"]))
    reference = DefinitionReference(
        artifact_id=artifact.id,
        expected_revision=1,
        line=1,
        quote=artifact.content.splitlines()[0],
    )
    return {
        "project_id": str(args["scope"]["project_id"]),
        "purpose": args["purpose"],
        "subject_config": args["subject_config"],
        "release_scope": args["release_scope"],
        "documents": [{"id": str(artifact.id), "revision": 1, "kind": "artifact"}],
        "sources": [
            v.model_dump(mode="json") for v in refs_from_exact(s, setup.ctx, pid, [reference])
        ],
        "reason": "内部原型资料评审",
    }


def test_named_capa_rule_cannot_create_an_origin_or_accept_an_agent(setup, tmp_path):
    from datetime import timedelta

    from fastapi.testclient import TestClient

    from pdos_next.api import create_app
    from pdos_next.core.models import now
    from pdos_next.domain.quality.capa.fact_storage_models import RuleFact
    from pdos_next.domain.quality.capa.named_rule import ConfirmRule, confirm
    from pdos_next.originals.object_storage.adapters import LocalPrivateObjectStore

    at = now()
    ref = dict(
        id=str(uuid4()), revision=1, kind="artifact", position="line:1;quote_sha256:" + "0" * 64
    )
    case = dict(
        issue_id=str(uuid4()),
        capa_id=str(uuid4()),
        expected_issue_revision=1,
        origin=dict(id=str(uuid4()), revision=1, snapshot_sha256="0" * 64),
        method=ref,
        criterion=ref,
        sampling=dict(
            targets=[
                dict(
                    key="unit",
                    kind="sample",
                    ref=dict(id=str(uuid4()), revision=1),
                    actual_configuration=None,
                    identity_sources=[ref],
                )
            ],
            minimum_records=1,
            sampling_method=ref,
            acceptance=ref,
            observation_from=at.isoformat(),
            observation_until=(at + timedelta(hours=1)).isoformat(),
            require_named_review=True,
            require_run_review=True,
            require_disposition=True,
        ),
        valid_until=(at + timedelta(days=1)).isoformat(),
        sources=[ref],
        reason="固定抽检方法和验收标准",
        idempotency_key=str(uuid4()),
    )
    base = f"/v1/categories/{setup.category}/products/{setup.product}"
    with TestClient(
        create_app(setup.engine, setup.auth, object_store=LocalPrivateObjectStore(tmp_path))
    ) as client:
        response = client.post(f"{base}/capa-facts/confirm-rule", headers=setup.headers, json=case)
        assert response.status_code == 503, response.text
        assert response.json()["detail"]["reason"] == "FACT_EXACT_GROUP_ROW_MISSING"
    with Session(setup.admin) as session:
        assert not session.scalar(
            select(RuleFact.id).where(RuleFact.issue_id == UUID(case["issue_id"]))
        )
    ctx = Context(
        setup.tenant, setup.agent, setup.human, run_id=uuid4(), category_id=setup.category
    )
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        category_id=setup.category,
    ) as session:
        with pytest.raises(DomainError) as denied:
            confirm(session, ctx, setup.product, ConfirmRule.model_validate(case))
        assert denied.value.status == 403


def test_provisioned_category_starts_with_a_named_default_policy(setup):
    """D984: a category opened by tools/tenant_provision.py is not left without a policy."""
    import sys
    from pathlib import Path

    from pdos_next.core.models import Category, Grant

    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
    import tenant_provision

    cid = uuid4()
    with Session(setup.admin) as s, s.begin():
        s.add(Category(id=cid, tenant_id=setup.tenant, name="轮胎充气泵", purpose="车载打气",
                       owner_id=setup.human))
        s.flush()
        s.add(Grant(tenant_id=setup.tenant, category_id=cid, principal_id=setup.human,
                    can_write=True, product_manager=True, expires_at=None))
    url = f"/v1/categories/{cid}/policy-defaults"
    assert setup.client.get(url, headers=setup.headers).json()["revision"] == 0
    template = tenant_provision._default_policy(setup.admin, setup.tenant, setup.human, cid)
    read = setup.client.get(url, headers=setup.headers).json()
    assert read["revision"] == 1 and read["template"] == template == "portable_inflator"
    assert read["template_name"] and read["template_name"] != template
    with Session(setup.admin) as s:
        receipt = s.scalar(select(Receipt).where(
            Receipt.category_id == cid, Receipt.operation == "category.policy_defaults.update"))
        assert receipt.actor_id == setup.human and receipt.result["policy_defaults"]
