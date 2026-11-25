"""Scheduled renewal of aged-out clean scan receipts (D215), with real PG and API paths.

D757, P193: a renewal that failed (timed out, found the scanner unavailable, or never got
a result) is asked again up to a limit, and a clean reply that came back past its own
budget is scanned again instead of being dropped without a trace.
"""

import time
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from originals.test_original_security import (
    download,
    parsed,
    scan,
    scan_result,
    security_work,  # noqa: F401
    uploaded,
)
from pdos_next.core.database import tenant_session
from pdos_next.core.models import (
    Grant,
    OriginalScanRequest,
    OriginalScanResult,
    OriginalSecurity,
    Outbox,
    UploadedOriginal,
    now,
)
from pdos_next.evidence_security.types import ScanConfiguration, ScanStatus
from pdos_next.originals.rescan import FAILURE_LIMIT, STALLED_AFTER, rescan_expired
from pdos_next.originals.security import ScanRetry, configure, scan_requested, view
from pdos_next.workflows.worker import Activities


@pytest.fixture
def rescan_work(security_work):  # noqa: F811
    return security_work


def age_scan(work, original_id, hours):
    """Make the current receipt look `hours` old: shift its request and result times."""
    with Session(work.setup.admin) as session, session.begin():
        session.execute(text("SET LOCAL session_replication_role = replica"))
        state = session.scalar(
            select(OriginalSecurity).where(OriginalSecurity.original_id == original_id)
        )
        request = session.get(OriginalScanRequest, state.current_request_id)
        result = session.scalar(
            select(OriginalScanResult).where(OriginalScanResult.request_id == request.id)
        )

        def earlier(value):
            from datetime import datetime

            return (datetime.fromisoformat(value) - timedelta(hours=hours)).isoformat()

        request.binding = {
            **request.binding, "requested_at": earlier(request.binding["requested_at"]),
        }
        result.result = {
            **result.result,
            "started_at": earlier(result.result["started_at"]),
            "completed_at": earlier(result.result["completed_at"]),
        }


def security(work, original_id, principal=None):
    principal = principal or work.setup.human
    with tenant_session(
        work.setup.engine, work.setup.tenant, actor_id=principal, requester_id=principal,
        category_id=work.setup.category,
    ) as session:
        original = session.get(UploadedOriginal, original_id)
        ctx = replace(work.setup.ctx, actor_id=principal, requester_id=principal)
        return view(session, original, ctx)


def current_request(work, original_id):
    with Session(work.setup.admin) as session:
        return session.scalar(
            select(OriginalSecurity.current_request_id).where(
                OriginalSecurity.original_id == original_id
            )
        )


def rescan(work):
    return rescan_expired(work.setup.engine, work.setup.dispatch, work.setup.tenant)


def scanned(work, request_id, **options):
    reference = {
        "category_id": str(work.setup.category),
        "actor_id": str(work.setup.human),
        "requester_id": str(work.setup.human),
        "tenant_id": str(work.setup.tenant),
        "product_id": str(work.setup.product),
        "subject_id": str(request_id),
    }
    return scan_requested(work.setup.engine, reference, **options)


def activity_scan(work, request_id, attempt):
    """The worker's scan activity at ``attempt`` of the workflow's three (SecureOriginal)."""
    environment = ActivityEnvironment()
    environment.info = replace(
        environment.info, attempt=attempt, retry_policy=RetryPolicy(maximum_attempts=3),
    )
    reference = {
        "category_id": str(work.setup.category),
        "actor_id": str(work.setup.human),
        "requester_id": str(work.setup.human),
        "tenant_id": str(work.setup.tenant),
        "product_id": str(work.setup.product),
        "subject_id": str(request_id),
    }
    return environment.run(Activities(work.setup.engine, work.store).scan, reference)


def short_budget(work, seconds=0.5):
    """Scan under a policy whose time budget a short sleep can overrun."""
    configuration = work.runtime.configuration
    limits = replace(configuration.policy.limits, timeout_seconds=seconds)
    configure(work.setup.engine, replace(work.runtime, configuration=ScanConfiguration(
        configuration.scanner, replace(configuration.policy, limits=limits),
    )))


def asleep_mid_scan(work):
    work.scanner.before_reply = lambda _request: time.sleep(0.7)


def results(work, request_id):
    with Session(work.setup.admin) as session:
        return session.scalars(
            select(OriginalScanResult.status).where(OriginalScanResult.request_id == request_id)
        ).all()


def age_request(work, request_id, delta):
    with Session(work.setup.admin) as session, session.begin():
        session.execute(text("SET LOCAL session_replication_role = replica"))
        request = session.get(OriginalScanRequest, request_id)
        request.created_at -= delta


