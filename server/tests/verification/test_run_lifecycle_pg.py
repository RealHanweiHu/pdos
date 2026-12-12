"""P277 B-14/B-16 production command paths, backed by the marked PG fixture."""

from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from time import sleep
from uuid import uuid4

import pytest
from builds.start.test_transactions import import_authority
from projects.activity_pg.test_activity import assert_activity_receipts
from projects.test_project_first_plan import accepted, cmd, post
from sqlalchemy import select, text

from pdos_next.core import clock
from pdos_next.core.database import tenant_session
from pdos_next.domain.builds.operational_facts.models import ResourceOccupancy
from verification.handoff import fixtures as handoff
from verification.handoff.fixtures import handoff_work  # noqa: F401
from verification.launch import fixtures as launch
from verification.launch.fixtures import (  # noqa: F401
    accepted_work,
    known_configuration,
    launch_work,
    operational_work,
    ready_work,
)
from verification.launch.test_multi_run_chain import (  # noqa: F401 - multi_work is a pytest fixture
    launch_command,
    multi_work,
    prepare_run,
    report,
)
from verification.results import fixtures as results


def void(work, rev):
    return cmd(
        work.quality,
        "test.run.void",
        {
            "run_id": str(work.binding.run_id),
            "expected_run_revision": rev,
            "reason": "实验室停止本次运行，另排窗口",
        },
    )


def test_expired_planned_run_can_be_voided_and_replanned(multi_work, monkeypatch):  # noqa: F811
    w = multi_work
    coverage = w.accepted_request["accepted_coverage"]
    old = prepare_run(w, coverage, monkeypatch)
    accepted(w.quality, launch_command(old, "test.run.plan"))
    later = old.binding.window.finish + timedelta(seconds=1)
    monkeypatch.setattr(clock, "_clock", ContextVar("missed_window", default=lambda: later))
    accepted(w.quality, void(old, 1))
    assert results.current_rows(old).run.status == "voided"
    replacement = prepare_run(w, coverage, monkeypatch)
    plan = launch_command(replacement, "test.run.plan")
    plan["payload"]["replaces_voided_run_id"] = str(old.binding.run_id)
    accepted(w.quality, plan)
    assert results.current_rows(replacement).run.status == "planned"
    assert launch.fixed_run(replacement)["replaces_voided_run_id"] == str(old.binding.run_id)


def run_holds(work):
    setup = work.setup
    with tenant_session(
        setup.engine, setup.tenant, actor_id=work.quality.human, category_id=setup.category
    ) as session:
        resources = list(
            session.scalars(
                select(ResourceOccupancy.resource_id).where(
                    ResourceOccupancy.test_run_id == work.binding.run_id
                )
            )
        )
        assert resources
        samples = [pair.sample.id for pair in work.binding.pairs]
        return {
            kind: session.scalar(
                text(
                    "select physical_capacity_summary(:t,:c,:p,:kind,"
                    "CAST(:ids AS uuid[]),NULL,'test_run')"
                ),
                dict(t=setup.tenant, c=setup.category, p=setup.product, kind=kind, ids=ids),
            )
            for kind, ids in (("resource", resources), ("sample", samples))
        }


def test_running_abort_has_invalid_current_result(launch_work, monkeypatch):  # noqa: F811
    w = launch_work
    launch.started(w, monkeypatch)
    before = run_holds(w)
    assert before["resource"] and before["sample"]
    receipt, _ = accepted(w.quality, void(w, 2))
    assert_activity_receipts(w.quality, w.config["project"], [receipt])
    after = run_holds(w)
    assert after["resource"] == []
    assert after["sample"] == [hold for hold in before["sample"] if hold["destructive"]]
    run = results.current_rows(w).run
    assert run.status == "voided" and run.result == "invalid"
    assert run.actual_start and run.final_result is None


