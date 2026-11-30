from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from pdos_agent_runtime.graph import registered_graph_context
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.types import ModelTurn
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.core.models import Grant, now
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderError, ProviderRoute, ProviderUsage
from tests.agent.kernel.test_transactions import run


def configured_route():
    return ProviderRoute(
        "openai-compatible",
        "https://synthetic-provider.test/v1",
        "synthetic-model",
        SecretStr("synthetic-not-a-real-secret"),
        "synthetic@1",
        context_window_tokens=200_000,
    )


def turn(gateway, scope):
    with registered_graph_context("xiaopai"):
        return gateway.turn(
            scope,
            system="frozen",
            messages=[{"role": "user", "content": "synthetic"}],
            tools=[],
            output_schema={"type": "object"},
        )


class Client:
    def __init__(self, callback):
        self.callback, self.calls = callback, 0

    def turn(self, *args, **kwargs):
        self.calls += 1
        return self.callback(kwargs)

    def close(self):
        pass


def test_provider_call_requires_registered_graph_and_replays_saved_request(setup):
    store, scope = run(setup)
    continuation = {"protocol": "openai-compatible", "route_digest": configured_route().digest,
                    "message": {"role": "assistant", "content": "done",
                                "reasoning_content": "synthetic private replay context"}}
    client = Client(
        lambda _: ModelTurn("done", usage=ProviderUsage(12, 3), structured={"ok": True},
                            continuation=continuation)
    )
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    with pytest.raises(DomainError):
        gateway.turn(scope, system="x", messages=[], tools=[], output_schema={})
    assert client.calls == 0
    first = turn(gateway, scope)
    restored = turn(gateway, scope)
    assert first.structured == restored.structured == {"ok": True} and client.calls == 1
    assert first.continuation == restored.continuation == continuation
    with store.transaction(scope) as (session, row):
        assert row.held_tokens == 0 and row.used_tokens == 15
        saved = session.scalar(select(AgentToolCall.result).where(
            AgentToolCall.run_id == row.id, AgentToolCall.tool == "model"))
        assert set(saved["context_budget"]["segments"]) == {
            "system", "tools", "skills", "envelope", "history", "loop",
        }
        assert saved["context_budget"]["window"] == 200_000
        assert saved["context_budget"]["window_configured"] is True
    changed = AgentGateway(
        store, route_for=lambda _: replace(configured_route(), version="synthetic@2"), client=client
    )
    with pytest.raises(DomainError) as e:
        turn(changed, scope)
    assert e.value.code == "VERSION_CONFLICT" and client.calls == 1
    same_revision_wrong_model = AgentGateway(
        store,
        cost_required=False,
        route_for=lambda _: replace(configured_route(), model="different-model"),
        client=client,
    )
    with pytest.raises(DomainError) as error:
        turn(same_revision_wrong_model, scope)
    assert error.value.code == "VERSION_CONFLICT" and client.calls == 1


def test_private_run_without_agreement_proceeds_and_receipts_none(setup):
    # P26: the agreement registry is optional; an unsigned provider is not blocked.
    store, scope = run(setup, private_context=True, data_categories=("customer_original",))
    client = Client(lambda _: ModelTurn(usage=ProviderUsage(1, 1), structured={"ok": True}))
    turn(
        AgentGateway(
            store, cost_required=False, route_for=lambda _: configured_route(), client=client
        ),
        scope,
    )
    assert client.calls == 1
    with store.transaction(scope) as (_, row):
        assert row.held_tokens == 0 and row.versions["provider_key"]


def test_run_provider_identity_cannot_change_between_model_calls(setup):
    store, scope = run(setup)
    client = Client(lambda _: ModelTurn(usage=ProviderUsage(1, 1), structured={"ok": True}))
    provider = ["synthetic@1"]
    gateway = AgentGateway(
        store,
        cost_required=False,
        route_for=lambda _: configured_route(),
        provider_for=lambda *_: provider[0],
        client=client,
    )
    turn(gateway, scope)
    provider[0] = "different-provider"
    with pytest.raises(DomainError) as error:
        turn(gateway, scope)
    assert error.value.code == "VERSION_CONFLICT" and client.calls == 1
    with store.transaction(scope) as (_, row):
        assert row.versions["provider_key"] == "synthetic@1" and row.held_tokens == 0


def test_generic_capability_graph_cannot_bypass_registered_xiaopai_gateway(setup):
    from pdos_agent_runtime.graph import execute_graph

    store, scope = run(setup)
    client = Client(lambda _: pytest.fail("Only the registered 小Pai graph may call this model"))
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )

    def old_capability(_):
        return gateway.turn(scope, system="fixed", messages=[], tools=[], output_schema={})

    with pytest.raises(DomainError) as error:
        execute_graph(old_capability, {}, thread_id="synthetic-old-capability")
    assert error.value.code == "FORBIDDEN_SCOPE" and client.calls == 0


