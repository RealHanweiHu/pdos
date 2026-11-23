"""A realistic task count must reuse fixed content under the same command lock."""

from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import event

from pdos_next.domain.projects.npi import execution
from pdos_next.errors import DomainError
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import accepted, cmd


def test_seventeen_task_activation_reads_sealed_definition_once(setup, monkeypatch):
    project, root, draft = planning(setup, initial=False)
    info = setup.client.get(root + "/npi", headers=setup.headers).json()
    source = next(row["ref"] for row in info["sources"] if row["ref"]["kind"] == "definition")
    for task in draft["npi"]["tasks"].values():
        task["sources"].append(deepcopy(source))
    performance = next(task for task in draft["schedule"]["tasks"] if task["key"] == "task_evt")
    helpers = []
    while len(draft["schedule"]["tasks"]) < 17:
        key = f"verification_{len(helpers) + 1}"
        helpers.append(key)
        draft["schedule"]["tasks"].append(
            {
                "key": key,
                "title": f"Synthetic verification {len(helpers)}",
                "discipline": "engineering",
            }
        )
        draft["npi"]["tasks"][key] = {
            "role": "test_engineering",
            "deliverable": f"Fixed synthetic observation {len(helpers)}",
            "outcome_keys": [],
            "sources": [deepcopy(source)],
        }
    performance["depends_on"] = helpers
    draft["activate_work"] = True
    draft["execution_recipient_id"] = str(setup.human)
    reads = []
    work_reads = []
    role_reads = []
    original = execution._activate
    active = False

    def counted(_connection, _cursor, statement, _parameters, _context, _many):
        if active and "WITH current_definition_specs AS MATERIALIZED" in statement:
            reads.append(statement)
        if active and "WITH active_work_current AS MATERIALIZED" in statement:
            work_reads.append(statement)
        if active and "WITH npi_current_members AS MATERIALIZED" in statement:
            role_reads.append(statement)

    def activating(*args):
        nonlocal active
        active = True
        try:
            result = original(*args)
            from datetime import UTC, datetime

            from pdos_next.core import models
            from pdos_next.domain.projects.models import Project
            from pdos_next.domain.projects.npi.planning import assignments

            session, ctx = args[:2]
            fixed_project = session.get(Project, args[4].project_id)
            with monkeypatch.context() as patch:
                patch.setattr(models, "now", lambda: datetime(2100, 1, 1, tzinfo=UTC))
                future = assignments(session, ctx, fixed_project)
                assert all(not people for people in future.values())
            return result
        finally:
            active = False

    monkeypatch.setattr(execution, "_activate", activating)
    original_execute = execution.execute
    duplicate_probed = False

    def executing(session, ctx, command):
        nonlocal duplicate_probed
        result = original_execute(session, ctx, command)
        if command.operation == "work.task.create" and not duplicate_probed:
            duplicate_probed = True
            duplicate = command.model_copy(update={
                "command_id": uuid4(),
                "idempotency_key": str(uuid4()),
                "payload": {**command.payload, "title": "Another intent for the same checked work"},
            })
            with pytest.raises(DomainError) as rejected:
                original_execute(session, ctx, duplicate)
            assert rejected.value.code == "VERSION_CONFLICT"
        return result

    monkeypatch.setattr(execution, "execute", executing)
    event.listen(setup.engine, "before_cursor_execute", counted)
    try:
        receipt, _ = accepted(
            setup,
            cmd(setup, "work.plan.apply", {
                "project_id": project.project_id,
                "expected_project_revision": 1,
                "draft": draft,
            }),
        )
    finally:
        event.remove(setup.engine, "before_cursor_execute", counted)
    assert len(receipt["result"]["task_ids"]) == 17
    assert len(reads) == 1
    assert len(work_reads) == 1
    assert len(role_reads) == 1
    assert duplicate_probed
    work = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/project-work?project_id={project.project_id}",
        headers=setup.headers,
    )
    assert work.status_code == 200, work.text
    assert len(work.json()["tasks"]) == 17


def test_repeated_definition_edges_reuse_the_actual_validated_tree(setup, monkeypatch):
    from uuid import UUID

    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import Context
    from pdos_next.domain.categories.preproject import baseline
    from pdos_next.domain.categories.preproject.schemas import Reference
    from pdos_next.domain.projects.npi.planning import current_definition

    project, _, _ = planning(setup, initial=False)
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category,
        read_snapshot=True,
    ) as session:
        _, view = current_definition(session, ctx, setup.product, None)
        original = baseline.definition_view
        reads = []

        def counted(*args):
            reads.append(args[2].id)
            return original(*args)

        monkeypatch.setattr(baseline, "definition_view", counted)
        refs = [Reference(type="definition", id=UUID(project.definition_id), version=1)] * 12
        baseline.validate_sources(session, ctx, view, extra_refs=refs)
        assert reads == []
        with pytest.raises(DomainError) as stale:
            baseline.validate_sources(session, ctx, view, extra_refs=[
                Reference(type="definition", id=UUID(project.definition_id), version=2),
            ])
        assert stale.value.code == "SOURCE_UNAVAILABLE"