def test_reoffer_reduces_returned_scope_and_completes(multi_work, monkeypatch):  # noqa: F811
    w = multi_work
    old = w.accepted_request
    chosen = old["accepted_coverage"]
    offer = handoff.handoff(w, coverage=chosen)
    offer["payload"]["samples"] = [
        sample for sample in offer["payload"]["samples"] if sample["id"] == chosen[0]["sample_id"]
    ]
    denied = post(w.engineer, offer, True)
    assert denied.status_code == 422 and denied.json()["detail"]["reason"] == "INVALID_COVERAGE"
    offer["payload"]["accept_reduced_scope"] = True
    accepted(w.engineer, offer)
    fixed = handoff.current(w)
    assert fixed["returns"] == old["returns"] and fixed["acceptances"] == old["acceptances"]
    run = prepare_run(w, chosen, monkeypatch)
    accepted(w.quality, launch_command(run, "test.run.plan"))
    launch.advance_clock(run, monkeypatch)
    accepted(w.quality, launch_command(run, "test.run.start"))
    accepted(
        w.quality, results.command(run, "test.results.import", captured=report(run), final=True)
    )
    assert results.current_rows(run).request.status == "reported"


def test_reoffer_replaces_returned_sample_and_completes(multi_work, monkeypatch):  # noqa: F811
    w = multi_work
    old = w.accepted_request
    original = old["accepted_coverage"]
    returned = next(pair for pair in old["offered_coverage"] if pair not in original)
    discarded = next(sample for sample in w.samples if sample["id"] == returned["sample_id"])
    planned = {**w.config, "build": {"subject_id": w.build_id}}
    lot, _ = accepted(
        w.setup,
        handoff.output_command(
            w.setup,
            planned,
            {"subject_id": discarded["actual_configuration_id"]},
            units=1,
            observation={
                "system": "Replacement lot",
                "nature": "synthetic",
                "external_id": str(uuid4()),
                "occurred_at": clock.now().isoformat(),
            },
        ),
    )
    allocation, _ = accepted(
        w.setup,
        handoff.allocation_command(
            w.setup, planned, lot, samples=[{"label": str(uuid4()), "cavity": discarded["cavity"]}]
        ),
    )
    sample = next(
        row
        for row in handoff.execution_view(w.setup)["samples"]
        if row["allocation_id"] == allocation["subject_id"]
    )
    handoff.readiness(w, sample)
    method = handoff.actual_method(w)
    method["payload"]["assessments"] = [
        row for row in method["payload"]["assessments"] if row["sample"]["id"] == sample["id"]
    ]
    accepted(w.quality, method)
    new_pair = {"sample_id": sample["id"], "item_id": returned["item_id"]}
    scope = [*original, new_pair]
    offer = handoff.handoff(w, coverage=scope)
    offer["payload"]["samples"] = [
        s for s in offer["payload"]["samples"] if s["id"] != discarded["id"]
    ]
    accepted(w.engineer, offer)
    accepted(
        w.quality, handoff.handoff(w, operation="verification.handoff.accept", coverage=[new_pair])
    )
    current = handoff.current(w)
    assert current["acceptances"][0] == old["acceptances"][0]
    assert current["returns"] == old["returns"]
    run = prepare_run(w, scope, monkeypatch)
    accepted(w.quality, launch_command(run, "test.run.plan"))
    launch.advance_clock(run, monkeypatch)
    accepted(w.quality, launch_command(run, "test.run.start"))
    accepted(
        w.quality, results.command(run, "test.results.import", captured=report(run), final=True)
    )
    assert results.current_rows(run).request.status == "reported"


