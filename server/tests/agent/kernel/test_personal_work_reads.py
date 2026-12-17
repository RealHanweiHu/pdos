"""D675 personal cross-project work read tool: registration, disclosure, authority, and restore."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from uuid import UUID

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings import personal_work_reads as module
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.domain_bindings.domain_adapter import DomainCommands
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.disclosure import disclosed_names
from pdos_next.agent.kernel.types import RunScope
from pdos_next.errors import DomainError


def _scope(**overrides):
    base = RunScope(
        tenant_id=UUID(int=1),
        category_id=None,
        product_id=None,
        run_id=UUID(int=4),
        session_id=UUID(int=5),
        requester_id=UUID(int=6),
        writer_id=UUID(int=7),
        project_id=None,
        data_categories=frozenset({"internal"}),
    )
    return replace(base, **overrides)


@pytest.mark.parametrize(
    "field",
    [
        "tenant_id",
        "requester_id",
        "actor_id",
        "principal_id",
        "owner_id",
        "run_id",
        "private_context",
        "data_categories",
    ],
)
def test_personal_work_read_schema_rejects_authority_and_identity_fields(field):
    with pytest.raises(ValidationError):
        module.PersonalWorkReadInput.model_validate({field: str(UUID(int=9))})


def test_my_work_read_registered_disclosed_and_isolated_from_subtasks():
    registry = default_registry()
    adapters = Bootstrap(NS()).adapters()
    spec = registry.get("my_work.read")
    assert spec.tier == "READ" and spec.operation_key is None
    assert spec.scope_requires == ()
    assert spec.parallel_safe is True
    assert spec.isolations == frozenset({"main"})
    assert "my_work.read" in adapters.read_tools
    assert "my_work.read" in adapters.read_restores

    personal = set(disclosed_names(registry, scope=_scope()))
    category = set(disclosed_names(registry, scope=_scope(category_id=UUID(int=2))))
    project = set(
        disclosed_names(
            registry,
            scope=_scope(category_id=UUID(int=2), product_id=UUID(int=3), project_id=UUID(int=8)),
        )
    )
    assert "my_work.read" in personal
    assert "my_work.read" in category
    assert "my_work.read" in project
    for isolation in ("extract", "research", "mcp", "assistant_extract", "assistant_compare"):
        assert "my_work.read" not in {d["name"] for d in registry.definitions(isolation)}


def test_authorize_allows_personal_narrowing_and_rejects_scope_expansion():
    registry = default_registry()
    personal = _scope()
    cat_a, cat_b = UUID(int=10), UUID(int=11)
    proj_a, proj_b = UUID(int=20), UUID(int=21)

    # Personal run may omit or narrow by category_id / project_id.
    authorized = registry.authorize(personal, "my_work.read", {}, {}, lambda *_: True)
    assert authorized.name == "my_work.read"
    assert (
        registry.authorize(
            personal,
            "my_work.read",
            {"queue": "tasks", "category_id": str(cat_a), "project_id": str(proj_a)},
            {},
            lambda *_: True,
        ).name
        == "my_work.read"
    )
    # Identity spoofing is blocked at authorize() even before the handler runs.
    with pytest.raises(DomainError, match="运行权限或身份"):
        registry.authorize(
            personal, "my_work.read", {"requester_id": str(UUID(int=99))}, {}, lambda *_: True
        )

    # Category-bound run may omit or echo its category, never expand to another category.
    cat_scope = _scope(category_id=cat_a)
    registry.authorize(cat_scope, "my_work.read", {"category_id": None}, {}, lambda *_: True)
    registry.authorize(cat_scope, "my_work.read", {"category_id": str(cat_a)}, {}, lambda *_: True)
    with pytest.raises(DomainError, match="服务器绑定范围不同"):
        registry.authorize(
            cat_scope, "my_work.read", {"category_id": str(cat_b)}, {}, lambda *_: True
        )

    # Project-bound run cannot switch to another project.
    proj_scope = _scope(category_id=cat_a, product_id=UUID(int=12), project_id=proj_a)
    registry.authorize(proj_scope, "my_work.read", {"project_id": str(proj_a)}, {}, lambda *_: True)
    with pytest.raises(DomainError, match="服务器绑定范围不同"):
        registry.authorize(
            proj_scope, "my_work.read", {"project_id": str(proj_b)}, {}, lambda *_: True
        )


def test_handler_guards_isolation_cursor_data_category_and_restore(monkeypatch):
    scope = _scope()
    fields = asdict(scope)
    fields["id"] = fields.pop("run_id")
    run = NS(**fields, state="running", reverted_at=None, versions={})
    actor = NS(id=scope.requester_id, active=True, kind="human")
    state = NS(
        scope=scope,
        run=run,
        actor=actor,
        authority_calls=0,
        as_of=datetime(2026, 11, 24, 12, 0, tzinfo=UTC),
        items=[{"id": str(UUID(int=500)), "task": {"title": "EVT 打样"}}],
    )

    @contextmanager
    def writer_tx(bound):
        assert bound == state.scope
        yield NS(get=lambda *_: state.run), state.run

    @contextmanager
    def personal_tx(engine, tenant_id, *, actor_id, requester_id, category_id, read_snapshot):
        assert tenant_id == state.scope.tenant_id
        assert actor_id == state.scope.requester_id
        assert requester_id == state.scope.requester_id
        assert category_id is None
        assert read_snapshot is True
        yield NS(
            get=lambda model, _id: state.run if model.__name__ == "AgentRun" else state.actor,
            scalar=lambda _q: state.as_of,
        )

    def fake_project_work(_session, _ctx, queue, **kwargs):
        return (
            {
                "total_records": len(state.items) if queue == "tasks" else 0,
                "has_more": False,
                "next_cursor": None,
                "items": list(state.items) if queue == "tasks" else [],
            },
            False,
        )

    def fake_attention(_session, _ctx, queue, **kwargs):
        return (
            {"total_records": 0, "has_more": False, "next_cursor": None, "items": []},
            False,
        )

    monkeypatch.setattr(module, "tenant_session", personal_tx)
    monkeypatch.setattr(module, "_read_project_work", fake_project_work)
    monkeypatch.setattr(module, "_read_attention", fake_attention)
    overview = {"counts": {"decide": 2, "do": 1, "wait": 0, "reminder": 2, "late": 0}}

    def fake_overview(engine, ctx, *, projects_only, category_id, project_id):
        assert engine == "synthetic" and ctx.requester_id == scope.requester_id
        return (None if projects_only or category_id or project_id else dict(overview)), {
            "items": [{"name": "A2", "stage": "概念", "private": True}],
            "total_records": 1,
            "unavailable_count": 0,
        }

    monkeypatch.setattr(module, "_overview", fake_overview)
    guide = {
        "tracks": ["产品经理起步"],
        "steps": [{
            "key": "category_materials", "track": "产品经理起步", "title": "给品类补第一批资料",
            "state": "ready", "why": "底稿", "action": "打开品类",
        }],
    }
    monkeypatch.setattr(module, "_getting_started", lambda _session, _ctx: guide)
    readiness = {"published_framework_count": 0, "gaps": ["尚未发布 NPI 框架"]}
    monkeypatch.setattr(module, "_readiness", lambda _session, _ctx: readiness)

    def authority(*_):
        state.authority_calls += 1

    port = module.PersonalWorkReads(
        NS(engine="synthetic", authority=authority, transaction=writer_tx), DomainCommands
    )

    with pytest.raises(DomainError, match="主对话运行"):
        port.call(replace(scope, isolation="extract"), {})
    assert state.authority_calls == 0

    with pytest.raises(DomainError, match="汇总模式不支持分页游标"):
        port.call(scope, {"queue": "all", "cursor": "abc"})
    assert state.authority_calls == 0

    # Missing internal data category is refused.
    state.scope = replace(scope, data_categories=frozenset({"public"}))
    state.run.data_categories = state.scope.data_categories
    with pytest.raises(DomainError, match="内部业务资料出站类别"):
        port.call(state.scope, {})

    # Valid personal overview call succeeds and runs pre+post authority checks.
    state.scope = scope
    state.run.data_categories = scope.data_categories
    state.authority_calls = 0
    first = port.call(scope, {})
    assert state.authority_calls == 2
    assert first["projection"] == module.PROJECTION
    assert first["principal_id"] == str(scope.requester_id)
    assert first["summary"]["tasks"] == 1
    assert first["buckets"]["tasks"]["items"] == state.items
    # P222: a personal conversation also gets the page's boards and the project list,
    # and a private project in it marks the read for the write guard.
    assert first["overview"] == overview
    assert first["getting_started"] == guide
    assert first["projects"]["items"] == [{"name": "A2", "stage": "概念"}]
    assert first[module.PRIVATE_MARK] is True
    only_projects = port.call(scope, {"queue": "projects"})
    assert only_projects["queue"] == "projects" and "overview" not in only_projects
    assert "getting_started" not in only_projects
    assert only_projects["projects"]["total_records"] == 1
    readiness_result = port.call(scope, {"queue": "readiness"})
    assert readiness_result["queue"] == "readiness"
    assert readiness_result["readiness"] == readiness
    assert "overview" not in readiness_result and "projects" not in readiness_result
    with pytest.raises(DomainError, match="汇总模式不支持分页游标"):
        port.call(scope, {"queue": "readiness", "cursor": "abc"})
    # A project conversation keeps to its project: no overview, no project list.
    state.scope = replace(scope, category_id=UUID(int=2), product_id=UUID(int=3),
                          project_id=UUID(int=8))
    for key in ("category_id", "product_id", "project_id"):
        setattr(state.run, key, getattr(state.scope, key))
    bound = port.call(state.scope, {})
    assert "overview" not in bound and "projects" not in bound and "getting_started" not in bound
    assert bound[module.PRIVATE_MARK] is False
    with pytest.raises(DomainError, match="只在个人对话中可读"):
        port.call(state.scope, {"queue": "projects"})
    with pytest.raises(DomainError, match="只在个人对话中可读"):
        port.call(state.scope, {"queue": "weekly"})
    with pytest.raises(DomainError, match="只在个人对话中可读"):
        port.call(state.scope, {"queue": "readiness"})
    state.scope = scope
    for key in ("category_id", "product_id", "project_id"):
        setattr(state.run, key, None)

    # Restore tolerates only a newer as_of timestamp and rejects changed items.
    state.as_of = datetime(2026, 11, 24, 12, 5, tzinfo=UTC)
    restored = port.restore(scope, {}, first)
    assert restored == first

    state.items = []
    with pytest.raises(DomainError, match="当前版本或权限已变化") as stale:
        port.restore(scope, {}, first)
    assert stale.value.code == "SOURCE_STALE"


def test_wording_names_every_kind_board_and_queue_the_read_can_return():
    """P7 (W12): the reply uses the pages' names, so each value the read returns needs one."""
    from typing import get_args

    from pdos_next.agent.domain_bindings import personal_work_reads as reads
    from pdos_next.domain.my_work import boards
    from pdos_next.domain.projects.work.schemas import State

    assert set(reads.WORDING["kinds"]) == set(boards.BOARD_OF)
    assert set(reads.WORDING["boards"]) == set(boards.BOARDS)
    assert set(get_args(State)) <= set(reads.WORDING["states"])
    assert {"tasks", "projects"} <= set(reads.WORDING["queues"])
    # D853: the promise queues are gone with internal commitments.
    assert not {"commitments", "received"} & set(reads.WORDING["queues"])
    assert all(isinstance(text, str) and text for group in ("queues", "boards", "kinds", "states")
               for text in reads.WORDING[group].values())


