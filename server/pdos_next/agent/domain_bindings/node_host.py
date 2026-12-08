"""Activity-side scope reconstruction, private messages and ledger recovery."""

from uuid import UUID

from sqlalchemy import select

from pdos_next.agent.kernel.bindings import VerifiedResolution
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.run_lease import attempt_scope, check_attempt, lease_watch, run_lease
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.agent.session.node_spans import node_span
from pdos_next.core.service import digest
from pdos_next.errors import DomainError
from pdos_next.workflows.graph_nodes import dependency

CONTINUATION_REF = "provider_continuation_ref"


class PluginHooks:
    def __init__(self, store, engine, verifiers):
        self.verifiers = verifiers
        self.store, self.engine = store, engine
        self._continuations = {}

    def _state(self, scope, state):
        with self.store.transaction(scope, lock=True) as (session, row):
            if row.state != state:
                row.state = state
                from pdos_next.agent.session.process_view import record_state

                record_state(session, row)

    def _resolved(self, scope, wait):
        # The node starts again from its top when it is resumed, so this runs twice:
        # once to record the wait, once with the committed answer reference.
        self._state(scope, "waiting_input")
        resumed = wait()
        from pdos_next.agent.session.resolution_inputs import resolve

        if not isinstance(resumed, dict) or set(resumed) != {"answer_ref"}:
            raise DomainError("FORBIDDEN_SCOPE", "恢复输入须是服务器已提交的答复引用。")
        answer = resolve(self.engine, scope, resumed["answer_ref"], self.verifiers)
        self._state(scope, "running")
        return answer

    def answer(self, scope, wait):
        answer = self._resolved(scope, wait)
        if isinstance(answer, VerifiedResolution):
            raise DomainError("FORBIDDEN_SCOPE", "当前检查点没有该待采用候选。")
        return answer

    def resolution(self, scope, wait):
        trusted = self._resolved(scope, wait)
        if not isinstance(trusted, VerifiedResolution):
            raise DomainError("FORBIDDEN_SCOPE", "普通答复不能释放确认等待。")
        return trusted.envelope(), trusted

    def steers(self, scope, seen):
        """P180: this run's mid-run messages that are not in its context yet."""
        from pdos_next.agent.session.steering import unread

        with self.store.transaction(scope) as (session, _):
            return unread(session, scope.run_id, seen)

    def _call(self, session, scope, call_id):
        call = session.get(AgentToolCall, UUID(str(call_id)))
        if (
            not call
            or call.tenant_id != scope.tenant_id
            or call.run_id != scope.run_id
            or call.state != "completed"
            or not isinstance(call.result, dict)
        ):
            raise DomainError("FORBIDDEN_SCOPE", "执行图引用的调用不在当前运行的账本中。")
        return call

    def hydrate(self, scope, messages):
        if not any(CONTINUATION_REF in message for message in messages):
            return messages
        restored = []
        with self.store.transaction(scope) as (session, _):
            for message in messages:
                reference = message.get(CONTINUATION_REF)
                if reference is None:
                    restored.append(message)
                    continue
                call = self._call(session, scope, reference)
                saved = call.result.get("continuation")
                if call.tool != "model" or saved is None:
                    raise DomainError("FORBIDDEN_SCOPE", "原模型调用没有可续接的协议数据。")
                self._continuations[digest(saved)] = str(call.id)
                value = {k: v for k, v in message.items() if k != CONTINUATION_REF}
                restored.append({**value, "provider_continuation": saved})
        return restored

    def dehydrate(self, scope, messages):
        if not any("provider_continuation" in message for message in messages):
            return messages
        packed = []
        with self.store.transaction(scope) as (session, _):
            for message in messages:
                saved = message.get("provider_continuation")
                if saved is None:
                    packed.append(message)
                    continue
                reference = self._continuations.get(digest(saved))
                if reference is None:
                    # The turn just returned: its completed row is in this run's ledger.
                    for call in session.scalars(
                        select(AgentToolCall)
                        .where(
                            AgentToolCall.run_id == scope.run_id,
                            AgentToolCall.tool == "model",
                            AgentToolCall.state == "completed",
                        )
                        .order_by(AgentToolCall.created_at.desc())
                        .limit(20)
                    ):
                        if (
                            isinstance(call.result, dict)
                            and call.result.get("continuation") == saved
                        ):
                            reference = str(call.id)
                            break
                if reference is None:
                    raise DomainError("SOURCE_UNAVAILABLE", "模型续接数据缺少账本记录。")
                value = {k: v for k, v in message.items() if k != "provider_continuation"}
                packed.append({**value, CONTINUATION_REF: reference})
        return packed

    def pack(self, scope, entry):
        value = entry["value"]
        reference = value.get("execution_ref") if isinstance(value, dict) else None
        if (
            entry["tier"] != "READ"
            or not isinstance(reference, dict)
            or not reference.get("call_id")
        ):
            # Receipts, errors and skill bodies are small and have no read-ledger row.
            return entry
        raw = {key: child for key, child in value.items() if key != "execution_ref"}
        return {**entry, "value": {"ledger_ref": reference, "result_digest": digest(raw)}}

    def unpack(self, scope, entries):
        if not any(self._packed(entry) for entry in entries):
            return entries
        restored = []
        with self.store.transaction(scope) as (session, _):
            for entry in entries:
                if not self._packed(entry):
                    restored.append(entry)
                    continue
                packed = entry["value"]
                call = self._call(session, scope, packed["ledger_ref"]["call_id"])
                tool_matches = call.tool == entry["tool"]
                if not tool_matches:
                    from .primitive_facades import FACADE_TARGETS, resolve_call_target

                    if call.tool in FACADE_TARGETS:
                        target_name, _ = resolve_call_target(session, call)
                        tool_matches = target_name == entry["tool"]
                if not tool_matches or digest(call.result) != packed["result_digest"]:
                    raise DomainError("FORBIDDEN_SCOPE", "账本中的读取结果与执行图记录不一致。")
                restored.append(
                    {
                        **entry,
                        "value": {
                            **call.result,
                            "execution_ref": packed["ledger_ref"],
                        },
                    }
                )
        return restored

    @staticmethod
    def _packed(entry):
        value = entry.get("value") if isinstance(entry, dict) else None
        return isinstance(value, dict) and set(value) == {"ledger_ref", "result_digest"}

    def final(self, scope, output):
        actions = output.get("result", {}).get("actions")
        if not isinstance(actions, list):
            return output
        return {**output, "result": {**output["result"], "actions": self.unpack(scope, actions)}}