def test_reported_request_retest_supersedes_only_its_pair(multi_work, monkeypatch):  # noqa: F811
    w = multi_work
    offered = w.accepted_request["offered_coverage"]
    chosen = w.accepted_request["accepted_coverage"]
    remaining_pairs = [pair for pair in offered if pair not in chosen]
    accepted(
        w.quality,
        handoff.handoff(w, operation="verification.handoff.accept", coverage=remaining_pairs),
    )
    run = prepare_run(w, offered, monkeypatch, duration=timedelta(seconds=60))
    accepted(w.quality, launch_command(run, "test.run.plan"))
    launch.advance_clock(run, monkeypatch)
    accepted(w.quality, launch_command(run, "test.run.start"))
    accepted(
        w.quality, results.command(run, "test.results.import", captured=report(run), final=True)
    )
    assert results.current_rows(run).request.status == "reported"

    # Reuse an intact sample after the first reservation's declared window.
    remaining = (run.binding.window.finish - datetime.now(UTC)).total_seconds()
    if remaining > 0:
        sleep(remaining)
    retest = prepare_run(w, chosen, monkeypatch)
    accepted(w.quality, launch_command(retest, "test.run.plan"))
    launch.advance_clock(retest, monkeypatch)
    accepted(w.quality, launch_command(retest, "test.run.start"))
    accepted(
        w.quality,
        results.command(
            retest, "test.results.import", captured=report(retest, raw_value="100.0000"), final=True
        ),
    )
    assert results.current_rows(retest).request.status == "reported"
    assert results.current_rows(run).run.result == "pass"
    retained = results.listing(run)["current_pair_results"]
    assert [(pair["sample_id"], pair["result"]) for pair in retained] == [
        (remaining_pairs[0]["sample_id"], "pass")
    ]
    current = results.listing(retest)["current_pair_results"]
    assert [(p["run_id"], p["result"]) for p in current] == [(str(retest.binding.run_id), "fail")]


def test_same_pair_cannot_be_planned_twice_while_active(multi_work, monkeypatch):  # noqa: F811
    w = multi_work
    scope = w.accepted_request["accepted_coverage"]
    first = prepare_run(w, scope, monkeypatch)
    accepted(w.quality, launch_command(first, "test.run.plan"))
    second = prepare_run(w, scope, monkeypatch)
    denied = post(w.quality, launch_command(second, "test.run.plan"), True)
    assert denied.status_code == 409 and denied.json()["detail"]["reason"] == "TEST_PAIR_ACTIVE"


def revoke_original_qualification(w):
    prior = w.credentials["engineering", "qualification"]
    import_authority(
        w,
        "engineering",
        "qualification",
        state="revoked",
        previous_id=prior["subject_id"],
        expected_previous_revision=prior["subject_revision"],
    )


def test_lapsed_original_build_signer_allows_sample_plan(launch_work):  # noqa: F811
    revoke_original_qualification(launch_work)
    launch.planned(launch_work)


@pytest.mark.parametrize("lapse", ["revoked", "expired"])
def test_lapsed_original_build_signer_allows_handoff_offer(handoff_work, monkeypatch, lapse):  # noqa: F811
    w = handoff_work
    accepted(w.quality, handoff.actual_method(w))
    offer = handoff.handoff(w)
    if lapse == "revoked":
        revoke_original_qualification(w)
    else:
        # The named build authorization expires at +25 minutes. The separately
        # granted present-day duty of the person offering samples lasts until +40.
        after_end = w.at + timedelta(minutes=26)
        monkeypatch.setattr(
            clock, "_clock", ContextVar("past_build_authorization", default=lambda: after_end)
        )
    accepted(w.engineer, offer)
    assert handoff.current(w)["status"] == "offered"


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_handoff_of_produced_samples_respects_named_end(handoff_work, status):  # noqa: F811
    w = handoff_work
    accepted(w.quality, handoff.actual_method(w))
    accepted(
        w.setup,
        cmd(
            w.setup,
            "build.end",
            {
                "build_id": w.build_id,
                "expected_build_revision": 1,
                "status": status,
                "reason": "样件产出后由试制负责人登记轮次终态",
            },
        ),
    )
    offer = handoff.handoff(w)
    if status == "completed":
        accepted(w.engineer, offer)
        assert handoff.current(w)["status"] == "offered"
    else:
        denied = post(w.engineer, offer, True)
        assert (
            denied.status_code == 409
            and denied.json()["detail"]["reason"] == "ACTUAL_SAMPLE_REQUIRED"
        )
