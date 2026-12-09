"""The shared reader preserves fixed launch history and keeps results unconnected."""

from copy import deepcopy

import pytest

from pdos_next.core.error_catalog import REASONS
from pdos_next.core.service import digest
from pdos_next.domain.verification.preparation.service import _snapshot
from pdos_next.errors import DomainError
from verification.launch.test_pure import (
    started,
    work,  # noqa: F401
)
from verification.test_handoff_common import documented, row_for


def launch_row(request, operation):
    row = row_for(documented(request))
    row.operation = operation
    return row


def test_common_reader_keeps_scheduled_and_running_history(work):  # noqa: F811
    # P269 retired the promise command; a request scheduled by an old promise stays readable.
    start = started(work).request.timeline.actual_start
    planned_request = work.recorded[0].request
    old = planned_request.model_copy(
        update={
            "status": "scheduled",
            "revision": planned_request.revision + 1,
            "timeline": planned_request.timeline.model_copy(update={"promised_start": start}),
        }
    )
    scheduled = launch_row(old, "verification.schedule.promise")
    fixed_scheduled = deepcopy(scheduled.request_snapshot)
    assert _snapshot(scheduled).status == "scheduled"
    assert _snapshot(scheduled).timeline.actual_start is None
    # Repeated reads leave the fixed promise and its empty actual-start clock intact.
    _snapshot(scheduled)
    assert scheduled.request_snapshot == fixed_scheduled


def test_common_reader_accepts_running_only_with_matching_start_operation(work):  # noqa: F811
    mutation = started(work)
    row = launch_row(mutation.request, "test.run.start")
    loaded = _snapshot(row)
    assert loaded.status == "executing"
    # P269: started from accepted without a promise; an old promise clock stays allowed.
    assert loaded.timeline.promised_start is None and loaded.timeline.actual_start is not None
    with_old_promise = mutation.request.model_copy(
        update={
            "timeline": mutation.request.timeline.model_copy(
                update={"promised_start": mutation.request.timeline.actual_start}
            )
        }
    )
    assert _snapshot(launch_row(with_old_promise, "test.run.start")).status == "executing"
    # S2 multi-run contract (10-17, P13): a running request may still receive later
    # samples, so handoff.accept/return can write an executing version.
    row.operation = "verification.handoff.accept"
    assert _snapshot(row).status == "executing"
    row.operation = "verification.handoff.offer"
    with pytest.raises(DomainError) as error:
        _snapshot(row)
    assert error.value.reason == "INTEGRITY_MISMATCH"
    assert error.value.code == REASONS["INTEGRITY_MISMATCH"]


@pytest.mark.parametrize("clock", ["preliminary_result", "final_result", "disposed"])
def test_launch_cannot_smuggle_result_or_disposition_through_shared_reader(work, clock):  # noqa: F811
    request = documented(started(work).request)
    request = request.model_copy(
        update={
            "timeline": request.timeline.model_copy(update={clock: request.timeline.actual_start})
        }
    )
    row = launch_row(request, "test.run.start")
    row.snapshot_sha256 = digest(request.model_dump(mode="json"))
    if clock == "preliminary_result":
        # S2 multi-run contract (10-17, P13): a later Run's start keeps the request's
        # earlier preliminary-result clock; only final result/disposition stay barred.
        assert _snapshot(row).timeline.preliminary_result == request.timeline.actual_start
        return
    with pytest.raises(DomainError) as error:
        _snapshot(row)
    assert error.value.reason == "INTEGRITY_MISMATCH"
    assert error.value.code == REASONS["INTEGRITY_MISMATCH"]


@pytest.mark.parametrize("clock", ["actual_start"])
def test_running_history_cannot_lose_its_required_clock(work, clock):  # noqa: F811
    request = documented(started(work).request)
    request = request.model_copy(
        update={"timeline": request.timeline.model_copy(update={clock: None})}
    )
    row = launch_row(request, "test.run.start")
    with pytest.raises(DomainError) as error:
        _snapshot(row)
    assert error.value.reason == "INTEGRITY_MISMATCH"
    assert error.value.code == REASONS["INTEGRITY_MISMATCH"]
