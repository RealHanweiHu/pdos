"""Named category grants, using only production authority entry points."""

from copy import copy, deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import bindparam, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session
from verification.preparation.fixtures import create_command, created
from verification.test_verification_execution import payload, reference, saved
from verification.test_verification_execution import verification_work as verification_work

from builds.test_build_execution import actual, lot, planned  # noqa: F401 -- pytest fixtures
from builds.test_builds import configuration, definition, project  # noqa: F401 -- pytest fixtures
from pdos_next.core.agent_records import TenantAdministrator
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Category, Grant, Principal, now
from pdos_next.domain.builds.professional_authority import grants, service, signature_watermarks
from tests.d47_support import (
    command,
    confirmed,
    headers_for,
    person,
    post,
    preview,
    project_purpose,
    shared_configuration,
    team,
)
from tests.engineering.test_interfaces_pg import create as create_interface

OP = "build.engineering.authorize"
PURPOSE = "EVT pressure verification"


def record(setup, subject, kind, **changes):
    payload = {
        "subject_id": str(subject),
        "kind": kind,
        "role": "engineering",
        "operations": [OP],
        "purposes": [PURPOSE],
        "valid_from": (now() - timedelta(days=1)).isoformat(),
        "valid_until": (now() + timedelta(minutes=15)).isoformat(),
        "reason": "Approved for EVT pressure verification",
        **changes,
    }
    return {**command(setup, "professional.grant.record", payload), "product_id": None}


@pytest.mark.parametrize("all_purposes", [False, True], ids=["explicit", "wildcard"])
def test_administrator_records_and_revokes_under_core_t2(setup, all_purposes):
    admin = person(setup, "Tenant administrator")
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=admin.id))
        s.execute(
            update(Grant)
            .where(Grant.category_id == setup.category, Grant.principal_id == admin.id)
            .values(can_write=False)
        )
    duty = record(setup, setup.human, "duty")
    assert post(setup, duty, admin.headers).json()["code"] == "NAMED_DECISION_REQUIRED"
    config = shared_configuration(setup)
    config.setup_human = setup.human
    project_id = UUID(config.project)
    project_use = project_purpose(setup, project_id)
    interface_op = "engineering.interface.update"
    team(setup, project_id, {setup.human: ["project_manager"], setup.peer: ["electronics"]})
    interface_command = create_interface(setup, config)
    assert preview(setup, interface_command).json()["code"] == "QUALIFICATION_REQUIRED"
    for kind in ("duty", "qualification"):
        cmd = record(
            setup,
            setup.human,
            kind,
            operations=[OP, interface_op],
            purposes=["*"] if all_purposes else [PURPOSE, project_use],
        )
        receipt, shown = confirmed(setup, cmd, admin.headers)
        assert shown["write_tier"] == "T2" and receipt["operation"] == cmd["operation"]
    response = setup.client.get(
        f"/v1/categories/{setup.category}/professional-grants", headers=setup.headers
    )
    assert response.status_code == 200
    grants = response.json()["grants"]
    assert {g["kind"] for g in grants} == {"duty", "qualification"}
    assert all(
        g["granted_by_name"] == "Tenant administrator" and not g["self_granted"] for g in grants
    )

    def assess(at, operation=OP, purpose=PURPOSE, **kwargs):
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
        ) as s:
            return service.assess(
                s, setup.ctx, setup.product, project_id, operation, purpose, at, **kwargs
            )

    def recheck(snapshot, at, **options):
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
        ) as s:
            return service.recheck_snapshot(
                s, setup.ctx, setup.product, project_id, snapshot, at, **options
            )

    receipt, _ = confirmed(setup, interface_command)
    assert receipt["operation"] == interface_op
    snapshot = assess(now(), write=True)
    assert snapshot["authorized"] and snapshot["qualified"] and not snapshot["synthetic"]
    assert recheck(snapshot, now())["current"]
    assert assess(now(), purpose="Unlisted purpose")["authorized"] is all_purposes
    assert service.authority_time_current(snapshot, now())
    assert not service.authority_time_current(snapshot, now() + timedelta(minutes=25))
    assert all(
        not signature_watermarks._time_current(ref, snapshot, now() + timedelta(minutes=25))
        for ref in snapshot["fact_refs"]
    )
    assert not assess(now(), operation="release.engineering.approve")["authorized"]
    expired = assess(now() + timedelta(minutes=25))
    assert not expired["authorized"]
    assert "PROFESSIONAL_FACT_EXPIRED" in expired["reason_codes"]
    assert "PROFESSIONAL_ACCESS_EXPIRED" not in expired["reason_codes"]
    assert not recheck(snapshot, now() + timedelta(minutes=25))["current"]
    other = copy(setup)
    other.category = uuid4()
    other.ctx = replace(setup.ctx, category_id=other.category)
    with Session(setup.admin) as s, s.begin():
        s.add(
            Category(
                id=other.category,
                tenant_id=setup.tenant,
                owner_id=setup.human,
                name="Separate category",
                purpose=PURPOSE,
            )
        )
        s.flush()
        for principal in (setup.human, setup.peer):
            s.add(
                Grant(
                    category_id=other.category,
                    tenant_id=setup.tenant,
                    principal_id=principal,
                    can_write=True,
                )
            )
    other_config = shared_configuration(other)
    other_config.setup_human = setup.human
    team(
        other,
        UUID(other_config.project),
        {setup.human: ["project_manager"], setup.peer: ["electronics"]},
    )
    assert (
        preview(other, create_interface(other, other_config)).json()["code"]
        == "QUALIFICATION_REQUIRED"
    )
    assert (
        other.client.get(
            f"/v1/categories/{other.category}/professional-grants", headers=other.headers
        ).json()["grants"]
        == []
    )
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=other.category
    ) as s:
        outside = service.assess(
            s, other.ctx, other.product, UUID(other_config.project), OP, PURPOSE, now(), write=True
        )
        assert not outside["authorized"] and outside["fact_refs"] == []
        for table in ("professional_grants", "professional_grant_current"):
            assert not s.scalar(text(f"SELECT EXISTS (SELECT FROM {table})"))
    target = next(g for g in grants if g["kind"] == "qualification")
    revoke = {
        **command(
            setup,
            "professional.grant.revoke",
            {
                "grant_id": target["id"],
                "expected_revision": 1,
                "reason": "Certificate withdrawn",
            },
        ),
        "product_id": None,
    }
    before = preview(setup, create_interface(setup, config, name="Second interface"))
    assert before.status_code == 200, before.text
    assert preview(setup, revoke, headers_for(setup, setup.peer)).status_code == 403
    assert post(setup, revoke, admin.headers).json()["code"] == "NAMED_DECISION_REQUIRED"
    confirmed(setup, revoke, admin.headers)
    assert post(setup, before.json()["command"]).json()["code"] == "QUALIFICATION_REQUIRED"
    assert not assess(now(), write=True)["authorized"]
    after = setup.client.get(
        f"/v1/categories/{setup.category}/professional-grants", headers=setup.headers
    ).json()["grants"]
    revoked = next(row for row in after if row["id"] == target["id"])
    assert revoked["revision"] == 2 and revoked["state"] == "revoked"
    assert revoked["revoked_reason"] == "Certificate withdrawn"
    assert revoked["reason"] == target["reason"]
    assert not recheck(snapshot, now(), check_applicable_only=True)["current"]
    checked = recheck(snapshot, now())
    assert checked["historical_valid"] and not checked["current"]