def long_grants(work, *principals):
    with Session(work.setup.admin) as session, session.begin():
        for row in session.scalars(
            select(Grant).where(Grant.principal_id.in_(principals))
        ):
            row.expires_at = now() + timedelta(days=3)


def test_aged_out_clean_original_is_rescanned_and_citable_again(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 23)
    assert rescan(work)["requested"] == 0  # Still valid: nothing to renew.
    age_scan(work, original, 2)
    before = security(work, original)
    assert before["state"] == "stale"
    assert before["reasons"] == ["SCAN_EXPIRED", "RESCAN_SCHEDULED"]
    assert download(work, original).json()["code"] == "SOURCE_UNAVAILABLE"
    old_request = current_request(work, original)

    result = rescan(work)

    assert result["requested"] == 1 and result["failed"] == 0
    request_id = current_request(work, original)
    assert request_id != old_request
    with Session(work.setup.admin) as session:
        request = session.get(OriginalScanRequest, request_id)
        assert request.requester_id == work.setup.human
        assert session.scalar(
            select(Outbox.type).where(Outbox.subject_id == request_id)
        ) == "original.scan_requested"
    # In flight: shown as scanning, and a second pass does not ask again.
    assert security(work, original)["state"] == "scanning"
    assert rescan(work)["requested"] == 0
    assert scanned(work, request_id)["status"] == "clean"
    after = security(work, original)
    assert after["state"] == "clean" and after["reasons"] == []
    assert download(work, original).status_code == 200
    assert rescan(work) == {"requested": 0, "current": 0, "failed": 0, "failures": {}}


def test_failed_renewal_is_asked_again_until_the_limit(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 25)
    work.scanner.status = ScanStatus.UNAVAILABLE
    for attempt in range(1, FAILURE_LIMIT + 1):
        assert rescan(work)["requested"] == 1
        assert scanned(work, current_request(work, original))["status"] == "unavailable"
        failed = security(work, original)
        assert failed["state"] == "scan_failed"
        assert failed["scan"]["error_code"] == "SYNTHETIC_UNAVAILABLE"
        expected = "RESCAN_SCHEDULED" if attempt < FAILURE_LIMIT else "RESCAN_LIMIT_REACHED"
        assert failed["reasons"] == ["SYNTHETIC_UNAVAILABLE", expected]
    # At the limit it waits for a person, who can still ask again.
    last = current_request(work, original)
    assert rescan(work)["requested"] == 0
    assert current_request(work, original) == last
    assert failed["capabilities"]["scan"] is True
    work.scanner.status = ScanStatus.CLEAN
    request = scan(work, original, expected_epoch=failed["epoch"])
    assert scan_result(work, request)["status"] == "clean"
    assert security(work, original)["state"] == "clean"
    assert download(work, original).status_code == 200


def test_timed_out_renewal_is_listed_again_and_renews(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 25)
    assert rescan(work)["requested"] == 1
    work.scanner.status = ScanStatus.TIMEOUT
    assert scanned(work, current_request(work, original))["status"] == "timeout"
    assert security(work, original)["reasons"] == ["SYNTHETIC_TIMEOUT", "RESCAN_SCHEDULED"]
    work.scanner.status = ScanStatus.CLEAN
    assert rescan(work)["requested"] == 1
    assert scanned(work, current_request(work, original))["status"] == "clean"
    assert security(work, original)["state"] == "clean"
    assert download(work, original).status_code == 200


def test_infected_renewal_is_never_asked_again_automatically(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 25)
    assert rescan(work)["requested"] == 1
    work.scanner.status = ScanStatus.INFECTED
    assert scanned(work, current_request(work, original))["status"] == "infected"
    assert rescan(work)["requested"] == 0


def test_renewal_without_a_result_is_asked_again_once_it_stalls(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 25)
    assert rescan(work)["requested"] == 1
    stalled = current_request(work, original)  # Its scan never reports back.
    assert rescan(work)["requested"] == 0  # Still in flight.
    shown = security(work, original)
    assert shown["state"] == "scanning" and shown["reasons"] == ["SCAN_REQUIRED"]
    age_request(work, stalled, STALLED_AFTER + timedelta(minutes=1))
    assert security(work, original)["reasons"] == ["SCAN_REQUIRED", "RESCAN_SCHEDULED"]
    assert rescan(work)["requested"] == 1
    fresh = current_request(work, original)
    assert fresh != stalled
    assert scanned(work, fresh)["status"] == "clean"
    assert security(work, original)["state"] == "clean"


