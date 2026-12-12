"""A realistic task count must reuse fixed content under the same command lock."""

from copy import deepcopy
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID, uuid4, uuid5

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from pdos_next.core.models import Audit, Outbox, Receipt, RequestKey
from pdos_next.domain.categories.preproject import access
from pdos_next.domain.projects.npi import execution
from pdos_next.domain.projects.work import service as work_service
from pdos_next.errors import DomainError
from tests.projects.npi.test_automatic_pg import planning
from tests.projects.test_project_first_plan import accepted, cmd, post


def seventeen_task_plan(setup):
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
    return project, root, draft


def test_seventeen_task_activation_reads_sealed_definition_once(setup, monkeypatch):
    project, root, draft = seventeen_task_plan(setup)
    reads = []
    work_reads = []
    role_reads = []
    constraint_modes = []
    original = execution._activate
    active = False

    def counted(_connection, _cursor, statement, _parameters, _context, _many):
        if active and statement.startswith("SET CONSTRAINTS work_fact_atom "):
            constraint_modes.append(statement.split()[-1])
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
    assert constraint_modes == ["IMMEDIATE", "DEFERRED"]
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
    from pdos_next.domain.projects.service import _project

    project, _, _ = planning(setup, initial=False)
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category,
        read_snapshot=True,
    ) as session:
        _, _, view = _project(session, ctx, setup.product, UUID(str(project.project_id)))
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


def test_fully_assigned_plan_rolls_back_and_retries_with_one_group_per_item(
    setup, monkeypatch, record_property,
):
    project, root, draft = seventeen_task_plan(setup)
    roles = sorted({item["role"] for item in draft["npi"]["tasks"].values()})
    team = setup.client.get(root + "/team", headers=setup.headers).json()
    assigned = setup.client.post(
        root + "/team", headers=setup.headers,
        json={
            "expected_revision": team["revision"], "request_key": str(uuid4()),
            "changes": [{"action": "set_roles", "principal_id": str(setup.peer),
                         "roles": [{"key": role} for role in roles]}],
        },
    )
    assert assigned.status_code == 200, assigned.text
    parent = cmd(setup, "work.plan.apply", {
        "project_id": project.project_id, "expected_project_revision": 1, "draft": draft,
    })
    preview = post(setup, parent, preview=True)
    assert preview.status_code == 200, preview.text
    confirmed = preview.json()["command"]
    parent_id = UUID(parent["command_id"])
    expected = {
        parent_id: "work.plan.apply", uuid5(parent_id, "stage-adoption"): "work.stage.adopt",
    }
    for key in draft["npi"]["tasks"]:
        expected[uuid5(parent_id, "execution:" + key)] = "work.task.create"
        expected[uuid5(parent_id, "assignment:" + key)] = "work.task.assign"
    receipt_query = select(Receipt.command_id, Receipt.id, Receipt.operation).where(
        Receipt.tenant_id == setup.tenant, Receipt.command_id.in_(expected),
    )
    preview_assignment = execution.preview_command
    assignments = 0

    def expire_last_assignment(session, ctx, command):
        nonlocal assignments
        if command.operation == "work.task.assign":
            assignments += 1
            if assignments == 17:
                # Both the locked-grant fast path and an ordinary member read
                # must observe the real deadline at the next assignment.
                with monkeypatch.context() as clock:
                    future = datetime(2100, 1, 1, tzinfo=UTC)
                    clock.setattr(work_service, "now", lambda: future)
                    clock.setattr(access, "now", lambda: future)
                    return preview_assignment(session, ctx, command)
        return preview_assignment(session, ctx, command)

    with monkeypatch.context() as patch:
        patch.setattr(execution, "preview_command", expire_last_assignment)
        failed = post(setup, confirmed)
        assert failed.status_code == 403 and assignments == 17, failed.text
        assert failed.json()["detail"]["reason"] == "assignee_not_member", failed.text
    with Session(setup.admin) as session:
        assert session.execute(receipt_query).all() == []
    started = perf_counter()
    applied = post(setup, confirmed)
    elapsed = perf_counter() - started
    assert applied.status_code == 200, applied.text
    record_property("apply_17_fully_assigned_seconds", elapsed)
    assert len(applied.json()["result"]["task_ids"]) == 17
    replay = post(setup, confirmed)
    assert replay.status_code == 200 and replay.json()["id"] == applied.json()["id"]
    with Session(setup.admin) as session:
        receipts = session.execute(receipt_query).all()
        assert {row.command_id: row.operation for row in receipts} == expected
        assert len(receipts) == len(expected)
        receipt_ids = sorted(row.id for row in receipts)
        for model in (Audit, Outbox, RequestKey):
            actual = session.scalars(select(model.receipt_id).where(
                model.tenant_id == setup.tenant, model.receipt_id.in_(receipt_ids),
            )).all()
            assert sorted(actual) == receipt_ids