def test_database_capture_checks_grant_version_for_wildcard(setup):
    config = shared_configuration(setup)
    for kind in ("duty", "qualification"):
        confirmed(setup, record(setup, setup.peer, kind, purposes=["*"]))
    ctx = replace(setup.ctx, actor_id=setup.peer, requester_id=setup.peer)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
    ) as s:
        at = now()
        snapshot = service.assess(
            s, ctx, setup.product, UUID(config.project), OP, f"EVT {uuid4()}", at
        )
        assert snapshot["authorized"]
        duty = next(ref for ref in snapshot["fact_refs"] if ref["kind"] == "duty")
        policy = {"source_basis": [duty], "id": duty["id"], "revision": duty["revision"]}
        query = text(
            "SELECT capture_authority_time_current(:auth,:at), "
            "quality_capture_time_current(:auth,:policy,:at)"
        ).bindparams(bindparam("auth", type_=JSONB), bindparam("policy", type_=JSONB))

        def checks(auth, when=at):
            return tuple(s.execute(query, {"auth": auth, "policy": policy, "at": when}).one())

        assert checks(snapshot) == (True, True)
        assert checks(snapshot, at + timedelta(hours=1)) == (False, False)
        for field, different in (("id", str(uuid4())), ("issuer_key", "external")):
            changed = deepcopy(snapshot)
            changed["fact_refs"][0][field] = different
            assert checks(changed) == (False, False)


