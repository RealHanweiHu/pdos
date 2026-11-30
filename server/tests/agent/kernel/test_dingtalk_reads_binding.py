"""The DingTalk read binding opens its own read snapshot (D794).

It used to pass `read_snapshot=True` to `commands.transaction`, which takes no such
argument: with a DingTalk application configured, every `dingtalk.*.read` raised
TypeError and the whole run closed as INTERNAL_ERROR.
"""

from contextlib import contextmanager
from types import SimpleNamespace as NS
from uuid import UUID

from pdos_next.agent.domain_bindings import dingtalk_reads as module
from pdos_next.agent.domain_bindings.domain_adapter import DomainCommands
from pdos_next.agent.kernel.types import RunScope


def test_todos_read_uses_a_read_snapshot_for_the_runs_own_identities(monkeypatch):
    scope = RunScope(
        tenant_id=UUID(int=1), category_id=None, product_id=None, run_id=UUID(int=4),
        session_id=UUID(int=5), requester_id=UUID(int=6), writer_id=UUID(int=7),
        project_id=None, data_categories=frozenset({"internal"}),
    )
    engine = NS(_pdos_dingtalk=object())
    opened, run = [], NS(id=scope.run_id)

    @contextmanager
    def snapshot(bound_engine, tenant_id, **binding):
        opened.append((bound_engine, tenant_id, binding))
        yield NS(get=lambda _model, _id: run)

    class Service:
        def __init__(self, runtime):
            assert runtime is engine._pdos_dingtalk

        def read_todos(self, session, ctx, payload, *, allow_run):
            assert allow_run is True and ctx.requester_id == scope.requester_id
            return {"provider": "dingtalk", "items": [], "is_done": payload.is_done}

    monkeypatch.setattr(module, "tenant_session", snapshot)
    monkeypatch.setattr(module, "DingTalkWorkspaceService", Service)
    monkeypatch.setattr(module, "check_run_binding", lambda *_args, **_kwargs: None)
    # The real commands class, so a keyword it does not accept fails here as it did live.
    commands = DomainCommands.__new__(DomainCommands)
    commands.engine = engine
    reads = module.DingTalkReads(NS(authority=lambda *_: None), commands)

    assert reads.todos(scope, {"is_done": False}) == {
        "provider": "dingtalk", "items": [], "is_done": False,
    }
    assert opened == [(engine, scope.tenant_id, {
        "actor_id": scope.writer_id, "requester_id": scope.requester_id,
        "category_id": None, "read_snapshot": True,
    })]
