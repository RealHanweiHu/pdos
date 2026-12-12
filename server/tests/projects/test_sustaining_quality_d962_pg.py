"""Model-level complaint and rule publication through their production HTTP commands."""

# ruff: noqa: F811 -- named pytest fixtures are resolved by pytest.
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from builds.professional_authority.test_grants_pg import record
from knowledge.pg.test_publication import (
    CANDIDATE_OP,
    RULE_OP,
    candidate_payload,
    command,
    knowledge_work,  # noqa: F401 -- pytest fixture
    prepare,
    rule_payload,
    send,  # noqa: F401
)
from quality.field_feedback_pg.test_field_chain import confirmed as feedback_confirmed
from quality.field_feedback_pg.test_field_chain import prepare as feedback_prepare
from sqlalchemy.orm import Session

from pdos_next.core.agent_records import TenantAdministrator
from pdos_next.domain.knowledge.models import DesignRuleVersion
from pdos_next.domain.quality.execution.models import QualityIssueVersion
from projects.test_project_first_plan import accepted
from tests.d47_support import confirmed, person


@pytest.fixture
def configuration(setup):
    from builds.test_builds import build_configuration

    from projects.npi.test_automatic_pg import publish_framework
    from projects.test_project_first_plan import create_definition

    publish_framework(setup)
    fixed = create_definition(setup, visibility="category")
    return build_configuration(setup, fixed, setup.g0.project_id, visibility="category")


def grant(work, role, *operations):
    setup = work.setup
    admin = person(setup, "Test category grant administrator")
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=admin.id))
    for kind in ("duty", "qualification"):
        confirmed(
            setup,
            record(
                setup, setup.human, kind, role=role, operations=list(operations), purposes=["*"]
            ),
            admin.headers,
        )


def test_model_rule_publishes_without_project(knowledge_work):
    work = knowledge_work
    grant(work, "knowledge", RULE_OP)
    candidate = prepare(
        work,
        command(
            work, CANDIDATE_OP, candidate_payload(work, visibility="category"), category_only=True
        ),
    )
    saved = send(work, candidate)
    assert saved.status_code == 200, saved.text
    value = rule_payload(work, {"id": saved.json()["subject_id"], "revision": 1})
    value.pop("project_id")
    home, _ = accepted(
        work.setup, command(work, "project.sustaining.open", {"reason": "开启型号售后"})
    )
    published, _ = confirmed(work.setup, prepare(work, command(work, RULE_OP, value)))
    with Session(work.setup.admin) as s:
        rule = s.get(DesignRuleVersion, UUID(published["subject_id"]))
        rule_id = str(rule.rule_id)
        assert rule.project_id is None
        assert rule.source_basis["professional"]["scope"]["project_id"] == home["subject_id"]
    from projects.test_lifecycle_d962_pg import path

    plan = work.setup.client.get(
        path(work.setup) + f"/projects/{work.project_id}/npi", headers=work.setup.headers
    )
    assert plan.status_code == 200, plan.text
    sources = plan.json()["sources"]
    assert [v["ref"]["id"] for v in sources if v["ref"]["kind"] == "design_rule"] == [rule_id]


def record_complaint(work, source):
    intake, _ = feedback_prepare(
        work,
        command(
            work,
            "field.feedback.create",
            {
                "visibility": "private",
                "title": "Customer return",
                "description": "Air leak after storage",
                "channel": "customer",
                "feedback_kind": "complaint",
                "received_at": work.at.isoformat(),
                "reported": {"product_label": "Pump"},
                "purpose": "Field quality follow-up",
                "sources": [source],
                "reason": "Record actual customer complaint",
            },
        ),
    )
    saved = send(work, intake)
    assert saved.status_code == 200, saved.text
    return saved.json()["result"]["feedback_id"]


