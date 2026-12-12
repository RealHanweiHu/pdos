"""Joint D950a/D950b proof using the native small-team readiness policy and real commands."""

from copy import copy
from dataclasses import replace
from datetime import timedelta
from importlib.util import find_spec
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.test_project_first_plan import definition
from sqlalchemy.orm import Session

from builds.operational_facts.fixtures import known_configuration
from builds.professional_authority.test_grants_pg import OP, record
from builds.start.test_transactions import assessment_command, authorization_command, view
from builds.test_build_demand import compute
from builds.test_builds import configuration
from pdos_next.core.agent_records import TenantAdministrator
from pdos_next.core.models import Grant, now
from pdos_next.domain.builds.operational_facts.schemas import OperationalScope
from tests.d47_support import command, confirmed, person, post, preview


def category(original):
    setup = copy(original)
    response = setup.client.post(
        "/v1/categories",
        headers=setup.headers,
        json={
            "key": f"evt-{uuid4().hex}",
            "name": "结构附件 EVT 试制",
            "purpose": "试制授权验证",
            "idempotency_key": str(uuid4()),
            "process_template": "structural_accessory",
        },
    )
    assert response.status_code == 201, response.text
    setup.category = UUID(response.json()["subject_id"])
    setup.ctx = replace(setup.ctx, category_id=setup.category)
    with Session(setup.admin) as s, s.begin():
        s.add(
            Grant(
                tenant_id=setup.tenant,
                category_id=setup.category,
                principal_id=setup.peer,
                can_write=True,
            )
        )
    return setup


def prototype(setup, purpose):
    fixed = definition.__wrapped__(setup)
    config = configuration.__wrapped__(setup, fixed, setup.g0.project_id)
    config = compute(setup, known_configuration.__wrapped__(setup, config), purpose=purpose)
    at = now()
    scope = OperationalScope(
        purpose=purpose,
        quantity="10",
        unit="ea",
        site="Lab",
        window={
            "start": at - timedelta(minutes=1),
            "finish": at + timedelta(minutes=10),
            "original_timezone": "UTC",
        },
    )
    work = SimpleNamespace(
        setup=setup, at=at, scope=scope, config=config, build_id=config["build_id"]
    )
    assessment = post(setup, assessment_command(work))
    assert assessment.status_code == 200, assessment.text
    work.assessment = next(
        a for a in view(work)["assessments"] if a["id"] == assessment.json()["subject_id"]
    )
    return work


@pytest.mark.skipif(
    find_spec("pdos_next.domain.categories.policy_defaults") is None,
    reason="Full prototype approval requires the D950b production readiness policy",
)
@pytest.mark.parametrize("sole_manager", [False, True], ids=["administrator", "sole-manager"])
def test_named_engineer_approves_an_evt_prototype_and_cannot_use_another_category(
    setup, sole_manager
):
    first = category(setup)
    admin = (
        SimpleNamespace(id=first.human, headers=first.headers)
        if sole_manager
        else person(first, "Tenant grants administrator")
    )
    with Session(first.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=first.tenant, principal_id=admin.id))
    for kind in ("duty", "qualification"):
        granted, _ = confirmed(
            first,
            record(
                first,
                first.human,
                kind,
                purposes=["*"],
                valid_until=(now() + timedelta(hours=1)).isoformat(),
            ),
            admin.headers,
        )
    purpose = f"Measure EVT losses for revision {uuid4().hex}"
    work = prototype(first, purpose)
    approved, _ = confirmed(first, authorization_command(work, "engineering"))
    assert approved["operation"] == OP
    decision = next(a for a in view(work)["authorizations"] if a["id"] == approved["subject_id"])
    assert decision["action"] == "approve" and decision["role"] == "engineering"
    other = prototype(category(setup), purpose)
    refused = preview(other.setup, authorization_command(other, "engineering"))
    assert refused.status_code == 403 and refused.json()["code"] == "QUALIFICATION_REQUIRED"
    revoke = {
        **command(
            first,
            "professional.grant.revoke",
            {"grant_id": granted["subject_id"], "expected_revision": 1, "reason": "证书撤销"},
        ),
        "product_id": None,
    }
    confirmed(first, revoke, admin.headers)
    refused = preview(first, authorization_command(work, "engineering", previous=decision))
    assert refused.status_code == 403 and refused.json()["code"] == "QUALIFICATION_REQUIRED"