def test_clean_reply_past_its_budget_is_scanned_again(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    short_budget(work)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 25)
    assert rescan(work)["requested"] == 1
    request = current_request(work, original)
    asleep_mid_scan(work)
    with pytest.raises(ApplicationError) as raised:
        activity_scan(work, request, attempt=1)
    assert raised.value.type == "SCAN_BUDGET_EXPIRED" and not raised.value.non_retryable
    assert results(work, request) == []  # Nothing kept from the late reply.
    work.scanner.before_reply = None
    assert activity_scan(work, request, attempt=2)["status"] == "clean"
    assert security(work, original)["state"] == "clean"
    assert download(work, original).status_code == 200


def test_late_clean_reply_on_the_last_attempt_is_kept_as_a_timeout_with_its_reason(
    rescan_work,
):
    work = rescan_work
    long_grants(work, work.setup.human)
    short_budget(work)
    original = uploaded(work)
    parsed(work, original)
    age_scan(work, original, 25)
    assert rescan(work)["requested"] == 1
    request = current_request(work, original)
    asleep_mid_scan(work)
    with pytest.raises(ScanRetry):
        scanned(work, request, final_attempt=False)
    assert activity_scan(work, request, attempt=3)["status"] == "timeout"
    assert results(work, request) == ["timeout"]
    shown = security(work, original)
    # The kept receipt still carries its late times, so the gate reads it as stale.
    assert shown["state"] == "stale"
    assert shown["reasons"] == ["SCAN_BUDGET_EXPIRED", "RESCAN_SCHEDULED"]
    assert shown["scan"]["error_code"] == "SCAN_BUDGET_EXPIRED"
    assert download(work, original).json()["code"] == "SOURCE_UNAVAILABLE"
    # The next hourly pass asks again; on time, it is clean and citable.
    work.scanner.before_reply = None
    assert rescan(work)["requested"] == 1
    assert scanned(work, current_request(work, original))["status"] == "clean"
    assert security(work, original)["state"] == "clean"


def test_requester_without_access_is_shown_instead_of_silently_skipped(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.peer)
    with Session(work.setup.admin) as session, session.begin():
        grant = session.scalar(select(Grant).where(Grant.principal_id == work.setup.human))
        grant.expires_at = now() + timedelta(seconds=6)
        expires = grant.expires_at
    original = uploaded(work, visibility="category")
    parsed(work, original)
    age_scan(work, original, 25)
    time.sleep(max(0.0, (expires - now()).total_seconds()) + 0.5)
    shown = security(work, original, work.setup.peer)
    assert shown["state"] == "stale"
    assert shown["reasons"] == ["SCAN_EXPIRED", "RESCAN_REQUESTER_UNAVAILABLE"]
    result = rescan(work)
    assert result["requested"] == 0 and result["failed"] == 1
    assert current_request(work, original) is not None


def test_scanner_update_renews_receipts_made_under_the_old_configuration(rescan_work):
    work = rescan_work
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    changed = replace(
        work.runtime,
        configuration=ScanConfiguration(
            replace(work.runtime.configuration.scanner, rules_version="fixture-rules@2"),
            work.runtime.configuration.policy,
        ),
    )
    configure(work.setup.engine, changed)
    shown = security(work, original)
    assert shown["reasons"] == ["SCANNER_CONFIGURATION_CHANGED", "RESCAN_SCHEDULED"]
    assert rescan(work)["requested"] == 1
    assert scanned(work, current_request(work, original))["status"] == "clean"
    assert security(work, original)["state"] == "clean"
    assert download(work, original).status_code == 200


def test_candidate_references_need_the_dispatch_grant_and_the_matching_tenant(rescan_work):
    work = rescan_work
    statement = text(
        "SELECT original_id FROM original_rescan_candidates(:t,:at,'{}'::jsonb,'{}'::jsonb,"
        "3,:at,NULL,NULL,10)"
    )
    long_grants(work, work.setup.human)
    original = uploaded(work)
    parsed(work, original)
    values = {"t": work.setup.tenant, "at": now()}
    with tenant_session(work.setup.dispatch, work.setup.tenant) as session:
        assert session.execute(statement, values).scalars().all() == [UUID(str(original))]
    with tenant_session(work.setup.dispatch, work.setup.other_tenant) as session:
        assert session.execute(statement, values).scalars().all() == []
    with Session(work.setup.admin) as session:
        for role in ("pdos_next_app", "pdos_agent", "pdos_next_auth"):
            assert not session.scalar(
                text(
                    "SELECT has_function_privilege(:role,'public.original_rescan_candidates("
                    "uuid,timestamptz,jsonb,jsonb,integer,timestamptz,timestamptz,uuid,integer)',"
                    "'EXECUTE')"
                ),
                {"role": role},
            )