def test_sole_manager_can_self_grant_and_later_administrator_can_revoke(setup, monkeypatch):
    former = person(setup, "Inactive administrator")
    with Session(setup.admin) as s, s.begin():
        s.get(Principal, former.id).active = False
        s.add_all(
            [
                TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human),
                TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.peer, active=False),
                TenantAdministrator(tenant_id=setup.tenant, principal_id=former.id),
            ]
        )
    reason = "Only EVT engineer in this category"
    for kind in ("duty", "qualification"):
        cmd = record(setup, setup.human, kind, purposes=["*"], reason=reason)
        assert post(setup, cmd).json()["code"] == "NAMED_DECISION_REQUIRED"
        receipt, shown = confirmed(setup, cmd)
        assert shown["review"]["self_granted"] is True
        assert receipt["result"]["self_granted"] is True

    def listing():
        response = setup.client.get(
            f"/v1/categories/{setup.category}/professional-grants", headers=setup.headers
        )
        assert response.status_code == 200, response.text
        return response.json()["grants"]

    recorded = listing()
    assert len(recorded) == 2
    assert all(g["self_granted"] is True and g["reason"] == reason for g in recorded)
    config = shared_configuration(setup)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        assert service.assess(
            s, setup.ctx, setup.product, UUID(config.project), OP, "EVT sole engineer", now()
        )["authorized"]
    pending = preview(setup, record(setup, setup.human, "duty"))
    assert pending.status_code == 200
    second = person(setup, "Additional administrator")
    finalize = grants.finalize_receipt

    def add_manager_before_database_write(*args):
        with Session(setup.admin) as s, s.begin():
            s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=second.id))
        finalize(*args)

    # Python approved the same named command. The database must still observe the new manager.
    with monkeypatch.context() as patch:
        patch.setattr(grants, "finalize_receipt", add_manager_before_database_write)
        assert post(setup, pending.json()["command"]).status_code == 403
    assert post(setup, pending.json()["command"]).status_code == 403
    assert preview(setup, record(setup, setup.human, "duty")).status_code == 403
    assert len(listing()) == 2
    qualification = next(g for g in recorded if g["kind"] == "qualification")
    revoke = {
        **command(
            setup,
            "professional.grant.revoke",
            {
                "grant_id": qualification["id"],
                "expected_revision": 1,
                "reason": "Certificate withdrawn",
            },
        ),
        "product_id": None,
    }
    confirmed(setup, revoke, second.headers)
    revoked = next(g for g in listing() if g["id"] == qualification["id"])
    assert revoked["self_granted"] and revoked["state"] == "revoked"
    assert (
        revoked["granted_by"] == str(setup.human)
        and revoked["revoked_by_name"] == "Additional administrator"
    )


def test_self_grant_requires_reason_in_python_and_postgres(setup, monkeypatch):
    for reason in (None, "  \t  "):
        cmd = record(setup, setup.human, "duty", reason=reason)
        if reason is None:
            del cmd["payload"]["reason"]
        assert preview(setup, cmd).status_code == 422
    # Preserve the real named command, confirmation and receipt. Fault only its
    # recorded decision to reach the independent PostgreSQL validation.
    original = grants.semantic
    monkeypatch.setattr(
        grants, "semantic", lambda payload: {**original(payload), "reason": "  \t  "}
    )
    shown = preview(setup, record(setup, setup.human, "duty"))
    assert shown.status_code == 200, shown.text
    refused = post(setup, shown.json()["command"])
    assert refused.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED", refused.text
    rows = setup.client.get(
        f"/v1/categories/{setup.category}/professional-grants", headers=setup.headers
    ).json()
    assert rows["grants"] == []


def test_mixed_grant_purposes_rejected_in_preview(setup):
    cmd = record(setup, setup.peer, "duty", purposes=["*", PURPOSE])
    assert preview(setup, cmd).status_code == 422


