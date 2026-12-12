"""Certificate evidence, scoped routing and expiry on the isolated PostgreSQL command host."""

# ruff: noqa: F401, F811 -- shared PG fixtures
from datetime import timedelta
from uuid import UUID

import pytest
from builds.test_build_demand import demand_work
from builds.test_builds import configuration, definition, project
from originals.test_original_security import security_work
from projects.cockpit_pg.test_cockpit import read_overview

from delivery.test_customer_acceptance_pg import acceptance_work, record, sheet
from pdos_next.core.database import tenant_session
from pdos_next.core.models import now
from pdos_next.core.service import Context
from pdos_next.domain.change.execution.service import _authority
from pdos_next.errors import DomainError
from pdos_next.schemas.verification.contracts import Scope
from tests.d47_support import command, confirmed, get, headers_for, post, preview
from tests.g0_fixture import create_g0_project


def certificate(setup, work, configuration, **changes):
    payload = {
        "project_id": str(configuration["project"]),
        "market": "EU",
        "scheme": "CE",
        "certificate_number": "SYN-CE-041",
        "issuing_body": "Synthetic conformity body",
        "state": "granted",
        "valid_from": (now() - timedelta(days=10)).isoformat(),
        "valid_until": (now() + timedelta(days=10)).isoformat(),
        "configurations": [{"id": configuration["engineering"]["subject_id"], "revision": 1}],
        "reports": [sheet(work)],
        **changes,
    }
    return command(
        setup,
        "certificate.record",
        payload,
        reads=[{"artifact_id": work["sheet"], "expected_revision": 1}],
    )


def test_certificate_versions_and_originals(setup, acceptance_work, configuration):
    cmd = certificate(setup, acceptance_work, configuration)
    saved, shown = confirmed(setup, cmd)
    assert "confirmation_token" in shown and "approval_token" not in shown
    assert saved["writer_id"] == str(setup.human)
    assert post(setup, shown["command"]).json()["id"] == saved["id"]
    previous = {"id": saved["subject_id"], "revision": 1}
    cmd["payload"]["certificate"] = previous
    updated, _ = confirmed(
        setup,
        certificate(setup, acceptance_work, configuration, certificate=previous, state="suspended"),
    )
    assert updated["subject_revision"] == 2
    assert preview(setup, cmd).status_code == 409
    listing = get(setup, "certificates")
    assert listing.status_code == 200, listing.text
    (current,) = listing.json()["items"]
    assert current["id"] == previous["id"] and current["state"] == "suspended"
    assert current["model_revision"] == 1 and current["receipt_id"] == updated["id"]
    assert current["reports"] == [sheet(acceptance_work)]
    assert get(setup, "certificates", headers_for(setup, setup.peer)).json()["items"] == []
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        from pdos_next.domain.change.regulated_scope import required_disciplines

        ref = {"kind": "engineering_configuration", **current["configurations"][0]}
        assert required_disciplines(s, setup.product, [ref]) == ("regulatory",)
        assert required_disciplines(s, setup.product, [{**ref, "revision": 2}]) == ()


def test_expiry_in_my_work_and_project(setup, configuration, acceptance_work):
    saved, _ = confirmed(setup, certificate(setup, acceptance_work, configuration))

    def due():
        response = setup.client.get("/v1/personal/attention?queue=decide", headers=setup.headers)
        assert response.status_code == 200, response.text
        personal = [
            row["details"]["phase"]
            for row in response.json()["items"]
            if row["kind"] == "certificate_expiry"
            and row["source"]["id"] == saved["subject_id"]
            and row["due_at"]
        ]
        overview = read_overview(setup, setup.product, configuration["project"], setup.human)
        items = overview["agent_exceptions"]["items"]
        return personal, [
            row["phase"]
            for row in items
            if row["source_id"] == saved["subject_id"] and row["rule"] == "certificate_expiry"
        ]

    assert due() == (["due_soon"], ["due_soon"])
    for rev, days in ((1, -1), (2, 365)):
        confirmed(
            setup,
            certificate(
                setup,
                acceptance_work,
                configuration,
                certificate={"id": saved["subject_id"], "revision": rev},
                valid_until=(now() + timedelta(days=days)).isoformat(),
            ),
        )
        if days < 0:
            assert due() == (["overdue"], ["overdue"])
            assert get(setup, "certificates").json()["items"][0]["effective_state"] == "expired"
        else:
            assert due() == ([], [])


def test_customer_signed_configuration_routes_even_with_mixed_scope_decisions(
    setup, configuration, acceptance_work
):
    confirmed(setup, record(setup, acceptance_work))
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        from pdos_next.domain.change.regulated_scope import required_disciplines

        ref = {
            "kind": "engineering_configuration",
            "id": configuration["engineering"]["subject_id"],
            "revision": 1,
        }
        assert required_disciplines(s, setup.product, [ref]) == ("customer",)
        assert required_disciplines(s, setup.product, [{**ref, "revision": 2}]) == ()
        signed_sheet = {"kind": "evidence", "id": acceptance_work["sheet"], "revision": 1}
        assert required_disciplines(s, setup.product, [signed_sheet]) == ("customer",)


@pytest.mark.parametrize("role", ["customer", "regulatory"])
def test_named_professional_can_be_assigned_to_reconfirm(setup, role):
    purpose = "Certification review"
    project = create_g0_project(setup, visibility="category", purpose=purpose)
    for kind in ("duty", "qualification"):
        cmd = command(
            setup,
            "professional.grant.record",
            {
                "subject_id": str(setup.peer),
                "role": role,
                "kind": kind,
                "operations": ["change.order.approve"],
                "purposes": [purpose],
                "valid_from": (now() - timedelta(hours=1)).isoformat(),
                "valid_until": (now() + timedelta(days=7)).isoformat(),
                "reason": "Reconfirm ECN",
            },
        )
        cmd["product_id"] = None
        receipt, shown = confirmed(setup, cmd)
        assert shown["write_tier"] == "T2" and receipt["writer_id"] == str(setup.human)

    ctx = Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category)
    scope = Scope(
        tenant_id=setup.tenant, product_id=setup.product, project_id=UUID(project.project_id)
    )
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
    ) as s:
        authority = _authority(
            s, ctx, setup.product, scope, "change.order.approve", purpose, write=True
        )
        assert authority["roles"] == [role]
        with pytest.raises(DomainError) as denied:
            _authority(
                s, ctx, setup.product, scope, "change.effectivity.record", purpose, write=True
            )
        assert denied.value.reason == "QUALIFICATION_REQUIRED"

    # A duty in a second protected discipline cannot borrow the first qualification.
    other = "customer" if role == "regulatory" else "regulatory"
    duty = command(
        setup, "professional.grant.record", {**cmd["payload"], "role": other, "kind": "duty"}
    )
    duty["product_id"] = None
    confirmed(setup, duty)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
    ) as s:
        authority = _authority(
            s, ctx, setup.product, scope, "change.order.approve", purpose, write=True
        )
        assert authority["roles"] == [role]
