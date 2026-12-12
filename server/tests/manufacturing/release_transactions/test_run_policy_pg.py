"""Real release-policy inputs and immutable packages over a measured verification run."""

import json
from uuid import UUID, uuid4

import pytest
from builds.start.test_transactions import import_authority
from projects.test_project_first_plan import accepted, cmd, post
from verification.results.fixtures import capture, command, current_rows, upload_report

from manufacturing.preparation.publication_pg_helpers import register_text, session
from manufacturing.release_policy_transactions.test_decisions import fixed, inputs, source
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from pdos_next.domain.manufacturing.release.policy_owner import ActualReleasePolicyOwner
from pdos_next.domain.manufacturing.release.policy_schemas import PolicyMaterial
from pdos_next.domain.projects.models import Project


def publish_policy(work, config, purpose):
    setup = work.setup
    for kind in ("duty", "qualification"):
        import_authority(
            work,
            "engineering",
            kind,
            external_id=f"release-rule-{kind}-{uuid4()}",
            operations=["release.policy.import"],
            purposes=[purpose],
        )
    rules = [
        {
            "id": key,
            "version": "1",
            "discipline": "engineering",
            "scope": {},
            "applicable_if": {"op": "always"},
            "predicate": predicate,
            "required_evidence": ["test_run"],
            "freshness": "current",
            "severity": "hard",
            "responsible_role": "engineering",
            "waivable": False,
            "allowed_purpose": [purpose],
        }
        for key, predicate in (
            ("trial.returned", {"op": "test_run_status", "status": "results_pending"}),
            ("trial.pass", {"op": "test_run_result", "result": "pass"}),
        )
    ]
    policy = {
        "schema_version": "pdos-release-policy-v1",
        "scope": {
            "tenant_id": str(setup.tenant),
            "product_id": str(setup.product),
            "project_id": work.config["project"],
        },
        "category_id": str(setup.category),
        "subject_config": config,
        "release_scope": {},
        "purpose": purpose,
        "policy_version": "trial-results-v1",
        "publisher_id": str(setup.human),
        "owner_id": str(setup.human),
        "visibility": "category",
        "nature": "synthetic",
        "status": "active",
        "valid_from": None,
        "valid_until": None,
        "rules": rules,
    }
    material = PolicyMaterial.model_validate(policy).model_dump(mode="json")
    line = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    artifact = register_text(setup, "Release trial acceptance policy", line)
    with session(work) as s:
        ActualReleasePolicyOwner(setup.engine).import_policy(
            s,
            setup.ctx,
            setup.product,
            {
                "project_id": work.config["project"],
                "source": source(artifact, line),
                "reason": "Fixed trial acceptance checks",
                "expected_previous": None,
            },
            command_id=uuid4(),
            request_key=str(uuid4()),
        )


@pytest.mark.parametrize("outcome", ["pass", "fail"])
def test_release_evaluates_current_final_run_and_rechecks_superseded_evidence(
    results_work, outcome
):
    work, setup = results_work, results_work.setup
    first = current_rows(work).run
    with session(work) as s:
        eng = s.get(EngineeringConfiguration, first.build.engineering_configuration.id)
        project = s.get(Project, UUID(work.config["project"]))
        config = {
            "definition": {"id": str(eng.definition_id), "revision": eng.definition_revision},
            "engineering_configuration": first.build.engineering_configuration.model_dump(
                mode="json"
            ),
            "manufacturing_configuration": first.build.manufacturing_configuration.model_dump(
                mode="json"
            ),
        }
        purpose = project.purpose
    publish_policy(work, config, purpose)
    payload = {
        "project_id": work.config["project"],
        "subject_config": config,
        "purpose": purpose,
        "release_scope": {},
        "visibility": "category",
        "reason": "Assess actual trial evidence",
        "sources": [source(work.config["source"], "Synthetic requirement is unverified")],
    }

    def assemble(run):
        request, response = inputs(
            work,
            "release.package.assemble",
            {
                **payload,
                "verifications": [{"id": str(run.id), "revision": run.revision}],
            },
        )
        checks = {check["key"]: check["state"] for check in response["candidate"]["checks"]}
        return request, (
            checks["trial.returned"],
            checks["trial.pass"],
            response["assessments"]["engineering"]["state"],
        )

    _, running = assemble(first)
    report = work.report_artifact
    if outcome == "fail":
        report = upload_report(work, [{**r, "raw_value": "99.0000"} for r in work.report_rows])
    captured, _ = capture(work, (0, 1), artifact_id=report)
    accepted(work.quality, command(work, "test.results.import", captured=captured, final=True))
    result = current_rows(work).run
    assert result.final_result is not None and result.result == outcome
    create, completed = assemble(result)
    saved = post(setup, create)
    assert saved.status_code == 200, saved.text
    old_package = saved.json()["subject_id"]
    assert fixed(work, old_package)["applicability"] == "current"
    computed = post(work.quality, command(work, "test.result.compute"))
    assert computed.status_code == 200, computed.text
    accepted(work.quality, command(work, "test.run.review"))
    _, superseded = assemble(result)
    assert fixed(work, old_package)["applicability"] == "needs_recheck"
    create, reviewed = assemble(current_rows(work).run)
    saved = post(setup, create)
    assert saved.status_code == 200, saved.text
    reviewed_package = saved.json()["subject_id"]
    assert fixed(work, reviewed_package)["applicability"] == "current"
    process = config["manufacturing_configuration"]
    accepted(
        setup,
        cmd(
            setup,
            "npi.process.revise",
            {
                "name": "Successor trial process",
                "visibility": "category",
                "reason": "Change test configuration",
                "engineering_configuration_id": config["engineering_configuration"]["id"],
                "expected_engineering_revision": config["engineering_configuration"]["revision"],
                "previous_id": process["id"],
                "expected_previous_revision": process["revision"],
                "operations": [{"key": "assembly", "name": "Revised assembly", "kind": "assembly"}],
                "sources": [
                    {
                        "artifact_id": work.config["source"],
                        "expected_revision": 1,
                        "line": 1,
                        "quote": "Synthetic requirement is unverified",
                    }
                ],
            },
            work.config["source"],
        ),
    )
    stale = fixed(work, reviewed_package)
    assert stale["applicability"] == "needs_recheck" and stale["configuration_recheck"]
    verdict = "satisfied" if outcome == "pass" else "blocked"
    assert (running, completed, superseded, reviewed) == (
        ("blocked", "unknown", "BLOCKED"),
        ("satisfied", verdict, "READY" if outcome == "pass" else "BLOCKED"),
        ("unknown", "unknown", "UNKNOWN"),
        ("blocked", verdict, "BLOCKED"),
    )
