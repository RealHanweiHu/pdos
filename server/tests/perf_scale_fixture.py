"""Opt-in W22 scale fixture. Run explicitly with pytest on a verified isolated pdos_test.

PDOS_PERF_ACCOUNT points to a new private file for S, or the saved S file for the
2S extension. Both sizes use the same tenant and member. See the W22 evidence README.
"""

import json
import os
from copy import copy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from g0_fixture import create_g0_project
from knowledge.pg import test_publication as knowledge
from knowledge.pg.test_publication import knowledge_work  # noqa: F401
from my_work.test_personal_views import second_category
from projects import test_project_first_plan as plan
from projects.test_project_governance import command as stage_command
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.agent.session.process_view import record_state
from pdos_next.api import create_app
from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context
from pdos_next.domain.projects.models import Project, ProjectProductLink
from pdos_next.domain.projects.work.constants import STATUS
from tests.agent.kernel.test_transactions import run
from tests.change.execution.approved_configuration_helpers import initial_configuration


@pytest.fixture
def configuration(setup):
    # The ordinary category member owns the projects. The category owner reviews G0.
    setup.human, setup.peer = setup.peer, setup.human
    setup.headers = {"Authorization": f"Bearer {setup.tokens[setup.human]}"}
    setup.ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    return initial_configuration(setup)


def checked(response, code=200):
    assert response.status_code == code, response.text
    return response.json()


def prepared(setup, route, command):
    value = checked(setup.client.post(route, headers=setup.headers, json=command))
    return dict(
        command, payload=value["payload"], source_read_set=value["required_source_read_set"]
    )


def add_project(setup, project_id, number, source, definition):
    fixed = (source["id"], str(definition))
    # Adopt a framework on half the projects so governance exercises both branches.
    if number % 2 == 0:
        plan.accepted(
            setup,
            stage_command(setup, fixed, project_id, "work.stage.adopt", 0, template="standard@1"),
        )
    proposal = plan.proposal_command(setup, fixed, project_id)
    item = proposal["payload"]["schedule"]["tasks"][0]
    proposal["payload"]["schedule"]["tasks"] = [
        dict(item, key=f"task-{i}", title=f"Review {number}/{i}") for i in range(10)
    ]
    proposed = checked(plan.post(setup, proposal))
    plan.accepted(setup, plan.application(setup, fixed, project_id, proposed["subject_id"]))
    root = f"/v1/categories/{setup.category}/products/{setup.product}"
    for i in range(3):
        checked(
            setup.client.post(
                f"{root}/projects/{project_id}/tracking",
                headers=setup.headers,
                json={
                    "kind": "issue",
                    "request_key": str(uuid4()),
                    "type": "risk" if i < 2 else "issue",
                    "source": "review",
                    "description": f"Check {number}/{i}",
                    "assignee_id": str(setup.human),
                    "severity": "medium",
                },
            ),
            201,
        )
    for i in range(2):
        value = plan.cmd(
            setup,
            STATUS,
            {
                "project_id": project_id,
                "fact_summary": f"Update {i}",
                "next_steps": "Review evidence",
                "task_refs": [],
                "sources": [source],
                "reason": "Synthetic weekly status",
            },
        )
        plan.accepted(setup, prepared(setup, root + "/project-work/inputs", value))


def publish(work, number, identity=None):
    setup = work.setup
    if identity is None:
        candidate = knowledge.command(
            work,
            knowledge.CANDIDATE_OP,
            knowledge.candidate_payload(work, title=f"Experience {number}"),
            category_only=True,
        )
        candidate = prepared(
            setup, knowledge.endpoint(work, category_only=True) + "/inputs", candidate
        )
        identity = checked(knowledge.send(work, candidate))["result"]["candidate_id"]
    value = knowledge.command(
        work,
        knowledge.RULE_OP,
        knowledge.rule_payload(work, {"id": identity, "revision": 1}, title=f"Rule {number}"),
    )
    value = prepared(setup, knowledge.endpoint(work) + "/inputs", value)
    signed = checked(knowledge.send(work, value, preview=True))["command"]
    checked(knowledge.send(work, signed))


def pending(setup, category):
    caller = copy(setup)
    caller.category = category
    caller.ctx = replace(setup.ctx, category_id=category)
    store, scope = run(caller)
    store.emit(
        scope,
        {
            "type": "needs_input",
            "questions": [{"id": "choice", "question": "Which verification comes first?"}],
        },
    )
    with store.transaction(scope, lock=True) as (session, row):
        row.state = "waiting_input"
        record_state(session, row)
    return str(scope.run_id)


def populate_projects_and_runs(work, account, start):
    setup = work.setup
    for number in range(start, start + 20):
        owner = copy(setup)
        project_id = str(work.project_id)
        if number:
            g0 = create_g0_project(owner, name=f"Scale project {number}", visibility="category")
            project_id = g0.project_id
        with Session(owner.admin) as session:
            definition = session.scalar(
                select(ProjectProductLink.definition_id).where(
                    ProjectProductLink.project_id == UUID(project_id)
                )
            )
        add_project(owner, project_id, number, work.source, definition)
        print(f"Project {number + 1} ready", flush=True)
    categories = [None, *map(UUID, account["categories"])]
    for category in categories:
        for _ in range(2):
            identity = pending(setup, category)
            if category is None:
                account["personal_run"] = identity


