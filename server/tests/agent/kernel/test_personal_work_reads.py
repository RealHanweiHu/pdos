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

    # Restore tolerates only a newer as_of timestamp and rejects changed items.
    state.as_of = datetime(2026, 11, 24, 12, 5, tzinfo=UTC)
    restored = port.restore(scope, {}, first)
    assert restored == first

    state.items = []
    with pytest.raises(DomainError, match="当前版本或权限已变化") as stale:
        port.restore(scope, {}, first)
    assert stale.value.code == "SOURCE_STALE"
