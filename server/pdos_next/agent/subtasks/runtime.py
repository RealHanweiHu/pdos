"""Execute one plugin node against sealed sources. Temporal carries only ledger references."""

from uuid import UUID, uuid5

from pdos_next.agent.kernel.bindings import ReadSource
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.agent.session.read_execution import ReadBinding
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .profiles import ProfilePaused, drive_profiles


class PrivateMessages:
    """Node transcripts live in immutable private artifacts accessible to the Activity."""

    def answer(self, *_):
        raise DomainError("SOURCE_UNAVAILABLE", "隔离子任务须由主图澄清。")

    def resolution(self, *_):
        raise DomainError("FORBIDDEN_SCOPE", "隔离子任务不能等待领域确认。")

    def hydrate(self, scope, messages):
        return messages

    dehydrate = hydrate
    pack = hydrate
    unpack = hydrate
    final = hydrate


def next_node(name, state):
    if name == "verify":
        return "done" if state["output"] else "model"
    if name == "model":
        if state["calls"]:
            return "tools"
        if state["output"].get("status") == "needs_input":
            raise DomainError("SOURCE_UNAVAILABLE", "隔离子任务须由主图澄清。")
        return "verify" if state["output"] else "model"
    return "model"


class ProfileBatch:
    def __init__(self, parent, call_id, *, node="prepare_context", previous=None, seals=None):
        self.admitting = call_id is None
        self.seals = dict(seals or {})
        self.artifacts = parent.adapters.subtask_artifacts
        self.registry = parent.adapters.tool_registry
        self.catalog = parent.catalog
        self.call_id = UUID(str(call_id)) if call_id else None
        self.node = node
        self.previous = previous or {}
        self.entries = {}
        self.paused = False
        self.error = None

    def bind_claim(self, call_id):
        if self.call_id and self.call_id != call_id:
            raise DomainError("FORBIDDEN_SCOPE", "任务认领引用已变化。")
        self.call_id = call_id

    def external_read(self, request_digest):
        if self.admitting:
            self.seals["external_request"] = request_digest
            raise ProfilePaused()
        if self.seals.get("external_request") != request_digest:
            raise DomainError("SOURCE_STALE", "外部读取目标或参数已变化。")

    def source_read_time(self, observed_at):
        return self.seals.setdefault("source_read_at", observed_at)

    def settlement(self, result):
        # A fully structured source may need no model turns. Its first result
        # pins the input view; the child rechecks it before publishing to the ledger.
        if self.admitting or (self.node == "prepare_context" and not self.entries):
            self.seals["structured_result"] = digest(result)
            raise ProfilePaused()
        if "structured_result" in self.seals and self.seals["structured_result"] != digest(result):
            raise DomainError("SOURCE_STALE", "已封存的结构化来源已变化。")

    def visit(self, profile):
        try:
            return self.advance(profile)
        except Exception as error:
            # An adapter may turn a failed source into partial coverage. A failed
            # node of an existing child must reach Temporal with its original cause.
            self.error = error
            raise

    def advance(self, profile):
        scope, host = profile.scope, profile.host
        host.current(scope)
        if self.artifacts is None:
            raise DomainError("SOURCE_UNAVAILABLE", "隔离任务的私有材料存储尚未配置。")
        key = digest([scope.isolation, profile.execution_key])
        # Rebinding checks the instruction, source revision and scope before a turn.
        seal = digest(
            [
                profile.goal,
                host.context(scope, profile.goal),
                scope.cancel_epoch,
                sorted(str(v) for v in scope.artifact_ids | scope.citation_ids),
            ]
        )
        old = self.previous.get(key)
        if (old is None and self.node != "prepare_context") or (old and old["seal"] != seal):
            raise DomainError("SOURCE_STALE", "隔离任务的固定来源或说明已变化。")
        if old and old["next"] != self.node:
            self.entries[key] = old
            if self.node == "settle" and old["next"] == "done":
                saved = self.material(scope, key, old)
                state = saved["transcript"]
                self.restore(profile, state)
                if saved.get("provider_rejected"):
                    raise DomainError("SOURCE_UNAVAILABLE", "该条引用的提取调用被模型服务拒绝。")
                return state
            self.paused = True
            raise ProfilePaused()
        previous = old["material"] if old else None
        identity = uuid5(self.call_id, digest([key, seal, previous, self.node]))
        if self.artifacts._path(scope, identity).exists():
            saved = self.artifacts.get(scope, identity)
        else:
            state = (
                self.material(scope, key, old)["transcript"]
                if previous
                else {"goal": profile.goal, "run_id": str(scope.run_id)}
            )
            if previous:
                self.restore(profile, state)
            kernel = AgentKernel(host, self.registry, catalog=self.catalog, budget=profile.budget)
            try:
                update = kernel.nodes(scope, hooks=PrivateMessages())[self.node](state)
            except DomainError as error:
                # D257: a settled provider rejection belongs to this citation. Preserve
                # that terminal outcome while siblings continue through their nodes.
                if not (
                    scope.isolation == "assistant_extract" and self.node == "model"
                    and error.code == "SOURCE_UNAVAILABLE"
                    and error.detail.get("provider_reason") == "PROVIDER_REJECTED"
                ):
                    raise
                outcome = {"next": "done", "provider_rejected": True}
            else:
                state = {**state, **update}
                outcome = {"next": next_node(self.node, state)}
            saved = {
                **outcome,
                "transcript": state,
                "call_id": str(self.call_id),
                "profile": key,
                "seal": seal,
            }
            self.artifacts.put(scope, identity, saved)
        self.entries[key] = {"seal": seal, "material": str(identity), "next": saved["next"]}
        self.paused = True
        raise ProfilePaused()

    def material(self, scope, key, entry):
        saved = self.artifacts.get(scope, entry["material"])
        if (
            saved.get("call_id") != str(self.call_id)
            or saved.get("profile") != key
            or saved.get("seal") != entry["seal"]
            or saved.get("next") != entry["next"]
        ):
            raise DomainError("FORBIDDEN_SCOPE", "隔离材料不属于已认领的任务。")
        return saved

    @staticmethod
    def restore(profile, state):
        restore = getattr(profile.host, "restore_sources", None)
        if restore:
            restore(profile.scope, state)

    def references(self):
        if self.previous and self.previous.keys() != self.entries.keys():
            if self.error is not None:
                raise self.error
            raise DomainError("SOURCE_STALE", "隔离任务的来源集合已变化。")
        return dict(sorted(self.entries.items()))