def test_prompt_is_fixed_and_tool_disclosure_only_grows_per_isolation(setup):
    store, scope = run(setup)
    client = Client(lambda _: ModelTurn(structured={"ok": True}, usage=ProviderUsage(1, 1)))
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    turn(gateway, scope)
    with registered_graph_context("xiaopai"):
        gateway.turn(
            scope.child("research"),
            system="child frozen",
            messages=[],
            tools=[{"name": "research.read"}],
            output_schema={},
        )
        # The trusted graph progressively discloses tools after loading a skill.
        # Extending an empty main list is allowed; shrinking it or changing the
        # system prefix remains a conflict, independently of the child list.
        gateway.turn(scope, system="frozen",
            messages=[{"role": "user", "content": "synthetic"}],
            tools=[{"name": "different"}], output_schema={})
        for changes in ({"system": "changed"}, {"tools": []}):
            with pytest.raises(DomainError) as error:
                gateway.turn(
                    scope,
                    **{
                        "system": "frozen",
                        "messages": [{"role": "user", "content": "synthetic"}],
                        "tools": [{"name": "different"}],
                        "output_schema": {},
                        **changes,
                    },
                )
            assert error.value.code == "VERSION_CONFLICT"
    assert client.calls == 3


def test_scope_revocation_during_call_frees_slot_without_revealing_result(setup):
    store, scope = run(setup)

    def revoke(_):
        with Session(setup.admin) as s, s.begin():
            grant = s.scalar(
                select(Grant).where(
                    Grant.tenant_id == setup.tenant, Grant.principal_id == setup.agent
                )
            )
            grant.expires_at = now() - timedelta(seconds=1)
        return ModelTurn(
            "private result", usage=ProviderUsage(12, 3), structured={"private": "result"}
        )

    client = Client(revoke)
    with pytest.raises(DomainError) as e:
        turn(
            AgentGateway(
                store, cost_required=False, route_for=lambda _: configured_route(), client=client
            ),
            scope,
        )
    assert e.value.code == "FORBIDDEN_SCOPE"
    with Session(setup.admin) as s:
        row = s.get(AgentRun, scope.run_id)
        call = s.scalar(select(AgentToolCall).where(AgentToolCall.run_id == scope.run_id))
        assert (
            row.held_tokens == 0
            and row.used_tokens > 0
            and call.state == "unknown"
            and call.result is None
        )
    assert (
        store.release_call(
            replace(scope, requester_id=uuid4()), call.id, error="SOURCE_UNAVAILABLE"
        )
        is False
    )


def _model_rows(store, scope):
    with store.transaction(scope) as (s, row):
        calls = s.scalars(select(AgentToolCall).where(
            AgentToolCall.run_id == scope.run_id, AgentToolCall.tool == "model",
        ).order_by(AgentToolCall.created_at)).all()
        return row.held_tokens, row.used_tokens, [
            (c.state, c.error_code, c.charged_tokens, c.provider_request_id) for c in calls
        ]


@pytest.fixture
def no_pause(monkeypatch):
    monkeypatch.setattr("pdos_next.agent.governance.gateway.sleep", lambda _: None)


def test_a_cut_off_request_is_charged_at_its_estimate_and_asked_again(setup, no_pause):
    # P185: a model request runs no business action. When it is cut off, what is
    # unknown is its cost, charged at the reserved ceiling. Waiting five minutes to
    # reconcile it learned nothing and failed the whole run.
    store, scope = run(setup)
    replies = iter([
        ProviderError("PROVIDER_RESULT_UNKNOWN", unknown=True, request_id="synthetic-cut",
                      cause="stream_incomplete_nofinish_nousage"),
        ModelTurn("done", usage=ProviderUsage(12, 3), structured={"ok": True}),
    ])

    def reply(_):
        value = next(replies)
        if isinstance(value, Exception):
            raise value
        return value

    client = Client(reply)
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    first = turn(gateway, scope)
    assert first.structured == {"ok": True} and client.calls == 2
    held, used, rows = _model_rows(store, scope)
    (cut_state, cut_code, cut_charge, cut_request), (state, code, charge, _) = rows
    # The cut-off call is closed, not left open, and is never free.
    assert (cut_state, cut_code, cut_request) == (
        "failed", "EXTERNAL_OUTCOME_UNKNOWN", "synthetic-cut")
    assert cut_charge > 15 and (state, code, charge) == ("completed", None, 15)
    assert held == 0 and used == cut_charge + 15
    events = [e["body"] for e in store.events(scope)]
    [resent] = [e for e in events if e["type"] == "model_resent"]
    assert resent["attempt"] == 2 and resent["cause"] == "stream_incomplete_nofinish_nousage"
    # A retried node follows the closed request to the settled one; nothing is sent.
    assert turn(gateway, scope).structured == {"ok": True} and client.calls == 2