def test_returned_model_without_g0_or_configuration_can_open_an_investigation(setup):
    from types import SimpleNamespace

    from knowledge.pg.test_publication import CONTENT, register
    from sqlalchemy import select

    from pdos_next.core.clock import now
    from pdos_next.domain.projects.models import Project

    work = SimpleNamespace(setup=setup, at=now())
    source = register(
        work, "Customer return report", CONTENT, category_only=False, visibility="private"
    )
    feedback_id = record_complaint(work, source)
    grant(work, "quality", "quality.issue.create")
    home, _ = accepted(
        setup, command(work, "project.sustaining.open", {"reason": "Open model after-sales"})
    )
    proposal, _ = feedback_prepare(
        work,
        command(
            work,
            "quality.issue.from_feedback",
            {
                "feedback": {"id": feedback_id, "revision": 1},
                "reason": "Investigate the return while the shipped configuration is unknown",
            },
        ),
    )
    _, receipt = feedback_confirmed(work, proposal)
    with Session(setup.admin) as db:
        issue = db.get(QualityIssueVersion, UUID(receipt["subject_id"]))
        assert issue.project_id == UUID(home["subject_id"])
        assert issue.issue_snapshot["field_feedback"]["revision"] == 1
        assert issue.issue_snapshot["failures"] == []
        assert db.scalars(
            select(Project.trigger_type).where(Project.product_id == setup.product)
        ).all() == ["sustaining"]


