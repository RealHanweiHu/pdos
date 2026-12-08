"""P143 structural project execution reads: auth, pagination, ACL closure, active-first order."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from pdos_next.agent.domain_bindings import project_work_reads as module
from pdos_next.agent.domain_bindings import project_work_task_context as task_ctx
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.domain_bindings.domain_adapter import DomainCommands
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session import conversation_acl as acl
from pdos_next.domain.projects.external_wait.models import ExternalWaitVersion
from pdos_next.domain.projects.work.models import WorkTaskVersion
from pdos_next.errors import DomainError


@pytest.fixture
def harness(monkeypatch):
    scope = RunScope(
        *(UUID(int=i) for i in range(1, 8)),
        project_id=UUID(int=8),
        data_categories=frozenset({"internal"}),
    )
    fields = asdict(scope)
    fields["id"] = fields.pop("run_id")
    run = NS(**fields, state="running", reverted_at=None, versions={})
    actor = NS(id=scope.requester_id, active=True, kind="human")
    state = NS(
        scope=scope,
        run=run,
        actor=actor,
        rows=[],
        scalar_value=None,
        execute_rows=[],
        authority_calls=0,
        project=NS(id=scope.project_id, revision=3, visibility="category", current_plan_id=None),
        product=NS(id=scope.product_id, visibility="category"),
    )

    @contextmanager
    def writer_tx(bound):
        assert bound == state.scope
        yield NS(get=lambda *_: state.run), state.run

    @contextmanager
    def human_tx(engine, bound):
        assert bound == state.scope
        yield NS(
            get=lambda model, _id: state.run if model.__name__ == "AgentRun" else state.actor,
            scalars=lambda _q: state.rows,
            scalar=lambda _q: state.scalar_value,
            execute=lambda _q: state.execute_rows,
        )

    def authority(*_):
        state.authority_calls += 1

    monkeypatch.setattr(module, "human_snapshot", human_tx)
    monkeypatch.setattr(module, "require_project", lambda *_: state.project)
    monkeypatch.setattr(module, "require_access", lambda *_: state.product)
    store = NS(engine=None, authority=authority, transaction=writer_tx)
    state.port = module.ProjectWorkReads(store, DomainCommands)
    return state


@pytest.mark.parametrize("name", module.SCHEMAS)
@pytest.mark.parametrize(
    "field",
    ["tenant_id", "product_id", "project_id", "run_id", "private_context", "expected_revision"],
)
def test_work_read_selectors_reject_scope_and_authority_fields(name, field):
    with pytest.raises(ValidationError):
        module.SCHEMAS[name].model_validate({field: str(UUID(int=9))})


def test_work_reads_registered_in_bootstrap_and_not_in_extract():
    registry = default_registry()
    adapters = Bootstrap(NS()).adapters()
    for name in module.SCHEMAS:
        spec = registry.get(name)
        assert spec.tier == "READ" and spec.operation_key is None
        assert spec.scope_requires == ("category_id", "product_id", "project_id")
        assert name in adapters.read_tools and name in adapters.read_restores
        assert name not in {d["name"] for d in registry.definitions("extract")}


@pytest.mark.parametrize(
    "field,value",
    [("category_id", None), ("product_id", None), ("project_id", None), ("isolation", "extract")],
)
def test_unbound_or_isolated_run_rejected(harness, field, value):
    with pytest.raises(DomainError, match="领域读取须绑定"):
        harness.port.call(replace(harness.scope, **{field: value}), {}, name="work.task.read")
    assert harness.authority_calls == 0


def test_internal_category_and_private_context_enforced(harness):
    harness.project.visibility = "private"
    with pytest.raises(DomainError, match="私有项目资料"):
        harness.port.call(harness.scope, {}, name="work.task.read")

    harness.scope = replace(harness.scope, data_categories=frozenset({"public"}))
    harness.run.data_categories = harness.scope.data_categories
    with pytest.raises(DomainError, match="内部业务资料出站类别"):
        harness.port.call(harness.scope, {}, name="work.task.read")


def test_task_and_wait_items_omit_raw_goal_and_counterparty_prose(harness, monkeypatch):
    tid, wid = UUID(int=101), UUID(int=201)
    task_row = WorkTaskVersion(
        id=UUID(int=1001),
        task_id=tid,
        revision=2,
        project_id=harness.scope.project_id,
        state="in_progress",
        body={
            "task_id": str(tid),
            "revision": 2,
            "state": "in_progress",
            "title": "EVT 主板打样",
            "goal": "SECRET_GOAL_TEXT_NEVER_EGRESSED",
            "outcomes": [
                {"key": "evt_samples", "text": "INTERNAL_OUTCOME_PROSE", "required": True}
            ],
            "assignee_id": str(UUID(int=55)),
            "recipient_id": str(UUID(int=56)),
        },
        source_basis={"npi_plan_task": {"task": {"role": "electronics"}}},
        receipt_id=UUID(int=3001),
        created_at=datetime(2026, 11, 22, tzinfo=UTC),
    )
    task_row.body["due_at"] = "2026-12-01T10:00:00+00:00"
    # (version, overdue) rows; the total is the whole filtered count.
    harness.execute_rows = [(task_row, True)]
    harness.scalar_value = 7
    wait = {"wait_id": str(wid), "title": "供应商回样"}
    seen = {}

    def blocked(session, ctx, product_id, project_id, rows, allow_private):
        seen["rows"], seen["private"] = rows, allow_private
        return {str(tid): wait}

    monkeypatch.setattr(module, "_blocked_tasks", blocked)
    res = harness.port.call(harness.scope, {}, name="work.task.read")
    assert len(res["items"]) == 1 and res["total_records"] == 7
    item = res["items"][0]
    assert item["id"] == str(tid) and item["version_id"] == str(UUID(int=1001))
    assert item["checked_plan_role"] == "electronics"
    # D878: the page's due date, overdue and blocked facts reach 小Pai.
    assert item["due_at"] == "2026-12-01T10:00:00+00:00"
    assert item["overdue"] is True and item["blocked"] == wait
    assert seen == {"rows": [task_row], "private": False}
    assert item["outcomes"] == [{"key": "evt_samples", "required": True}]
    assert "SECRET_GOAL_TEXT_NEVER_EGRESSED" not in str(res)
    assert "INTERNAL_OUTCOME_PROSE" not in str(res)

    wait_row = ExternalWaitVersion(
        id=UUID(int=2001),
        wait_id=wid,
        revision=1,
        project_id=harness.scope.project_id,
        action="create",
        state="open",
        body={
            "wait_id": str(wid),
            "revision": 1,
            "state": "open",
            "responsible_id": str(UUID(int=55)),
            "title": "实验室安规排期确认",
            "target": "SENSITIVE_COUNTERPARTY_NAME",
            "request_content": "SENSITIVE_REQUEST_BODY",
            "closure_condition": "SENSITIVE_CLOSURE_TEXT",
            "blocking": True,
            "original_timezone": "Asia/Shanghai",
            "next_check_at": "2026-11-25T09:00:00Z",
            "created_at": "2026-11-22T01:00:00Z",
        },
        receipt_id=UUID(int=3002),
        created_at=datetime(2026, 11, 22, tzinfo=UTC),
    )
    harness.rows = [wait_row]
    wres = harness.port.call(harness.scope, {}, name="work.external_wait.read")
    assert wres["items"][0]["blocking"] is True
    for secret in (
        "SENSITIVE_COUNTERPARTY_NAME",
        "SENSITIVE_REQUEST_BODY",
        "SENSITIVE_CLOSURE_TEXT",
    ):
        assert secret not in str(wres)


def test_plan_and_team_reads_and_conversation_acl_dependencies(harness, monkeypatch):
    plan_id, pt_id = UUID(int=401), UUID(int=402)
    harness.project.current_plan_id = plan_id
    harness.scalar_value = NS(
        id=plan_id,
        revision=4,
        forecast={"earliest_finish": "2026-12-01", "critical_path": ["evt_pcb"]},
    )
    harness.execute_rows = [
        (
            NS(
                id=pt_id,
                key="evt_pcb",
                title="PCB Layout",
                forecast={"duration_days": 5, "total_float_days": 0, "critical": True},
            ),
            "npi",
        )
    ]
    harness.rows = []
    plan_res = harness.port.call(harness.scope, {}, name="work.plan.read")
    assert (
        plan_res["plan_id"] == str(plan_id) and plan_res["items"][0]["forecast"]["critical"] is True
    )
    deps, _, unverified = acl.collect_call("work.plan.read", {}, plan_res, NS(id=uuid4()))
    assert not unverified
    assert acl.dependency("plan", plan_id, 4) in deps
    assert acl.dependency("plan_task", pt_id) in deps

    monkeypatch.setattr(
        module.team_service,
        "view",
        lambda *_: {
            "project": {"owner_id": str(UUID(int=2))},
            "revision": 2,
            "vacant_roles": ["quality"],
            "roles_without_lead": [],
            "members": [
                {
                    "principal_id": str(UUID(int=2)),
                    "name": "张工",
                    "is_owner": True,
                    "roles": [{"key": "electronics", "name": "电子", "lead": True}],
                    "grant": "write",
                    "active_person": True,
                }
            ],
            "departed": [{"handover_pending": True}],
        },
    )
    team_res = harness.port.call(
        harness.scope, {"role_key": "electronics"}, name="project.team.read"
    )
    assert team_res["vacant_roles"] == ["quality"] and team_res["handover_pending_count"] == 1
    assert len(team_res["members"]) == 1
    tdeps, _, tunverified = acl.collect_call("project.team.read", {}, team_res, NS(id=uuid4()))
    assert tunverified is True
    assert acl.dependency("project", harness.scope.project_id) in tdeps


def test_project_status_read_passes_private_admission_and_closes_over_the_project(
    harness, monkeypatch
):
    from pdos_next.domain.projects.cockpit import status as status_module

    seen = []

    def fake(session, ctx, product, project, *, include_private):
        seen.append((product.id, project.id, include_private, ctx.requester_id))
        return {
            "version": "project-status/v1",
            "project_id": str(project.id),
            "project_revision": project.revision,
            "product_id": str(product.id),
            "next_node": {"delay_days": 9},
        }

    monkeypatch.setattr(status_module, "status", fake)
    result = harness.port.call(harness.scope, {}, name="project.status.read")
    assert result["next_node"]["delay_days"] == 9
    assert seen == [
        (harness.scope.product_id, harness.scope.project_id, False, harness.scope.requester_id)
    ]
    deps, _, unverified = acl.collect_call("project.status.read", {}, result, NS(id=uuid4()))
    assert unverified is True
    assert acl.dependency("project", harness.scope.project_id) in deps
    with pytest.raises(DomainError):
        harness.port.call(harness.scope, {"project_id": str(uuid4())}, name="project.status.read")


def test_project_status_is_reachable_through_the_inspect_facade():
    from pdos_next.agent.domain_bindings.primitive_facades import (
        available_kinds,
        unwrap_facade_request,
    )

    registry = default_registry()
    project = NS(category_id=1, product_id=2, project_id=3, proposal_id=None, isolation="main",
                 private_context=False, artifact_ids=())
    category = NS(**{**vars(project), "product_id": None, "project_id": None})
    assert "project_status" in available_kinds(registry, "workspace.inspect", project)
    assert "project_status" not in available_kinds(registry, "workspace.inspect", category)
    assert unwrap_facade_request("workspace.inspect", {"kind": "project_status"}) == (
        "project.status.read", {}
    )


def test_active_first_task_context_query_orders_active_states_before_completed():
    ctx = NS(tenant_id=uuid4(), category_id=uuid4())
    project = NS(id=uuid4(), product_id=uuid4())
    sql = str(task_ctx.task_query(ctx, project).compile(dialect=postgresql.dialect()))
    assert "ORDER BY CASE WHEN (work_task_currents.state IN" in sql
    assert "work_task_currents.task_id" in sql


def test_supply_commitments_are_read_per_project_build_without_raw_history(harness, monkeypatch):
    """P149: intake revises the current supplier commitment instead of adding a duplicate.
    One read gives every project Build with material names, so no BOM read is needed."""
    from pdos_next.domain.builds.configurations import service as configurations
    from pdos_next.domain.manufacturing.supply_commitments import service as supply

    build_id = UUID(int=301)
    with pytest.raises(DomainError, match="可读出站范围"):
        harness.port.call(harness.scope, {"build_id": str(build_id)},
                          name="supply.commitment.read")
    material = str(UUID(int=401))
    harness.rows = [NS(id=build_id, engineering_configuration_id=UUID(int=501))]
    monkeypatch.setattr(supply, "build_view", lambda *_: {
        "build": {"id": str(build_id), "revision": 2, "name": "EVT-1", "owner_id": "x"},
        "demand_status": "current",
        "lines": [{"item_id": "shell", "material_id": material, "unit": "ea",
                   "required_quantity": "10", "commitments": ["c"], "open_commitments": 1,
                   "check_due": 0, "actual": {}}],
        "commitments": [{"commitment_id": "c", "revision": 1, "state": "open",
                         "material_id": material, "ai_written": False,
                         "follow_up": {"check_due": False},
                         "body": {"supplier_ref": "SYN", "quantity": "500", "unit": "ea",
                                  "promised_at": "2026-11-25T01:00:00+00:00",
                                  "check_at": "2026-11-26T01:00:00+00:00",
                                  "text": "外壳料 11 月 25 日交 500 套",
                                  "sources": ["never returned"]}}],
        "has_more": False, "kit_rule": "承诺不计入库存与齐套。",
    })
    monkeypatch.setattr(configurations, "get_engineering", lambda *_: (None, {"bom": {"lines": [
        {"part_id": material, "part": {"id": material, "name": "外壳料"}}]}}))
    for arguments in ({"build_id": str(build_id)}, {}):
        value = harness.port.call(harness.scope, arguments, name="supply.commitment.read")
        [block] = value["builds"]
        assert value["has_more_builds"] is False
        [item] = block["commitments"]
        assert item["item_id"] == "shell" and item["commitment_id"] == "c" and item["revision"] == 1
        assert item["material_name"] == "外壳料" and block["lines"][0]["name"] == "外壳料"
        # No write field look-alikes: check_at is the server's follow-up time, not an input.
        assert "sources" not in item and "body" not in item and "history" not in item
        assert "check_at" not in item
        assert block["build"] == {"id": str(build_id), "revision": 2, "name": "EVT-1"}
    harness.rows = [NS(id=UUID(int=600 + n), engineering_configuration_id=UUID(int=501))
                    for n in range(11)]
    assert harness.port.call(harness.scope, {}, name="supply.commitment.read")[
        "has_more_builds"] is True