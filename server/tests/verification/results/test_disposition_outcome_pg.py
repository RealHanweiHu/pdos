"""Trace actual trial output through handoff, Run, named disposition and Build readiness."""

# ruff: noqa: F811 - pytest imports register shared PG fixtures

from uuid import uuid4

import pytest
from builds.operational_facts.fixtures import bundle
from builds.start.test_transactions import import_authority
from builds.test_build_execution import output_command
from projects.test_project_first_plan import accepted, cmd, post

from pdos_next.domain.builds.operational_facts.schemas import FactInput
from pdos_next.domain.manufacturing.tool_trials.schemas import OPERATION
from verification.handoff import fixtures as handoff
from verification.launch import fixtures as launch
from verification.results.fixtures import (  # noqa: F401
    accepted_work,
    capture,
    command,
    known_configuration,
    launch_work,
    operational_work,
    results_work,
)


def trial_output(work, cohort):
    if cohort == "mixed":
        return work.s2_batched_lot_ids[:1]
    if cohort == "swapped":
        setup = work.setup
        output, _ = accepted(
            setup,
            output_command(
                setup,
                {**work.config, "build": {"subject_id": work.build_id}},
                {"subject_id": work.samples[0]["actual_configuration_id"]},
            ),
        )
        return [output["subject_id"]]
    if cohort == "legacy":
        return []
    return work.s2_batched_lot_ids


@pytest.fixture
def ready_work(operational_work, request, monkeypatch):
    work = operational_work
    cohort = request.param
    work.s2_batched_lots = True
    raw = work.payload.model_dump(mode="json")
    raw["resources"][0]["resource"]["kind"] = "tooling"
    raw["resources"][0]["facts"] = [
        fact for fact in raw["resources"][0]["facts"] if fact["kind"] == "acceptance"
    ]
    raw["requirements"][0]["uses"][0]["resource"]["kind"] = "tooling"
    work.payload = FactInput.model_validate(raw)

    # Select the trial entry point at the shared fixture's request-creation step.
    # All requests, lot allocations, evidence and named decisions go through their real APIs.
    def register_request(caller, create):
        if create["operation"] != "verification.request.create":
            return post(caller, create)
        verification = dict(create["payload"])
        if cohort == "other_request":
            verification["request_id"] = str(uuid4())
        lots = trial_output(work, cohort)
        register = cmd(
            caller,
            OPERATION,
            {
                "build": {"id": work.build_id, "revision": 1},
                "verification": verification,
                "tooling_new": {
                    "part": "Housing",
                    "version": "T0",
                    "supplier_ref": "Synthetic",
                    "cavities": 2,
                    "resource": {"id": str(work.resource_id), "revision": 1},
                },
                "trial": {
                    "round": "T0",
                    "purpose": work.scope.purpose,
                    # Even text identical to output IDs is only input-material evidence.
                    "material_lots": work.s2_batched_lot_ids,
                    **({"output_lot_ids": lots} if lots else {}),
                },
                "reason": "Synthetic trial with identified output",
            },
        )
        register["source_read_set"] = create["source_read_set"]
        shown = post(caller, register, True)
        assert shown.status_code == 200, shown.text
        saved = post(caller, shown.json()["command"])
        assert saved.status_code == 200, saved.text
        if cohort == "other_request":
            return post(caller, create)
        return saved

    monkeypatch.setattr(handoff, "post", register_request)
    fixture = launch.ready_work.__wrapped__(work, request, monkeypatch)
    try:
        next(fixture)
        for kind in ("qualification", "duty"):
            import_authority(
                work,
                "engineering",
                kind,
                subject_id=str(work.setup.peer),
                operations=[OPERATION],
                external_id=f"synthetic-trial-{kind}-{work.setup.peer}",
            )
        yield work
    finally:
        fixture.close()


def tooling_check(work):
    return {
        check.code: check.status
        for check in bundle(work).resources.checks
        if check.resource
        and check.resource.id == work.resource_id
        and check.code.startswith("acceptance_")
    }


@pytest.mark.parametrize(
    ("ready_work", "required", "outcome", "expected"),
    [
        ("mixed", True, "accept", {"acceptance_missing": "UNKNOWN"}),
        ("swapped", False, "accept", {"acceptance_missing": "UNKNOWN"}),
        ("legacy", False, None, {"acceptance_missing": "UNKNOWN"}),
        ("other_request", True, "accept", {"acceptance_valid": "READY"}),
        ("same_trial", True, "reject", {"acceptance_invalid": "BLOCKED"}),
    ],
    indirect=["ready_work"],
)
def test_actual_cohort_controls_disposition_and_readiness(
    results_work, required, outcome, expected
):
    work = results_work
    assert tooling_check(work) == {"acceptance_missing": "UNKNOWN"}
    captured, _ = capture(work, (0, 1))
    accepted(work.quality, command(work, "test.results.import", captured=captured, final=True))
    computed = post(work.quality, command(work, "test.result.compute"))
    assert computed.status_code == 200, computed.text
    accepted(work.quality, command(work, "test.run.review"))
    disposition = command(work, "test.disposition.decide")
    preview = post(work.quality, disposition, True)
    if required:
        assert preview.status_code == 422, preview.text
        assert preview.json()["detail"]["reason"] == "INVALID_PAYLOAD"
    else:
        assert preview.status_code == 200, preview.text
    if outcome:
        disposition["payload"]["outcome"] = outcome
    receipt, _ = accepted(work.quality, disposition)
    assert receipt["subject_type"] == "test_run"
    assert tooling_check(work) == expected
