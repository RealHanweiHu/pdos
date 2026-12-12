"""One real package loop; unknown policy is never a signed release."""

from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from projects.test_project_first_plan import cmd, post
from sqlalchemy import select

from manufacturing.native_pilot_transactions import fixtures as upstream
from pdos_next.core.models import Audit, Confirmation, Outbox, Receipt, RequestKey
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from pdos_next.domain.manufacturing.release import service
from pdos_next.domain.manufacturing.release.models import (
    ReleaseDecision,
    ReleasePackage,
    ReleasePackageCurrent,
)
from pdos_next.domain.quality.execution.models import QualityIssueCurrent
from pdos_next.errors import DomainError

MODELS = (
    ReleasePackage,
    ReleasePackageCurrent,
    ReleaseDecision,
    Receipt,
    Audit,
    Outbox,
    RequestKey,
    Confirmation,
)


def snapshot(work):
    return upstream.publication.snapshots(work, MODELS)


def root(work):
    return f"/v1/categories/{work.setup.category}/products/{work.setup.product}"


def prepare(work, operation, payload):
    command = cmd(work.setup, operation, deepcopy(payload))
    response = work.setup.client.post(
        root(work) + "/release/inputs", headers=work.setup.headers, json=command
    )
    assert response.status_code == 200, response.text
    value = response.json()
    command["payload"] = value["payload"]
    command["source_read_set"] = value["required_source_read_set"]
    return command, value