def test_grant_refusals_and_table_privileges(setup):
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.peer))
    assert preview(setup, record(setup, setup.human, "duty")).status_code == 403
    assert (
        preview(
            setup, record(setup, setup.peer, "duty"), headers_for(setup, setup.peer)
        ).status_code
        == 403
    )
    outsider = person(setup, "Ordinary member")
    assert preview(setup, record(setup, setup.human, "duty"), outsider.headers).status_code == 403
    assert preview(setup, record(setup, setup.agent, "duty")).status_code == 403
    receipt, _ = confirmed(setup, record(setup, setup.peer, "duty"))
    assert receipt["subject_type"] == "professional_grant"
    with setup.admin.connect() as c:
        assert not c.scalar(
            text(
                "SELECT has_function_privilege('pdos_agent', "
                "'apply_professional_grant(uuid)', 'EXECUTE')"
            )
        )
        for table in ("professional_grants", "professional_grant_current"):
            for role in ("pdos_agent", "pdos_next_app"):
                assert not c.scalar(
                    text("SELECT has_table_privilege(:role,:t,'INSERT,UPDATE,DELETE')"),
                    {"role": role, "t": table},
                )
    for table in ("professional_grants", "professional_grant_current"):
        with pytest.raises(ProgrammingError) as denied, setup.admin.begin() as c:
            c.execute(text("SET LOCAL ROLE pdos_agent"))
            c.execute(text(f"DELETE FROM {table} WHERE false"))
        assert denied.value.orig.sqlstate == "42501"
    # Version immutability and current-pointer provenance also bind the maintenance role.
    for statement in (
        "UPDATE professional_grants SET reason=reason WHERE id=:grant",
        "UPDATE professional_grant_current SET version_id=version_id WHERE id=:grant",
    ):
        with pytest.raises(DBAPIError), setup.admin.begin() as c:
            c.execute(text(statement), {"grant": UUID(receipt["subject_id"])})


def test_engineer_authorizes_formal_verification_for_fixed_prototype(setup, verification_work):
    """An EVT prototype and samples are prepared through the production build commands."""
    data = payload(verification_work, purpose=PURPOSE)
    drawing = reference(verification_work, 2)
    data["items"][0].update(
        method=drawing, criterion={"lower": "9.5", "upper": "10.5", "source": drawing}
    )
    data["documents"][0]["source"] = reference(verification_work, 3)
    _, _, prep = saved(setup, verification_work, data)
    work = SimpleNamespace(setup=setup, preparation=prep)
    assert prep["build_id"] == verification_work["build"]["subject_id"]
    operation = "verification.request.create"
    admin = person(setup, "Verification grant administrator")
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=admin.id))
    cmd = create_command(work)
    refused = post(setup, cmd)
    assert refused.status_code == 403, refused.text
    for kind in ("duty", "qualification"):
        confirmed(
            setup,
            record(setup, setup.human, kind, operations=[OP, operation], purposes=["*"]),
            admin.headers,
        )
    receipt, request, _ = created(work)
    assert receipt["operation"] == operation
    assert request["build"]["id"] == prep["build_id"]


def test_blank_window_means_from_preview_and_open_ended(setup):
    """D988: the page's "立即生效" and "长期有效" send null dates; preview fixes them."""
    admin = person(setup, "Tenant administrator")
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=admin.id))
    before = now().replace(microsecond=0)
    fixed_windows = []
    for kind in ("duty", "qualification"):
        cmd = record(setup, setup.human, kind, valid_from=None, valid_until=None)
        shown = preview(setup, cmd, admin.headers)
        assert shown.status_code == 200, shown.text
        fixed = shown.json()["command"]["payload"]
        assert fixed["valid_until"] == "9999-12-31T00:00:00Z"
        assert before <= datetime.fromisoformat(fixed["valid_from"]) <= now()
        assert shown.json()["review"]["decision"]["valid_from"] == fixed["valid_from"]
        saved = post(setup, shown.json()["command"], admin.headers)
        assert saved.status_code == 200, saved.text
        fixed_windows.append((fixed["valid_from"], "9999-12-31T00:00:00Z"))
    rows = setup.client.get(
        f"/v1/categories/{setup.category}/professional-grants", headers=setup.headers
    ).json()["grants"]
    assert sorted((g["valid_from"], g["valid_until"]) for g in rows) == sorted(fixed_windows)
    project_id = UUID(shared_configuration(setup).project)
    # Category membership in this fixture lasts one hour; the grant itself has no end.
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        decided = service.assess(
            s, setup.ctx, setup.product, project_id, OP, PURPOSE, now() + timedelta(minutes=50)
        )
        assert decided["authorized"], decided.get("reason_codes")


def test_invalid_grant_window_names_the_field(setup):
    """D988: a 422 says which entry is wrong; values are never echoed back."""
    start = now() + timedelta(days=2)
    cmd = record(
        setup,
        setup.peer,
        "duty",
        valid_from=start.isoformat(),
        valid_until=(start - timedelta(days=1)).isoformat(),
    )
    refused = preview(setup, cmd)
    assert refused.status_code == 422
    assert refused.json()["detail"] == {"reason": "INVALID_PAYLOAD", "fields": ["valid_until"]}
    garbled = preview(setup, record(setup, setup.peer, "duty", valid_from="not a time"))
    assert garbled.json()["detail"]["fields"] == ["valid_from"]
    assert "not a time" not in garbled.text