@pytest.mark.parametrize(("unavailable", "more"), [(0, True), (1, False), (0, False)])
def test_project_summary_reports_only_verified_totals(unavailable, more):
    result = module._project_counts(
        [{"health": "有风险", "delay_days": 2, "delay_state": "late"},
         {"health": None, "delay_days": None, "delay_state": "unknown"},
         # D880: a node finished 3 days late is "done", as on the manager cockpit.
         {"health": "正常", "delay_days": 3, "delay_state": "done"}],
        unavailable, more,
    )
    assert result["returned"] == 3
    assert result["total_records"] == (None if unavailable or more else 3)
    assert result["summary"] == {
        "health_counts": {"有风险": 1, "待核对": 1, "正常": 1}, "delayed": 1, "delay_unknown": 1,
        "complete": not unavailable and not more,
    }


def test_board_bucket_reports_the_queue_total_the_page_shows():
    """D877: the board page holds 20 rows, but its count is the whole queue's."""
    from pdos_next.agent.domain_bindings import personal_work_reads as reads

    rows = [{"key": f"task:{index}"} for index in range(20)]
    page = {"items": rows, "next_cursor": "c20", "total_records": 45}
    bucket = reads._bucket_from_board_page(page, 20)
    assert bucket["total_records"] == 45 and bucket["has_more"] is True
    assert len(bucket["items"]) == 20 and bucket["next_cursor"] == "c20"
    # A page that carries no count keeps the old lower bound.
    bucket = reads._bucket_from_board_page({"items": rows, "next_cursor": "c20"}, 20)
    assert bucket["total_records"] == 20 and bucket["has_more"] is True