def read(work, identity, *, peer=False):
    response = work.setup.client.get(
        root(work) + "/release-packages/" + str(identity),
        headers=upstream.publication.headers(work, work.setup.peer if peer else None),
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("launch_work", [{"window_minutes": 45, "fact_minutes": 60}], indirect=True)
def test_fixed_package_revision_recovery_unknown_decision_and_rollback(native_case, monkeypatch):
    work = native_case
    # Every selected parent is an actual public/controlled record from one case.
    create, _ = upstream.prepare(
        work, upstream.CREATE_OPERATION, work.create.model_dump(mode="json")
    )
    saved_pilot = upstream.post(work.setup, create)
    assert saved_pilot.status_code == 200, saved_pilot.text
    with upstream.publication.session(work) as s:
        engineering = s.get(EngineeringConfiguration, work.basis.engineering_configuration.id)
        issue = s.scalar(
            select(QualityIssueCurrent).where(QualityIssueCurrent.issue_id == work.issue_id)
        )
        definition = {
            "id": str(engineering.definition_id),
            "revision": engineering.definition_revision,
        }
        issue_ref = {"kind": "issue", "id": str(work.issue_id), "revision": issue.issue_revision}
    payload = {
        "project_id": str(work.project_id),
        "subject_config": {
            "definition": definition,
            "engineering_configuration": {
                "id": str(work.basis.engineering_configuration.id),
                "revision": work.basis.engineering_configuration.revision,
            },
            "manufacturing_configuration": {
                "id": str(work.basis.process_revision.id),
                "revision": work.basis.process_revision.revision,
            },
        },
        "release_scope": {
            "quantity": str(work.population_count),
            "unit": work.basis.unit,
            "lots": [{"id": str(work.basis.lot.id), "revision": work.basis.lot.revision}],
            "site": work.site,
            "lines": [{"id": str(work.line.id), "revision": work.line.revision}],
            "regions": ["CN"],
        },
        "purpose": work.purpose,
        "manufacturing_publication": {
            "id": work.published["id"],
            "revision": work.published["revision"],
        },
        "verifications": [
            {
                "id": str(work.upstream.failure_run.id),
                "revision": work.upstream.failure_run.revision,
            }
        ],
        "pilots": [{"id": str(work.create.details.pilot_id), "revision": 1}],
        "residuals": [issue_ref],
        "sources": [work.create.statistics.source.model_dump(mode="json")],
        "visibility": "category",
        "reason": "固定实际发布准备内容；原失败、未知及遗留保持",
    }
    before = snapshot(work)
    command, inputs = prepare(work, "release.package.assemble", payload)
    command["source_read_set"].reverse()  # The exact set is independent of public input order.
    assert snapshot(work) == before
    assert inputs["candidate"]["policy"] is None
    assert inputs["assessments"]["engineering"]["state"] == "UNKNOWN"
    assert inputs["assessments"]["manufacturing"]["state"] == "UNKNOWN"
    response = post(work.setup, command)
    assert response.status_code == 200, response.text
    receipt = response.json()
    first = read(work, receipt["subject_id"])
    assert first["status"] == "assembled" and first["revision"] == 1
    assert first["decisions"] == [] and first["package"] == inputs["candidate"]
    assert read(work, receipt["subject_id"], peer=True) == first
    with upstream.publication.session(work, work.setup.peer) as s:
        assert (
            s.scalar(select(RequestKey).where(RequestKey.key == command["idempotency_key"])) is None
        )
    original = deepcopy(first["package"])

    counts = snapshot(work)
    replay = post(work.setup, command)
    assert replay.status_code == 200 and replay.json() == receipt, replay.text
    assert snapshot(work) == counts
    alias = {
        **deepcopy(command),
        "command_id": str(uuid4()),
        "idempotency_key": "release-alias-" + str(uuid4()),
    }
    replay = post(work.setup, alias)
    assert replay.status_code == 200 and replay.json() == receipt, replay.text
    assert snapshot(work)["release_packages"]["count"] == counts["release_packages"]["count"]

    revised = {
        **payload,
        "previous": {"id": receipt["subject_id"], "revision": 1},
        "reason": "本人明确基于当前固定包续版",
    }
    second_command, _ = prepare(work, "release.package.assemble", revised)
    response = post(work.setup, second_command)
    assert response.status_code == 200, response.text
    second_receipt = response.json()
    second = read(work, second_receipt["subject_id"])
    assert second["revision"] == 2 and second["current"]["version"]["id"] == second["id"]
    assert read(work, receipt["subject_id"])["package"] == original
    stale = cmd(work.setup, "release.package.assemble", {**revised, "reason": "stale selection"})
    before = snapshot(work)
    response = post(work.setup, stale)
    assert response.status_code == 409, response.text
    assert snapshot(work) == before

    for discipline in ("engineering", "manufacturing"):
        decision, prepared = prepare(
            work,
            f"release.{discipline}.approve",
            {
                "package": {"id": second["id"], "revision": second["revision"]},
                "purpose": payload["purpose"],
                "release_scope": payload["release_scope"],
                "sources": payload["sources"],
                "reason": "未知政策不得成为本人放行",
            },
        )
        assert prepared["candidate"]["assessment"]["state"] == "UNKNOWN"
        before = snapshot(work)
        response = post(work.setup, decision)
        assert response.status_code == 409, response.text
        assert snapshot(work) == before

    third = {
        **payload,
        "previous": {"id": second["id"], "revision": 2},
        "reason": "single actual common-tail rollback",
    }
    third_command, _ = prepare(work, "release.package.assemble", third)
    before = snapshot(work)
    original_finalize = service.finalize_receipt

    def fail_tail(*_args, **_kwargs):
        raise DomainError("STORAGE_UNAVAILABLE", "single synthetic common-tail interruption", 503)

    monkeypatch.setattr(service, "finalize_receipt", fail_tail)
    response = post(work.setup, third_command)
    assert response.status_code == 503, response.text
    assert snapshot(work) == before
    monkeypatch.setattr(service, "finalize_receipt", original_finalize)

    upstream.withdraw(work, work.statistics_original_id)
    history = read(work, second["id"])
    assert history["package"] == second["package"] and history["applicability"] == "needs_recheck"
    before = snapshot(work)
    response = post(work.setup, third_command)
    assert response.status_code == 409, response.text
    assert snapshot(work) == before
    response = post(work.setup, second_command)
    assert response.status_code == 200 and response.json() == second_receipt, response.text
    assert snapshot(work) == before
    assert UUID(second["id"]) != UUID(first["id"])


@pytest.mark.parametrize("launch_work", [{"window_minutes": 45, "fact_minutes": 60}], indirect=True)
def test_blocked_stage_needs_per_item_named_acceptance(native_case):
    """A real disposed failure cannot satisfy a rule requiring a planned test."""
    import json

    from projects.test_gate_evidence_risk_pg import _command
    from projects.test_project_first_plan import accepted
    from projects.test_project_governance import get

    from manufacturing.preparation import publication_pg_helpers as pub
    from manufacturing.release_policy_transactions.test_decisions import authorize, source
    from pdos_next.domain.manufacturing.release.policy_owner import ActualReleasePolicyOwner

    work, setup = native_case, native_case.setup
    project = str(work.project_id)
    run = work.upstream.failure_run
    with pub.session(work) as s:
        ec = s.get(EngineeringConfiguration, work.basis.engineering_configuration.id)
        config = {
            "definition": {"id": str(ec.definition_id), "revision": ec.definition_revision},
            "engineering_configuration": {"id": str(ec.id), "revision": ec.revision},
            "manufacturing_configuration": work.process_ref,
        }
    scope = {
        "quantity": None,
        "unit": None,
        "lots": [],
        "site": work.site,
        "lines": [],
        "regions": ["CN"],
    }
    verification = {"kind": "test_run", "id": str(run.id), "revision": run.revision}
    authorize(work, setup.human, "engineering", ["release.policy.import"])
    policy = {
        "schema_version": "pdos-release-policy-v1",
        "scope": {
            "tenant_id": str(setup.tenant),
            "product_id": str(setup.product),
            "project_id": project,
        },
        "category_id": str(setup.category),
        "subject_config": config,
        "release_scope": scope,
        "purpose": work.purpose,
        "policy_version": "d960-test-plan",
        "publisher_id": str(setup.human),
        "owner_id": str(setup.human),
        "visibility": "category",
        "nature": "synthetic",
        "status": "active",
        "valid_from": None,
        "valid_until": None,
        "rules": [
            {
                "id": "engineering.plan",
                "version": "1",
                "discipline": "engineering",
                "scope": scope,
                "applicable_if": {"op": "always"},
                "predicate": {"op": "test_run_status", "status": "planned"},
                "required_evidence": [verification],
                "freshness": "current",
                "severity": "required",
                "responsible_role": "engineering",
                "waivable": False,
                "allowed_purpose": [work.purpose],
            }
        ],
    }
    line = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    artifact = pub.register_text(setup, "D960 stage test policy", line)
    with pub.session(work) as s:
        ActualReleasePolicyOwner(setup.engine).import_policy(
            s,
            setup.ctx,
            setup.product,
            {
                "project_id": project,
                "source": source(artifact, line),
                "expected_previous": None,
                "reason": "Synthetic stage risk rule",
            },
            command_id=uuid4(),
            request_key=str(uuid4()),
        )
    assemble, inputs = prepare(
        work,
        "release.package.assemble",
        {
            "project_id": project,
            "subject_config": config,
            "release_scope": scope,
            "purpose": work.purpose,
            "verifications": [{"id": str(run.id), "revision": run.revision}],
            "sources": [work.create.statistics.source.model_dump(mode="json")],
            "visibility": "category",
            "reason": "Fixed stage risk basis",
        },
    )
    assert inputs["assessments"]["engineering"]["state"] == "BLOCKED"
    response = post(setup, assemble)
    assert response.status_code == 200, response.text
    package = {"id": response.json()["subject_id"], "revision": 1}
    gov = get(setup, project)
    accepted(setup, _command(setup, project, gov, "work.stage.adopt", template="small-change@1"))
    for stage in ("planning", "design"):
        gov = get(setup, project)
        assert gov["current_stage"]["key"] == stage
        submit = _command(
            setup,
            project,
            gov,
            "work.stage.review.submit",
            stage_id=gov["current_stage"]["id"],
            release_package=package,
        )
        submit["source_read_set"] = list(
            {
                r["artifact_id"]: r
                for r in [*submit["source_read_set"], *assemble["source_read_set"]]
            }.values()
        )
        rev, _ = accepted(setup, submit)
        gov = get(setup, project)
        conditions = [
            {"check_key": c["check_key"], "owner_id": c["owner_id"], "due_date": c["due_date"]}
            for c in gov["decision"]["conditions"]
        ]
        decide = _command(
            setup,
            project,
            gov,
            "work.stage.decide",
            review={"id": rev["subject_id"], "revision": rev["subject_revision"]},
            outcome="approved",
            conditions=conditions,
        )
        if stage == "design":
            assert (
                next(c for c in gov["gate"]["checks"] if c["key"] == "engineering")["state"]
                == "BLOCKED"
            )
            denied = post(setup, decide, True)
            assert denied.status_code == 409, denied.text
            next(c for c in conditions if c["check_key"] == "engineering")["risk_reason"] = (
                "复核测试状态偏差，保留条件到下阶段复测"
            )
            if any(c.get("cosign_required") for c in gov["decision"]["conditions"]):
                from projects.test_stage_condition_gate_p0_pg import cosign_required_risks

                assert post(setup, decide, True).status_code == 409
                gov = cosign_required_risks(setup, setup.product, project, gov)
                decide["payload"]["expected_governance_revision"] = gov["revision"]
        receipt, _ = accepted(setup, decide)
    gov = get(setup, project)
    assert gov["current_stage"]["key"] == "dvt"
    risk = next(c for c in gov["history"][-1]["conditions"] if c["check_key"] == "engineering")[
        "risk_acceptance"
    ]
    assert risk["actor_id"] == str(setup.human) and risk["receipt_id"] == receipt["id"]
    assert risk["reason"] == "复核测试状态偏差，保留条件到下阶段复测"
