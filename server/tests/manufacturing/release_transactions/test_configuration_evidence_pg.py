"""P277 D958 exercises the real release command, current read, and stage result owner."""

from hashlib import sha256
from uuid import UUID

import pytest
from builds.start.test_transactions import shared_configuration
from builds.test_builds import build_command
from projects.test_project_first_plan import accepted, cmd, post
from verification.results.fixtures import capture, command, current_rows

from pdos_next.core.database import tenant_session
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from pdos_next.domain.projects.governance.metrics import evaluate
from pdos_next.domain.projects.governance.service import (
    effective_state,
    events,
    gate,
    release_evidence,
)
from pdos_next.domain.projects.models import Project
from pdos_next.errors import DomainError


def test_release_and_stage_configuration_evidence(results_work):
    work = results_work
    setup = work.setup
    project_id = UUID(work.config["project"])
    captured, _ = capture(work, (0, 1))
    accepted(work.quality, command(work, "test.results.import", captured=captured, final=True))
    computed = post(work.quality, command(work, "test.result.compute"))
    assert computed.status_code == 200, computed.text
    projection = {"id": computed.json()["subject_id"], "revision": 1}
    run = current_rows(work).run
    verification = {"id": str(run.id), "revision": run.revision}
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        eng = s.get(EngineeringConfiguration, run.build.engineering_configuration.id)
        purpose = s.get(Project, project_id).purpose
        definition = {"id": str(eng.definition_id), "revision": eng.definition_revision}

    api = f"/v1/categories/{setup.category}/products/{setup.product}"
    subject = {
        "definition": definition,
        "engineering_configuration": run.build.engineering_configuration.model_dump(mode="json"),
        "manufacturing_configuration": run.build.manufacturing_configuration.model_dump(
            mode="json"
        ),
    }
    payload = {
        "project_id": str(project_id),
        "subject_config": subject,
        "purpose": purpose,
        "release_scope": {},
        "verifications": [verification],
        "sources": [
            {
                "id": work.config["source"],
                "revision": 1,
                "kind": "artifact",
                "position": "line:1;quote_sha256:"
                + sha256(b"Synthetic requirement is unverified").hexdigest(),
            }
        ],
        "reason": "Review fixed device configuration",
        "visibility": "category",
    }

    def prepare():
        request = cmd(setup, "release.package.assemble", payload)
        response = setup.client.post(api + "/release/inputs", headers=setup.headers, json=request)
        if response.status_code == 200:
            request.update(
                payload=response.json()["payload"],
                source_read_set=response.json()["required_source_read_set"],
            )
        return response, request

    def detail(identity):
        response = setup.client.get(api + "/release-packages/" + identity, headers=setup.headers)
        assert response.status_code == 200, response.text
        return response.json()

    response, request = prepare()
    assert response.status_code == 200, response.text
    first = post(setup, request)
    assert first.status_code == 200, first.text
    first_id = first.json()["subject_id"]
    assert detail(first_id)["applicability"] == "current"
    prior_process = subject["manufacturing_configuration"]
    source = work.config["source"]
    revised, _ = accepted(
        setup,
        cmd(
            setup,
            "npi.process.revise",
            {
                "name": "Adjusted process",
                "visibility": "category",
                "reason": "Process adjustment",
                "sources": [
                    {
                        "artifact_id": source,
                        "expected_revision": 1,
                        "line": 1,
                        "quote": "Synthetic requirement is unverified",
                    }
                ],
                "engineering_configuration_id": subject["engineering_configuration"]["id"],
                "expected_engineering_revision": subject["engineering_configuration"]["revision"],
                "previous_id": prior_process["id"],
                "expected_previous_revision": prior_process["revision"],
                "operations": [{"key": "assembly", "name": "Changed assembly", "kind": "assembly"}],
            },
            source,
        ),
    )
    applicability = detail(first_id)["applicability"]
    old_build = post(setup, build_command(setup, work.config), preview=True)
    subject["manufacturing_configuration"] = {"id": revised["subject_id"], "revision": 2}
    payload["previous"] = {"id": first_id, "revision": 1}
    denied, _ = prepare()
    reason = "Only carton labelling changed. Electrical test conditions are identical."
    payload["verification_carryovers"] = [{**verification, "reason": reason}]
    justified, request = prepare()
    if justified.status_code == 200:
        saved = post(setup, request)
        assert saved.status_code == 200, saved.text
        view = detail(saved.json()["subject_id"])
        carry = view["verification_carryovers"][0]
        assert carry["reason"] == reason and carry["actor_id"] == str(setup.human)
        assert carry["receipt_id"] == view["receipt_id"]
        assert carry["tested"][0]["manufacturing_configuration"] == prior_process
        assert (
            carry["target"]["manufacturing_configuration"] == subject["manufacturing_configuration"]
        )
    # A new stage-appropriate Build makes rev 2 independently identifiable even without a package.
    next_build = build_command(
        setup,
        work.config,
        manufacturing_configuration_id=revised["subject_id"],
        name="Prototype on new manufacturing revision",
    )
    accepted(setup, next_build)
    metric = {"key": "evt_pass", "stage": "evt", "minimum_percent": 95}
    stage = {"key": "evt", "metrics": [metric]}
    with tenant_session(
        setup.engine, setup.tenant, actor_id=work.quality.human, category_id=setup.category
    ) as s:
        project = s.get(Project, project_id)
        try:
            evaluate(s, work.quality.ctx, project, stage, {"evt_pass": [projection]}, strict=True)
        except DomainError as error:
            stage_error = error.reason
        else:
            stage_error = None
        if justified.status_code == 200:
            release, _ = release_evidence(
                s,
                work.quality.ctx,
                setup.product,
                project_id,
                {"id": view["id"], "revision": view["revision"]},
            )
            metrics, _ = evaluate(
                s,
                work.quality.ctx,
                project,
                stage,
                {"evt_pass": [projection]},
                strict=True,
                release=release,
            )
            assert metrics[0]["evidence"][0]["carryover"]["receipt_id"] == view["receipt_id"]
            assert metrics[0]["configuration"] == view["configuration"]
    actual = (
        applicability,
        old_build.status_code,
        denied.status_code,
        justified.status_code,
        stage_error,
    )
    assert actual == ("needs_recheck", 409, 409, 200, "CONFIGURATION_MISMATCH"), actual
    with tenant_session(
        setup.engine, setup.tenant, actor_id=work.quality.human, category_id=setup.category
    ) as s:
        project = s.get(Project, project_id)
        body = effective_state(s, project, events(s, work.quality.ctx, project_id))
        reviewed = gate(
            s,
            work.quality.ctx,
            setup.product,
            project,
            body,
            stage={**stage, "id": "evt", "rules": ["engineering", "manufacturing"]},
            reference={"id": first_id, "revision": 1},
            metric_bindings={"evt_pass": [projection]},
            include_follow_ups=False,
        )
        assert reviewed["release"]["current_for_stage"] is False
        assert reviewed["review_metrics"][0]["applicability"] == "needs_recheck"
        assert reviewed["state"] == "BLOCKED"
        assert any(c["key"] == "configuration_recheck" for c in reviewed["checks"])