def publish_rules(work, start, stop=None):
    with Session(work.setup.admin) as session:
        candidates = dict(
            session.execute(
                select(
                    knowledge.KnowledgeCandidateVersion.body["title"].astext,
                    knowledge.KnowledgeCandidateVersion.candidate_id,
                ).where(knowledge.KnowledgeCandidateVersion.tenant_id == work.setup.tenant)
            ).all()
        )
        rules = set(
            session.scalars(
                select(knowledge.DesignRuleVersion.body["title"].astext).where(
                    knowledge.DesignRuleVersion.tenant_id == work.setup.tenant
                )
            )
        )
    for number in range(start, stop if stop is not None else start + 100):
        if f"Rule {number}" in rules:
            continue
        identity = candidates.get(f"Experience {number}")
        publish(work, number, str(identity) if identity else None)
        if number % 20 == 19:
            print(f"Rule {number + 1} ready", flush=True)


def location():
    target = Path(os.environ["PDOS_PERF_ACCOUNT"])
    assert target.is_absolute() and ".local" in target.parts
    return target


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
def test_seed_s(knowledge_work):  # noqa: F811
    work = knowledge_work
    setup = work.setup
    target = location()
    assert not target.exists()
    verify_test_target(setup.admin)
    knowledge.authorize(work)
    account = dict(
        tenant=str(setup.tenant),
        person=str(setup.human),
        peer=str(setup.peer),
        agent=str(setup.agent),
        category=str(setup.category),
        product=str(setup.product),
        project=str(work.project_id),
        token=setup.tokens[setup.human],
        peer_token=setup.tokens[setup.peer],
        categories=[str(setup.category)] + [str(second_category(setup).category) for _ in range(2)],
        source=work.source,
        config=work.config,
        at=work.at.isoformat(),
        marker=os.environ["TEST_DATABASE_MARKER"],
    )
    populate_projects_and_runs(work, account, 0)
    checkpoint = os.environ.get("PDOS_PERF_STAGE") == "K62"
    publish_rules(work, 0, 62 if checkpoint else 100)
    account["size"] = "K62" if checkpoint else "S"
    with os.fdopen(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as output:
        json.dump(account, output, default=str)


def test_extend_to_2s(engines):
    target = location()
    account = json.loads(target.read_text())
    admin, engine, auth = engines
    verify_test_target(admin)
    assert account["marker"] == os.environ["TEST_DATABASE_MARKER"]
    completing_s = os.environ.get("PDOS_PERF_STAGE") == "complete-S"
    assert account["size"] == ("K62" if completing_s else "S")
    tenant, human, peer, agent, category, product, project = (
        UUID(account[key])
        for key in ("tenant", "person", "peer", "agent", "category", "product", "project")
    )
    # Source checks also verify the issuer of the existing, now historical S credentials.
    issuer = knowledge.professional.configure_local_synthetic(
        engine,
        tenant_id=tenant,
        product_id=product,
        project_id=project,
        key=f"synthetic-knowledge:{tenant}",
        enabled=True,
    )
    if not completing_s:
        issuer = knowledge.professional.configure_local_synthetic(
            engine,
            tenant_id=tenant,
            product_id=product,
            project_id=project,
            key=f"synthetic-knowledge-2s:{tenant}",
            enabled=True,
        )
    with TestClient(create_app(engine, auth)) as client:
        setup = SimpleNamespace(
            tenant=tenant,
            human=human,
            peer=peer,
            agent=agent,
            category=category,
            product=product,
            tokens={human: account["token"], peer: account["peer_token"]},
            ctx=Context(tenant, human, human, category_id=category),
            engine=engine,
            admin=admin,
            headers={"Authorization": "Bearer " + account["token"]},
            client=client,
        )
        work = SimpleNamespace(
            setup=setup,
            project_id=project,
            config=account["config"],
            source=account["source"],
            at=now(),
            issuer=issuer,
        )
        # The first measured block may outlast the one-hour synthetic signing window.
        if not knowledge.assessment(work)["authorized"]:
            work.authority_source = knowledge.register(
                work, "2S publication authority", knowledge.AUTHORITY
            )
            knowledge.authorize(work)
        assert knowledge.assessment(work)["authorized"]
        with Session(admin) as session:
            projects = session.scalar(
                select(func.count()).select_from(Project).where(Project.tenant_id == tenant)
            )
            waiting = session.scalar(
                select(func.count())
                .select_from(AgentRun)
                .where(AgentRun.tenant_id == tenant, AgentRun.state == "waiting_input")
            )
        if completing_s:
            assert (projects, waiting) == (20, 8)
            publish_rules(work, 62, 100)
        elif (projects, waiting) == (20, 8):
            populate_projects_and_runs(work, account, 20)
        else:
            # A retry after a failed publication reuses all previously admitted projects and runs.
            assert (projects, waiting) == (40, 16), (projects, waiting)
        if not completing_s:
            publish_rules(work, 100)
    account["size"] = "S" if completing_s else "2S"
    target.write_text(json.dumps(account))
