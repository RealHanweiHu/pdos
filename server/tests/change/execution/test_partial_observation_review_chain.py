"""Real PG verification for partial observation and independent effective closure."""

# ruff: noqa: F811 - explicit actual upstream fixture registration
from contextlib import ExitStack
from datetime import timedelta

import pytest
from builds.start.test_transactions import import_authority
from projects.test_project_first_plan import accepted, cmd, post
from quality.followup_transactions import fixtures as followup

from . import approved_configuration_continuation_helpers as continuation
from . import formal_fulfillment_chain_helpers as fulfillment
from . import partial_observation_chain_helpers as partial
from . import test_approved_configuration_implementation_chain as upstream
from .test_approved_configuration_continuation_chain import continuation_people, named_root_cause
from .test_approved_configuration_implementation_chain import (  # noqa: F401
    accepted_work,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)


@pytest.mark.parametrize("launch_work", [{"window_minutes": 45, "fact_minutes": 60}], indirect=True)
def test_partial_actual_observation_keeps_independent_named_review_unknown(
    quality_work, monkeypatch
):
    work = quality_work
    continuation_people(work)
    with ExitStack() as cleanup:
        fact = partial.prepare_partial_observation_entrance(work, cleanup)

        def observe_after_continuation(fixed, basis, implementations, engineering, manufacturing):
            continued = continuation.continue_after_implementations(
                fixed,
                basis,
                implementations,
                engineering,
                manufacturing,
                monkeypatch,
                cleanup=cleanup,
                executor=fixed.setup,
                test_executor=fixed.retest_executor,
                test_person_resource=fixed.retest_person_resource,
                independent_reviewer=fixed.independent_reviewer,
                raw_value="10.0000",
            )
            assert fixed.setup.engine._pdos_capa_fact_runtime.host.owner is fact
            candidate = partial.record_mapped_candidate(fixed, continued)
            rule_ref = fulfillment.publish_current_rule(fixed, continued)
            observation = partial.record_partial_observation(fixed, continued, rule_ref, cavity="A")
            review = partial.record_named_review(
                fixed, continued, candidate, rule_ref, observation
            )
            return observation, review

        observation, review = upstream.run_approved_configuration_implementations(
            work, after_issue=named_root_cause, continuation=observe_after_continuation
        )
        assert observation.fact.executor_id == work.retest_executor.human
        assert review.fact.reviewer_id == work.independent_reviewer.human
        assert review.fact.conclusion == "unknown"


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
@pytest.mark.parametrize("launch_work", [{"window_minutes": 45, "fact_minutes": 60}], indirect=True)
def test_late_root_then_applicable_review_and_independent_close(quality_work, monkeypatch):
    work = quality_work
    continuation_people(work)
    reviewer = work.independent_reviewer
    operation = "quality.capa.effectiveness.decide"
    for kind in ("duty", "qualification"):
        import_authority(
            work,
            "quality",
            kind,
            subject_id=str(reviewer.human),
            operations=[operation],
            external_id=f"late-root-close-{work.build_id}-{kind}",
        )
    with ExitStack() as cleanup:
        partial.prepare_partial_observation_entrance(work, cleanup)

        def decide_late(completion):
            row = completion.issue
            assert (
                row.status == "awaiting_verification" and row.issue_snapshot["root_cause"] is None
            )
            premature = cmd(
                reviewer,
                operation,
                {
                    "issue_id": str(row.issue_id),
                    "expected_issue_revision": row.revision,
                    "outcome": "effective",
                    "text": "Cannot verify before a root cause",
                    "evidence": [{"kind": "review", "id": str(row.id), "revision": 1}],
                },
            )
            denied = post(reviewer, premature, True)
            assert denied.status_code == 409 and denied.json()["code"] == "VALIDATION_FAILED"
            work.root_source = work.hypothesis_source
            accepted(work.quality, followup.root_command(work))
            decided = followup.fixed_issue(work)
            assert decided.issue_snapshot["capa"] == row.issue_snapshot["capa"]
            return decided

        def verify(fixed, basis, implementations, engineering, manufacturing):
            continued = continuation.continue_after_implementations(
                fixed,
                basis,
                implementations,
                engineering,
                manufacturing,
                monkeypatch,
                cleanup=cleanup,
                executor=fixed.setup,
                test_executor=fixed.retest_executor,
                test_person_resource=fixed.retest_person_resource,
                independent_reviewer=reviewer,
                raw_value="10.0000",
                after_completion=decide_late,
                cavities=("A",),
                execution_window=timedelta(minutes=20),
            )
            candidate = partial.record_mapped_candidate(fixed, continued)
            rule = fulfillment.publish_current_rule(fixed, continued, run_window=True)
            observation = partial.record_partial_observation(
                fixed, continued, rule, full_window=True
            )
            review = partial.record_named_review(
                fixed, continued, candidate, rule, observation, applicable=True
            )
            row = followup.fixed_issue(fixed)
            choices = reviewer.client.get(
                f"/v1/categories/{reviewer.category}/products/{reviewer.product}"
                f"/projects/{row.project_id}/capa-effectiveness",
                headers=reviewer.headers,
            )
            assert choices.status_code == 200, choices.text
            choice = next(v for v in choices.json()["items"] if v["issue_id"] == str(row.issue_id))
            assert any(
                v["id"] == str(review.fact.ref.id) and v["conclusion"] == "applicable"
                for v in choice["reviews"]
            )
            receipt, _ = accepted(
                reviewer,
                cmd(
                    reviewer,
                    operation,
                    {
                        "issue_id": str(row.issue_id),
                        "expected_issue_revision": row.revision,
                        "outcome": "effective",
                        "text": "Passed the independent retest for the affected dimension",
                        "evidence": [
                            {
                                "kind": "review",
                                "id": str(review.fact.ref.id),
                                "revision": review.fact.ref.revision,
                            }
                        ],
                    },
                ),
            )
            assert receipt["operation"] == operation
            closed = followup.fixed_issue(fixed)
            assert (
                closed.status == "closed"
                and closed.issue_snapshot["capa"]["effectiveness"]["result"] == "effective"
            )

        upstream.run_approved_configuration_implementations(
            work, continuation=verify, observation_period=timedelta(seconds=1)
        )