def test_resends_are_bounded_and_leave_no_call_open(setup, no_pause):
    store, scope = run(setup)

    def unknown(_):
        raise ProviderError("PROVIDER_RESULT_UNKNOWN", unknown=True, cause="ReadTimeout")

    client = Client(unknown)
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    for _ in range(2):
        with pytest.raises(DomainError) as e:
            turn(gateway, scope)
        # The graph ends the run with what it has; there is nothing to reconcile.
        assert e.value.reason == "MODEL_REPLY_UNAVAILABLE"
        assert e.value.code == "SOURCE_UNAVAILABLE"
        assert client.calls == 3
    held, _, rows = _model_rows(store, scope)
    assert held == 0 and [row[:2] for row in rows] == [
        ("failed", "EXTERNAL_OUTCOME_UNKNOWN")] * 3
    assert all(row[2] > 0 for row in rows)


def test_a_complete_but_invalid_reply_is_charged_as_used_and_asked_again(setup, no_pause):
    store, scope = run(setup)
    replies = iter([
        ProviderError("PROVIDER_INVALID_RESPONSE", usage=ProviderUsage(10, 2),
                      request_id="synthetic-invalid", cause="duplicate_call_ids"),
        ModelTurn("done", usage=ProviderUsage(12, 3), structured={"ok": True}),
    ])

    def reply(_):
        value = next(replies)
        if isinstance(value, Exception):
            raise value
        return value

    client = Client(reply)
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    assert turn(gateway, scope).structured == {"ok": True} and client.calls == 2
    held, used, rows = _model_rows(store, scope)
    assert [row[:3] for row in rows] == [
        ("failed", "SOURCE_UNAVAILABLE", 12), ("completed", None, 15)]
    assert held == 0 and used == 27


def test_other_provider_failures_are_not_resent(setup, no_pause):
    store, scope = run(setup)

    def refused(_):
        raise ProviderError("PROVIDER_REFUSAL", usage=ProviderUsage(10, 2))

    client = Client(refused)
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    with pytest.raises(DomainError) as e:
        turn(gateway, scope)
    assert e.value.reason == "SOURCE_UNAVAILABLE" and client.calls == 1
    # A resend decision for a different call in the same run cannot authorize this one.
    store.emit(scope, {"type": "model_resent", "attempt": 2, "call_id": str(uuid4())})
    with pytest.raises(DomainError) as replay:
        turn(gateway, scope)
    assert replay.value.code == "EXTERNAL_OUTCOME_UNKNOWN" and client.calls == 1


def test_a_local_failure_after_dispatch_is_asked_again_and_names_its_cause(setup, no_pause):
    # 11-23, run 37a2cdd8: the worker's connection pool ran dry while a reply was
    # streaming. The call was recorded as unknown with no cause at all.
    store, scope = run(setup)
    replies = iter([TimeoutError("synthetic pool"),
                    ModelTurn("done", usage=ProviderUsage(12, 3), structured={"ok": True})])

    def reply(_):
        value = next(replies)
        if isinstance(value, Exception):
            raise value
        return value

    client = Client(reply)
    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=client
    )
    assert turn(gateway, scope).structured == {"ok": True} and client.calls == 2
    [resent] = [e["body"] for e in store.events(scope) if e["body"]["type"] == "model_resent"]
    assert resent["cause"] == "TimeoutError" and "synthetic pool" not in str(resent)


def test_gateway_streams_answer_text_delta_for_main_and_blocks_subtasks_and_raw_deltas(setup):
    store, scope = run(setup)

    def emitting(args):
        args["emit"]({"type": "text_delta", "text": "private raw delta"})
        args["emit"]({"type": "answer_text_delta", "text": "主会话公开草稿。"})
        return ModelTurn("主会话公开草稿。", usage=ProviderUsage(10, 4), structured={"ok": True})

    gateway = AgentGateway(
        store, cost_required=False, route_for=lambda _: configured_route(), client=Client(emitting)
    )
    main_events, child_events = [], []
    with registered_graph_context("xiaopai"):
        gateway.turn(
            scope,
            system="frozen",
            messages=[{"role": "user", "content": "synthetic"}],
            tools=[],
            output_schema={"type": "object"},
            emit=main_events.append,
        )
        gateway.turn(
            scope.child("research"),
            system="child frozen",
            messages=[{"role": "user", "content": "subtask"}],
            tools=[],
            output_schema={"type": "object"},
            emit=child_events.append,
        )
    assert main_events == [{"type": "answer_text_delta", "text": "主会话公开草稿。"}]
    assert child_events == []