@pytest.mark.parametrize(
    "projectless", [True, False], ids=["without-project", "from-closed-project"]
)
def test_located_complaint_in_sustaining_without_test_run(knowledge_work, projectless):
    work = knowledge_work
    grant(work, "quality", "quality.issue.create", "quality.issue.triage", "quality.capa.draft")
    source = work.source
    feedback_id = record_complaint(work, source)
    located, _ = feedback_prepare(
        work,
        command(
            work,
            "field.feedback.locate",
            {
                "feedback": {"id": feedback_id, "revision": 1},
                "project_id": None if projectless else str(work.project_id),
                "engineering_configuration": {
                    "id": work.config["engineering"]["subject_id"],
                    "revision": 1,
                },
                "sources": [source],
                "reason": "Identify configuration on the returned unit",
            },
        ),
    )
    feedback_confirmed(work, located)
    home, _ = accepted(
        work.setup, command(work, "project.sustaining.open", {"reason": "开启型号售后"})
    )
    create = command(
        work,
        "quality.issue.from_feedback",
        {"feedback": {"id": feedback_id, "revision": 2}, "reason": "Investigate returned unit"},
    )
    prepared, _ = feedback_prepare(work, create)
    _, issue_receipt = feedback_confirmed(work, prepared)
    with Session(work.setup.admin) as s:
        issue = s.get(QualityIssueVersion, UUID(issue_receipt["subject_id"]))
        assert issue.project_id == (UUID(home["subject_id"]) if projectless else work.project_id)
        assert issue.issue_snapshot["field_feedback"]["id"] == feedback_id
        assert issue.issue_snapshot["failures"] == []
    assert feedback_prepare(work, create, expected=409).json()["code"] == "VERSION_CONFLICT"
    from projects.test_lifecycle_d962_pg import path

    data = work.setup.client.get(
        path(work.setup) + "/sustaining", headers=work.setup.headers
    ).json()
    expected = (
        {("feedback", feedback_id), ("quality_issue", str(issue.issue_id))}
        if projectless
        else set()
    )
    assert {(r["kind"], r["id"]) for r in data["items"]} == expected

    policy_url = f"/v1/categories/{work.setup.category}/policy-defaults"
    policy = work.setup.client.get(policy_url, headers=work.setup.headers).json()
    saved = work.setup.client.post(
        policy_url,
        headers=work.setup.headers,
        json={
            "settings": policy["settings"],
            "expected_revision": policy["revision"],
            "idempotency_key": str(uuid4()),
            "reason": "Set the applicable model quality policy",
        },
    )
    assert saved.status_code == 200, saved.text
    from types import SimpleNamespace

    from quality.execution.fixtures import command as quality_command

    q = SimpleNamespace(quality=work.setup, setup=work.setup)
    issue_id = str(issue.issue_id)
    triage = quality_command(
        q,
        "quality.issue.triage",
        {"issue_id": issue_id, "expected_issue_revision": 1, "reason": "Confirmed field complaint"},
    )
    accepted(work.setup, triage)
    capa_id = str(uuid4())
    capa = quality_command(
        q,
        "quality.capa.draft",
        {
            "issue_id": issue_id,
            "expected_issue_revision": 2,
            "capa_id": capa_id,
            "hypotheses": [{"text": "Inspect seal material", "sources": [source]}],
            "actions": [
                {
                    "id": str(uuid4()),
                    "kind": "corrective",
                    "text": "Inspect returned seal",
                    "executor_id": str(work.setup.human),
                }
            ],
            "requirement": {
                "method": "Inspect returned units",
                "acceptance": "No leakage after storage",
                "observation_until": (work.at + timedelta(days=1)).isoformat(),
                "required_failure_ids": [],
            },
        },
    )
    saved = send(work, capa)
    assert saved.status_code == 200, saved.text
    if projectless:
        link, _ = feedback_prepare(
            work,
            command(
                work,
                "field.feedback.followup.link",
                {
                    "feedback": {"id": feedback_id, "revision": 2},
                    "description": "Link the sustaining CAPA to the original projectless complaint",
                    "occurred_at": work.at.isoformat(),
                    "visibility": "private",
                    "sources": [source],
                    "reason": "Keep the native quality result with the original field report",
                    "result_receipts": [{"receipt_id": saved.json()["id"]}],
                },
            ),
        )
        _, response_receipt = feedback_confirmed(work, link)
        from pdos_next.domain.quality.field_feedback.models import FieldResponseRecord

        with Session(work.setup.admin) as db:
            response = db.get(FieldResponseRecord, UUID(response_receipt["subject_id"]))
            assert response.project_id is None
            assert response.source_basis["result_receipts"][0]["project_id"] == home["subject_id"]
    grant(work, "engineering", "change.request.create", "change.impact.compute")
    from quality.field_feedback_pg.test_field_chain import change_payload

    feedback_revision = 2
    if projectless:
        locate_again, _ = feedback_prepare(
            work,
            command(
                work,
                "field.feedback.locate",
                {
                    "feedback": {"id": feedback_id, "revision": 2},
                    "project_id": home["subject_id"],
                    "engineering_configuration": {
                        "id": work.config["engineering"]["subject_id"],
                        "revision": 1,
                    },
                    "sources": [source],
                    "reason": "Route the engineering change to sustaining",
                },
            ),
        )
        feedback_confirmed(work, locate_again)
        feedback_revision = 3
    change, _ = feedback_prepare(
        work,
        command(
            work,
            "change.request.create",
            change_payload({"id": feedback_id, "revision": feedback_revision}, source),
        ),
        change=True,
    )
    saved = send(work, change)
    assert saved.status_code == 200, saved.text
    if not projectless:
        from projects.test_lifecycle_d962_pg import lifecycle
        from projects.test_project_first_plan import post

        endpoint = path(work.setup) + f"/projects/{work.project_id}/close-review"
        review = work.setup.client.get(endpoint, headers=work.setup.headers).json()
        assert {"quality_issue", "capa", "ecn"} <= {r["kind"] for r in review["items"]}
        dispositions = [
            {k: item[k] for k in ("id", "kind", "revision")}
            | {"action": "sustaining", "reason": "Preserve the open customer investigation"}
            for item in review["items"]
        ]

        def close(items):
            return lifecycle(
                work.setup,
                "project.close",
                project_id=str(work.project_id),
                expected_project_revision=review["revision"],
                dispositions=items,
            )

        assert post(work.setup, close(dispositions[:-1]), True).status_code == 409
        accepted(work.setup, close(dispositions))
        revise = {
            **capa["payload"],
            "expected_issue_revision": 3,
            "actions": [
                {
                    **capa["payload"]["actions"][0],
                    "text": "Inspect returned seal and retain findings",
                }
            ],
        }
        saved = send(work, quality_command(q, "quality.capa.draft", revise))
        assert saved.status_code == 200, saved.text
    data = work.setup.client.get(
        path(work.setup) + "/sustaining", headers=work.setup.headers
    ).json()
    assert {r["kind"] for r in data["items"]} == {"feedback", "quality_issue", "capa", "ecn"}