def _no_open_model_call(store, scope):
    """Never send a main-graph model request while an earlier one has no known outcome.

    The gateway already refuses to repeat the same request. This also covers a retry
    whose request no longer hashes the same (route or calibration changed meanwhile):
    the main graph has one model call in flight at a time, so any ``started`` or
    ``unknown`` row means a request may have been sent and must be reconciled.
    """
    with store.transaction(scope) as (session, _):
        open_call = session.scalar(
            select(AgentToolCall)
            .where(
                AgentToolCall.run_id == scope.run_id,
                AgentToolCall.tool == "model",
                AgentToolCall.state.in_(("started", "unknown")),
                AgentToolCall.execution_binding["isolation"].astext == "main",
            )
            .limit(1)
        )
        found = (open_call.id, open_call.state) if open_call else None
    if found is None:
        return
    if found[1] == "started":
        store.release_call(scope, found[0], unknown=True, error="EXTERNAL_OUTCOME_UNKNOWN")
    raise DomainError(
        "EXTERNAL_OUTCOME_UNKNOWN",
        "原模型调用须按回执对账，不能盲目重发。",
        detail={"call_id": str(found[0])},
    )


def bound_scope(store, context, epoch):
    scope = store.scope(
        tenant_id=UUID(context["tenant_id"]),
        requester_id=UUID(context["requester_id"]),
        writer_id=UUID(context["writer_id"]),
        category_id=UUID(context["category_id"]) if context["category_id"] else None,
        run_id=UUID(context["subject_id"]),
    )
    if epoch != scope.cancel_epoch:
        raise DomainError("CANCELLED_RUN", "运行已取消。")
    return scope


def run_node(name, state, context, stop):
    from pdos_next.agent.domain_bindings.host import BoundHost
    from pdos_next.agent.domain_bindings.tools import default_registry
    from pdos_next.agent.session.activities import KernelActivities

    store = dependency("kernel_store")
    engine = store.engine
    adapters = getattr(engine, "_pdos_agent_kernel_adapters", None)
    if adapters is None:
        raise DomainError("SOURCE_UNAVAILABLE", "当前模型未配置，AI 暂不可用。")
    scope = bound_scope(store, context, state.get("cancel_epoch"))
    if state.get("run_id", str(scope.run_id)) != str(scope.run_id):
        raise DomainError("CANCELLED_RUN", "运行已取消。")
    host = BoundHost(store, adapters)
    host.superseded = stop
    try:
        # One attempt works on a run at a time; an attempt Temporal gave up may
        # still be on its thread, and stops at its next safe point (D243). A lease
        # whose connection dropped stops the attempt the same way (D358).
        # node_span records this attempt's queue, lease and node time (W19).
        with (
            node_span(store, scope, name) as span,
            run_lease(engine, scope.run_id, waiting=lambda: check_attempt(stop)) as lease,
            lease_watch(lease, stop),
            attempt_scope(stop),
        ):
            span.leased()
            kernel = AgentKernel(
                host,
                adapters.tool_registry or default_registry(),
                catalog=host.catalog,
            )
            preload = (
                KernelActivities(engine).preload(scope, adapters)
                if name == "prepare_context"
                else ()
            )
            if name == "model":
                _no_open_model_call(store, scope)
            nodes = kernel.nodes(
                scope,
                preload=preload,
                hooks=PluginHooks(store, engine, kernel.registry.resolution_verifiers),
            )
            return nodes[name](state)
    finally:
        host.gateway.close()