def source_call(store, scope, call_id, *, allow_terminal=False):
    with store.transaction(scope) as (session, _):
        call = session.get(AgentToolCall, UUID(call_id))
        if (
            not call
            or call.run_id != scope.run_id
            or call.tenant_id != scope.tenant_id
            or not allow_terminal
            and call.state not in {"started", "completed"}
        ):
            raise DomainError("FORBIDDEN_SCOPE", "子任务引用与运行账本不一致。")
        binding = ReadBinding.model_validate(call.execution_binding)
        model = session.get(AgentToolCall, binding.model_call_id)
        if (
            binding.isolation != "main"
            or binding.run_id != call.run_id
            or binding.tenant_id != call.tenant_id
            or binding.tool != call.tool
            or binding.call_key != call.call_key
            or binding.cancel_epoch != scope.cancel_epoch
            or not model
            or model.tenant_id != scope.tenant_id
            or model.run_id != scope.run_id
            or model.tool != "model"
            or model.state != "completed"
        ):
            raise DomainError("FORBIDDEN_SCOPE", "子任务缺少当前运行的模型来源。")
        source = ReadSource(model_call_id=model.id, response_index=binding.response_index)
        calls = model.result.get("calls") if isinstance(model.result, dict) else None
        if not isinstance(calls, list) or source.response_index >= len(calls):
            raise DomainError("FORBIDDEN_SCOPE", "子任务缺少已认领的模型响应位置。")
        requested = calls[source.response_index]
        if not isinstance(requested, dict) or requested.get("name") != call.tool:
            raise DomainError("FORBIDDEN_SCOPE", "子任务与该位置请求的工具不同。")
        arguments = requested.get("arguments")
        if not isinstance(arguments, dict) or digest([call.tool, arguments]) != call.input_digest:
            raise DomainError("FORBIDDEN_SCOPE", "子任务与已认领的工具输入不同。")
        return call.tool, arguments, call.call_key, source, call.state, call.error_code


def step(host, scope, work, node):
    name, arguments, intent, source, state, _ = source_call(host.store, scope, work["call_id"])
    spec = host.adapters.tool_registry.get(name)
    if not spec.subtask or intent != work["execution_key"]:
        raise DomainError("FORBIDDEN_SCOPE", "子任务执行引用无效。")
    batch = ProfileBatch(
        host, work["call_id"], node=node, previous=work["profiles"], seals=work.get("seals")
    )
    with drive_profiles(batch):
        try:
            result = host.read(scope, spec, arguments, intent, source=source)
        except ProfilePaused:
            return {**work, "profiles": batch.references(), "seals": batch.seals}
    if state != "completed":
        batch.references()
    if node != "settle" or result["execution_ref"]["call_id"] != work["call_id"]:
        raise DomainError("SOURCE_STALE", "子任务在结算前失去了固定来源。")
    return {key: work[key] for key in ("call_id", "execution_key", "tool_call_id")}


def prepare(host, scope, spec, arguments, intent, source):
    from pdos_next.agent.kernel.bindings import DeferredRead

    # The ordinary read gate claims the exact model response and holds its existing
    # composition lock while the adapter seals the sources. No model runs in this phase.
    batch = ProfileBatch(host, None)
    with drive_profiles(batch):
        try:
            return host.read(scope, spec, arguments, intent, source=source)
        except ProfilePaused:
            return DeferredRead(
                {
                    "call_id": str(batch.call_id),
                    "execution_key": intent,
                    "profiles": batch.references(),
                    "seals": batch.seals,
                }
            )