@pytest.mark.parametrize("kind", ["bom", "engineering"])
def test_private_successor_invalidates_shared_package_without_disclosing_it(setup, kind):
    config = shared_configuration(setup)
    api = f"/v1/categories/{setup.category}/products/{setup.product}"
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        eng = s.get(EngineeringConfiguration, UUID(config["engineering"]["subject_id"]))
        bom = {"id": str(eng.bom_id), "revision": eng.bom_revision}
        definition = {"id": str(eng.definition_id), "revision": eng.definition_revision}
    source = config["source"]
    subject = {
        "definition": definition,
        "engineering_configuration": {"id": config["engineering"]["subject_id"], "revision": 1},
        "manufacturing_configuration": {"id": config["process"]["subject_id"], "revision": 1},
    }
    payload = {
        "project_id": config["project"],
        "subject_config": subject,
        "purpose": "Verify preparation",
        "release_scope": {},
        "reason": "Fix shared scope",
        "visibility": "category",
        "sources": [
            {
                "id": source,
                "revision": 1,
                "kind": "artifact",
                "position": "line:1;quote_sha256:"
                + sha256(b"Synthetic requirement is unverified").hexdigest(),
            }
        ],
    }
    request = cmd(setup, "release.package.assemble", payload)
    prepared = setup.client.post(api + "/release/inputs", headers=setup.headers, json=request)
    assert prepared.status_code == 200, prepared.text
    request["source_read_set"] = prepared.json()["required_source_read_set"]
    saved = post(setup, request)
    assert saved.status_code == 200, saved.text
    url = api + "/release-packages/" + saved.json()["subject_id"]
    peer = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    assert setup.client.get(url, headers=peer).json()["applicability"] == "current"
    previous = bom if kind == "bom" else subject["engineering_configuration"]
    revision = {
        "name": "Private successor",
        "visibility": "private",
        "reason": "Controlled change",
        "previous_id": previous["id"],
        "expected_previous_revision": previous["revision"],
        "sources": [
            {
                "artifact_id": source,
                "expected_revision": 1,
                "line": 1,
                "quote": "Synthetic requirement is unverified",
            }
        ],
    }
    if kind == "bom":
        revision["lines"] = [{"key": "motor", "part": {"name": "Updated motor"}}]
        operation = "engineering.bom.revise"
    else:
        revision.update(
            definition_id=definition["id"],
            expected_definition_revision=1,
            bom_id=bom["id"],
            expected_bom_revision=1,
        )
        operation = "engineering.configuration.create"
    newer, _ = accepted(setup, cmd(setup, operation, revision, source))
    for headers in (setup.headers, peer):
        detail = setup.client.get(url, headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["applicability"] == "needs_recheck"
        assert newer["subject_id"] not in detail.text
