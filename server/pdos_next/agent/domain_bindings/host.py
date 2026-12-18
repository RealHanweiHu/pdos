"""Trusted composition. Missing business adapters fail visibly, never fake a result."""

from contextvars import ContextVar
from dataclasses import dataclass, field

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.governance import policy
from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.bindings import ReadSource, WriteSource, execution_key
from pdos_next.agent.kernel.run_lease import check_attempt
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.agent.session.read_execution import build_read_binding, verify_read_source
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.models import Receipt
from pdos_next.core.service import digest, receipt_view
from pdos_next.errors import DomainError

from .execution import verify_source

# P290 item 7: of this skill's T0 writes, an external wait is judged by the ordinary
# qualification and the closed P165/P241 list; tasks stay cards (D1012).
WORK_LISTED_WRITES = frozenset({"work.external_wait.record"})

_ADMITTED_MESSAGES = ContextVar("admitted_context_messages", default=None)
# D831: a main-conversation read only slightly over its result budget is returned whole.
# A skeleton then costs at least two result.read pages, each a model round plus a full
# re-read of the source (12-06: a 4,272-token 我的工作 read against 4,000 cost ~16 s).
WHOLE_RESULT_SLACK = 1.25


def _has_fraction(value):
    if isinstance(value, dict):
        return any(map(_has_fraction, value.values()))
    if isinstance(value, list | tuple):
        return any(map(_has_fraction, value))
    return isinstance(value, float)


def _fits(value, limit, scope):
    from pdos_next.agent.kernel.context_budget import estimate_tokens
    from pdos_next.agent.subtasks.result_continuation import serialized

    main = getattr(scope, "isolation", None) == "main"
    allowed = int(limit * WHOLE_RESULT_SLACK) if main else limit
    return estimate_tokens(serialized(value)) <= allowed


@dataclass(frozen=True)
class KernelAdapters:
    route_for: object
    project_context: object
    verify_result: object
    prepare_candidate: object
    execute_command: object
    read_tools: dict = field(default_factory=dict)
    provider_client: object | None = None
    provider_for: object | None = None
    egress_for: object | None = None
    preload: object | None = None
    rate_card_for: object | None = None
    cost_required: bool = True
    skill_catalog: object | None = None
    tool_registry: object | None = None
    recover_command: object | None = None
    compute_engines: dict = field(default_factory=dict)
    read_restores: dict = field(default_factory=dict)
    read_resumes: dict = field(default_factory=dict)
    context_guard: object | None = None
    citation_guard: object | None = None
    subtask_artifacts: object | None = None
    source_action_guard: object | None = None
    skeleton_offload: bool = False
    failover_for: object | None = None
    overlay_catalog: object | None = None


class BoundHost:
    # Set by the Temporal Activity: once this attempt is superseded it stops at the
    # next model or tool call instead of racing the next attempt (D243). A class
    # default, so hosts built without __init__ also have it.
    superseded = None

    def __init__(self, store: KernelStore, adapters: KernelAdapters):
        from .category_overlays import CategoryOverlayCatalog

        self.store, self.adapters = store, adapters
        self.catalog = adapters.skill_catalog or SkillCatalog()
        self.overlays = adapters.overlay_catalog or CategoryOverlayCatalog()
        self.gateway = AgentGateway(
            store,
            route_for=adapters.route_for,
            provider_for=adapters.provider_for,
            rate_card_for=adapters.rate_card_for,
            cost_required=adapters.cost_required,
            client=adapters.provider_client,
            egress_for=adapters.egress_for,
            context_guard=self.context_guard,
            data_categories_for=adapters.citation_guard,
            context_admitter=self.admit_context,
            failover_for=adapters.failover_for,
        )

    def current(self, scope):
        self.store.current(scope)

    def context(self, scope, goal):
        return self.skill_context(scope, goal, bindings=())["context"]

    def skill_context(self, scope, goal, *, bindings):
        from pdos_next.agent.session.context_projection import combine_contracts, project, snapshot
        from pdos_next.domain.my_work.preferences import context_preferences

        self.current(scope)
        skills = [self.catalog.load(binding.key, scope, self.enabled) for binding in bindings]
        if any(skill.version != binding.version or skill.digest != binding.digest
               for skill, binding in zip(skills, bindings, strict=True)):
            raise DomainError("VERSION_CONFLICT", "已加载方法的资料合同已变化。")
        schema = combine_contracts(self.catalog, skills)
        raw = self.adapters.project_context(scope, goal, frozenset(schema["properties"]))
        with self.store.transaction(scope, lock=True) as (session, run):
            preferences = run.versions.get("personal_preferences_context")
            if preferences is None:
                preferences = context_preferences(session, scope)
                run.versions = {**run.versions, "personal_preferences_context": preferences}
            raw = {**raw, "personal_preferences": preferences}
            if scope.isolation == "main":
                # P85 第 2 项: background-zone catalog of the owner's recent work in
                # this scope; SQL only, frozen for the Run, never in the fixed prefix.
                from pdos_next.agent.memory.recall import frozen_catalog

                recent = frozen_catalog(session, run)
                if recent is not None:
                    raw["memory"] = recent
                # P86 第 6 项: the owner's confirmed notes, constraint and background
                # zones, frozen for the Run; never in the fixed prefix.
                from pdos_next.agent.memory.assemble import frozen as frozen_notes

                notes = frozen_notes(session, run)
                if notes is not None:
                    raw["personal_memory"] = notes
                # P87 / P121 第 3 项: team scope notes and scope recency by the loaded
                # skills' recipe. The Run keeps IDs and revisions only (D481).
                from pdos_next.agent.memory.scope_assemble import frozen as frozen_scope

                team, recent_scope = frozen_scope(session, run, skills=skills)
                if team is not None:
                    raw["team_memory"] = team
                if recent_scope is not None:
                    raw["scope_recent"] = recent_scope
                # P34-4/P52: a shared thread's public content up to the @小Pai,
                # frozen at the mention; dynamic context, never the fixed prefix.
                thread = run.versions.get("discussion_thread")
                if thread is not None:
                    raw["discussion_thread"] = thread
                # D789 (P219): per-category overlay (business_fact: true, instruction: false),
                # appended to dynamic context after skills load; never in the fixed prefix.
                if scope.category_id is not None and skills:
                    cat_meta = raw.get("category") if isinstance(raw.get("category"), dict) else {}
                    aliases = tuple(
                        v for v in (cat_meta.get("name"),) if isinstance(v, str) and v.strip()
                    )
                    overlay_ctx, overlay_digests = self.overlays.mount_context(
                        scope.category_id,
                        skills,
                        session=session,
                        tenant_id=scope.tenant_id,
                        aliases=aliases,
                    )
                    if overlay_ctx is not None:
                        raw["category_overlay"] = overlay_ctx
                        existing_digests = dict(run.versions.get("category_overlay_digests") or {})
                        existing_digests.update(overlay_digests)
                        run.versions = {
                            **run.versions,
                            "category_overlay_digests": existing_digests,
                        }
            action = run.versions.get("verification_action")
            if action is not None:
                from pdos_next.agent.enterprise_search.verification_actions import context_value

                raw["verification_action"] = context_value(action)
            work_action = run.versions.get("work_followup_action")
            if work_action is not None:
                from pdos_next.agent.enterprise_search.work_followup_actions import context_value

                raw["work_followup_action"] = context_value(work_action)
            from pdos_next.agent.enterprise_search.assistant_depth import (
                context_value as depth_context,
            )

            depth = depth_context(run)
            if depth is not None:
                raw["assistant_depth"] = depth
            recorded_prompt = (
                run.versions.get("prompt_identities", {}).get("main", {}).get("version")
            )
        value, omitted, issues = project(raw, schema)
        reference = snapshot(self.store, scope, value=value, schema=schema, bindings=bindings,
                             omitted=omitted, issues=issues)
        extra = {}
        if scope.isolation == "main" and skills:
            from pdos_next.agent.kernel.prompts import capabilities

            from .primitive_facades import facade_hint_for

            active_ver = recorded_prompt or getattr(self.catalog, "prompt_version", None)
            if capabilities(active_ver).facade_primitives:
                mapped = {
                    op: hint
                    for skill in skills
                    for op in sorted(skill.operations)
                    if (hint := facade_hint_for(op)) is not None
                }
                if mapped:
                    extra["facade_reads"] = mapped
        return {"context": value, "context_ref": reference,
                "omitted_fields": [entry["field"] for entry in omitted], **extra}

    def enabled(self, scope, skill):
        from pdos_next.domain.automations.runtime import permitted_skill

        if not permitted_skill(self.store, scope, skill):
            return False
        with self.store.transaction(scope) as (session, _):
            return policy.skill_enabled(session, scope, skill)

    def qualified(self, scope, skill, operation):
        route = self.adapters.route_for(scope)
        if route is None:
            return False
        with self.store.transaction(scope) as (session, run):
            if run.versions.get("work_followup_action") is not None:
                return False  # This explicit answer action always prepares for its Human.
            from pdos_next.domain.automations.runtime import cascaded

            if cascaded(session, run):
                return False  # P290: the second automatic step prepares; a person decides.
            from . import private_drafts

            if private_drafts.refuses_direct(session, scope, operation):
                return False
            if skill.key == "work_management" and operation not in WORK_LISTED_WRITES:
                from pdos_next.domain.projects.models import Project
                from pdos_next.domain.projects.npi.automatic import OPERATIONS, prebaseline

                project = session.get(Project, run.project_id) if run.project_id else None
                if (
                    operation not in OPERATIONS or not prebaseline(session, project)
                    or project.owner_id != run.requester_id
                ):
                    return False
            if route.version != run.versions.get(
                "model_version"
            ) or route.digest != run.versions.get("model_route_digest"):
                raise DomainError("VERSION_CONFLICT", "原模型输出不能使用其他模型的资格。")
            from pdos_next.agent.governance.qualification_binding import (
                model_identity,
                tool_identity,
            )

            from .tools import default_registry

            overlay_digest = (
                (run.versions.get("category_overlay_digests") or {}).get(skill.key)
                or (
                    self.overlays.overlay_digest(scope.category_id, skill.key)
                    if hasattr(self, "overlays") and scope.category_id is not None
                    else None
                )
            )
            if policy.qualified(
                session,
                scope,
                skill,
                run.versions["model_version"],
                model_digest=model_identity(route),
                tool_digest=tool_identity(skill, self.adapters.tool_registry or default_registry()),
                prompt_digest=(
                    run.versions.get("prompt_identities", {}).get(scope.isolation, {}).get(
                        "system_digest"
                    )
                    or run.versions.get("prompt_prefixes", {}).get(scope.isolation)
                ),
                overlay_digest=overlay_digest,
            ):
                return True
            # P165: the requester's own private draft needs no qualification.
            return private_drafts.exempt(
                session,
                scope,
                skill,
                operation,
                model_version=run.versions.get("model_version"),
            )

    def model(self, scope, **kwargs):
        turn, _ = self.model_step(scope, **kwargs)
        return turn

    def model_step(self, scope, **kwargs):
        """Return actual admitted messages for the next durable graph checkpoint.

        Capture is local to this invocation, including concurrent child graphs;
        no gateway configuration, ModelTurn schema or tool ledger is mutated.
        """
        from pdos_next.agent.session.context_observability import record_call, record_failed

        check_attempt(self.superseded)  # Before the gateway claims this model call.
        if scope.isolation == "main" and not scope.daily_reply:
            from pdos_next.agent.session.context_projection import check_messages

            check_messages(self.store, scope, kwargs["messages"], kwargs.get("loaded_skills", ()))
        capture = []
        token = _ADMITTED_MESSAGES.set(capture)
        try:
            turn = self.gateway.turn(scope, emit=lambda e: self.emit(scope, e), **kwargs)
        except DomainError as error:
            if capture and error.code != "CANCELLED_RUN":
                admitted, admission_budget = capture[-1]
                record_failed(self.store, scope, error, admitted, admission_budget)
            raise
        finally:
            _ADMITTED_MESSAGES.reset(token)
        admitted = capture[-1][0] if capture else kwargs["messages"]
        record_call(self.store, scope, turn, admitted)
        return turn, admitted

    def runtime_budget(self, scope):
        with self.store.transaction(scope) as (_, run):
            return max(0, run.token_limit - run.used_tokens - run.held_tokens)

    def context_guard(self, scope):
        # No attempt check here: the gateway also runs this guard after it has claimed
        # the model call, and stopping there stranded the claim as an unknown call for
        # the next attempt. The gateway checks the attempt just before claiming (D269).
        from pdos_next.domain.my_work.preferences import recheck_context_preferences

        if self.adapters.context_guard is not None:
            self.adapters.context_guard(scope)
        with self.store.transaction(scope) as (session, run):
            preferences = run.versions.get("personal_preferences_context")
            if preferences is not None and not recheck_context_preferences(
                session, scope, preferences,
            ):
                raise DomainError(
                    "CONVERSATION_HISTORY_REVOKED", "本次携带中的导航对象已无权读取，请重新发起。",
                )

    def admit_context(self, scope, *, route, system, tools, messages, output_schema, loaded_skills,
                      calibration=None, floor=None):
        from pdos_next.agent.kernel.context_budget import measure, resolve
        from pdos_next.agent.kernel.context_calibration import LEGACY_FLOOR
        from pdos_next.agent.session.context_admission import fit_messages

        floor = LEGACY_FLOOR if floor is None else floor
        # D660: the re-measure after a new snapshot keeps the factor of the arriving request.
        calibration = resolve(route, system, tools, messages, output_schema,
                              calibration=calibration, floor=floor, loaded_skills=loaded_skills)
        from pdos_next.agent.session.context_cleanup import compact_fragment_view
        from pdos_next.agent.session.context_projection import combine_contracts, project, snapshot

        from .tools import default_registry

        registry = self.adapters.tool_registry or default_registry()

        def compact(name, value):
            spec = registry.get(name)
            if spec.tier != "READ" or not value.get("execution_ref"):
                return None
            return self.tool_message(scope, spec, value, force=True)

        try:
            reduced, budget = fit_messages(
                route, system, tools, messages, output_schema,
                compact_tool=compact, allow_envelope=scope.isolation == "main",
                loaded_skills=loaded_skills,
                calibration=calibration, floor=floor,
                compact_fragment=lambda value: compact_fragment_view(
                    self.store, scope, registry, value,
                ),
            )
        except DomainError as error:
            if error.reason == "CONTEXT_INCOMPLETE":
                from pdos_next.agent.session.context_observability import record_incomplete

                record_incomplete(self.store, scope, error, messages)
            raise
        if budget["reductions"] and reduced and reduced[0] != messages[0]:
            import json

            envelope = json.loads(reduced[0]["content"])
            with self.store.transaction(scope) as (_, run):
                saved = run.versions.get("context_snapshots", {})
                original = next((entry for entry in saved.values()
                                 if entry["event_id"] == envelope["context_ref"]), None)
                if original is None:
                    raise DomainError("SOURCE_STALE", "缩减前的资料快照不可核对。")
                previous_omitted = original["omitted"]
            skills = [self.catalog.load(binding.key, scope, self.enabled)
                      for binding in loaded_skills]
            schema = combine_contracts(self.catalog, skills)
            value, omitted, issues = project(envelope["context"], schema)
            omissions = {entry["field"]: entry for entry in [*previous_omitted, *omitted]}
            omitted = list(omissions.values())
            envelope["context_ref"] = snapshot(
                self.store, scope, value=value, schema=schema, bindings=loaded_skills,
                omitted=omitted, issues=issues,
            )
            envelope["omitted_fields"] = [entry["field"] for entry in omitted]
            reduced[0]["content"] = json.dumps(envelope, ensure_ascii=False)
            budget = {**budget, **measure(route, system, tools, reduced, output_schema,
                                          calibration=calibration, floor=floor,
                                          loaded_skills=loaded_skills)}
        capture = _ADMITTED_MESSAGES.get()
        if capture is not None:
            capture.append((reduced, budget))
        return reduced, budget

    def prepare_subtask(self, scope, spec, arguments, intent, *, source):
        from pdos_next.agent.subtasks.runtime import prepare

        return prepare(self, scope, spec, arguments, intent, source)

    def collect_subtask(self, scope, work):
        from pdos_next.agent.subtasks.runtime import source_call

        name, arguments, intent, source, state, error_code = source_call(
            self.store, scope, work["call_id"], allow_terminal=bool(work.get("failed")),
        )
        spec = self.adapters.tool_registry.get(name)
        if not spec.subtask or work["execution_key"] != intent:
            raise DomainError("FORBIDDEN_SCOPE", "子任务结算引用无效。")
        if work.get("failed") and state != "completed":
            from uuid import UUID

            if state == "started":
                self.store.release_call(scope, UUID(work["call_id"]), error="SOURCE_UNAVAILABLE")
            if state == "failed" and error_code == "FORBIDDEN_SCOPE":
                raise DomainError("FORBIDDEN_SCOPE", "当前授权不允许完成该隔离子任务。", 403)
            code = "EXTERNAL_OUTCOME_UNKNOWN" if state == "unknown" else "SOURCE_UNAVAILABLE"
            raise DomainError(code, "隔离子任务未完成，已办理动作保留。")
        if state != "completed" or name not in self.adapters.read_restores:
            raise DomainError("SOURCE_UNAVAILABLE", "子任务尚无可核对的已结算结果。")
        return self.read(scope, spec, arguments, intent, source=source, completed=True)

    def read(
        self,
        scope,
        spec,
        arguments,
        intent_key,
        *,
        source: ReadSource | None = None,
        completed=False,
    ):
        check_attempt(self.superseded)
        from pdos_next.agent.enterprise_search.assistant_depth import TOOLS, mode_for
        from pdos_next.domain.automations.runtime import guard_tool

        from .primitive_facades import FACADE_TARGETS, resolve_facade_call
        from .tools import default_registry

        target_spec, target_args = spec, arguments
        if spec.name in FACADE_TARGETS:
            guard_tool(self.store, scope, spec.name)
            registry = self.adapters.tool_registry or default_registry()
            target_spec, target_args = resolve_facade_call(
                registry, scope, spec.name, arguments,
            )

        if scope.isolation == "main" and target_spec.name in TOOLS:
            with self.store.transaction(scope) as (_, run):
                mode = mode_for(run)
            if mode is not None:
                # Serialize claims plus source I/O across processes. A later
                # request sees the first settled claim; retries keep its ID.
                with self.store.composition_lock(scope, "assistant-depth/v1", wait=True):
                    return self._registered_read(
                        scope, spec, arguments, intent_key,
                        source=source, completed=completed,
                        target=(target_spec, target_args),
                    )
        return self._registered_read(
            scope, spec, arguments, intent_key,
            source=source, completed=completed,
            target=(target_spec, target_args),
        )

    def _registered_read(
        self, scope, spec, arguments, intent_key, *, source, completed, target=None,
    ):
        from pdos_next.domain.automations.runtime import guard_tool

        target_spec, target_args = (spec, arguments) if target is None else target
        guard_tool(self.store, scope, target_spec.name)
        if spec.name == "result.read":
            return self.read_result(scope, spec, arguments, intent_key, source=source)
        if self.adapters.source_action_guard is not None and target_spec.name in {
            "research.search", "research.fanout", "mcp.read",
        }:
            self.adapters.source_action_guard(scope, target_spec.name)
        callback = self.adapters.read_tools.get(target_spec.name)
        if callback is None:
            raise DomainError(
                "SOURCE_UNAVAILABLE", "此读取能力尚未配置。", detail={"tool": target_spec.name}
            )
        engine = self.adapters.compute_engines.get(target_spec.name)
        restore = self.adapters.read_restores.get(target_spec.name)
        resume = self.adapters.read_resumes.get(target_spec.name)
        if resume is not None and completed:
            # A durable page handle proves the original call is already settled.
            # Independent pages can verify the immutable result concurrently.
            def missing_result(*_):
                raise DomainError("SOURCE_STALE", "原调研结果尚不可读取。")

            return self.read_callback(
                scope, spec, arguments, intent_key, source=source, callback=missing_result,
                restore=lambda previous: restore(scope, target_args, previous),
                target=(target_spec, target_args),
            )
        if resume is not None:
            with self.store.composition_lock(scope, intent_key):
                return self.read_callback(
                    scope, spec, arguments, intent_key, source=source,
                    callback=lambda bound, _args: resume(
                        bound, target_args, intent_key=intent_key,
                    ),
                    restore=(lambda previous: restore(scope, target_args, previous)),
                    resume_started=True, target=(target_spec, target_args),
                )
        return self.read_callback(
            scope, spec, arguments, intent_key, source=source,
            callback=(
                callback
                if target_spec == spec
                else lambda bound, _args: callback(bound, target_args)
            ),
            engine=engine,
            restore=(lambda previous: restore(scope, target_args, previous)) if restore else None,
            target=(target_spec, target_args),
        )

    def read_result(self, scope, spec, arguments, intent_key, *, source, original_reader=None):
        from pydantic import ValidationError

        from pdos_next.agent.subtasks.result_continuation import ResultReadInput

        try:
            data = ResultReadInput.model_validate(arguments)
        except ValidationError:
            raise DomainError("VALIDATION_FAILED", "结果续读需要有效句柄和正整数页码。") from None
        with self.store.composition_lock(scope, intent_key, wait=True):
            return self.read_callback(
                scope, spec, arguments, intent_key, source=source,
                callback=lambda bound, _: self.continue_result(
                    bound, data, original_reader=original_reader,
                ), resume_started=True,
            )

    def continue_result(self, scope, data, *, original_reader=None):
        from pdos_next.agent.subtasks.result_continuation import durable_read, page_view

        from .tools import default_registry

        registry = self.adapters.tool_registry or default_registry()
        spec, arguments, intent, source, fingerprint = durable_read(
            self.store, scope, data.handle, registry,
        )
        # Re-enter the original registered adapter, including its restore/source
        # guards. A handle never turns historical JSON into current permission.
        if original_reader is not None:
            current = original_reader(scope, spec, arguments, intent, source=source)
        else:
            current = self.read(scope, spec, arguments, intent, source=source, completed=True)
        raw = {key: value for key, value in current.items() if key != "execution_ref"}
        if digest(raw) != fingerprint:
            raise DomainError("SOURCE_STALE", "原结果已变化，请重新读取资料。")
        return page_view(current, data.handle, data.page, min(spec.max_result_tokens, 4_000) - 64)

    def tool_message(self, scope, spec, value, *, force=False, offload_skeleton=None):
        from pdos_next.agent.kernel.context_budget import estimate_tokens
        from pdos_next.agent.subtasks.result_continuation import (
            can_offload_skeleton,
            handle_for,
            page_view,
            serialized,
            skeleton_summary,
            skeleton_view,
        )

        from .primitive_facades import FACADE_TARGETS
        from .tools import default_registry

        if spec.name == "evidence.claim.record" and isinstance(value, dict):
            from .claim_candidate import model_view

            value = model_view(value)
        reference = value.get("execution_ref") if isinstance(value, dict) else None
        limit = spec.max_result_tokens
        if not force and spec.name not in FACADE_TARGETS and _fits(value, limit, scope):
            return value
        if spec.tier != "READ" or spec.name in {"skill.load", "result.read"} or not reference:
            # Receipts, skill bodies and errors are required content. The call
            # budget guard will report them explicitly rather than silently cut.
            return value
        from uuid import UUID

        effective_tool = spec.name
        with self.store.transaction(scope) as (session, _):
            call = session.get(AgentToolCall, UUID(reference["call_id"]))
            raw = {key: child for key, child in value.items() if key != "execution_ref"}
            if (
                not call or call.tenant_id != scope.tenant_id or call.run_id != scope.run_id
                or call.tool != spec.name or call.state != "completed"
                or call.error_code is not None or call.receipt_id is not None
                or call.result != raw
                or call.execution_binding.get("isolation") != scope.isolation
            ):
                raise DomainError("FORBIDDEN_SCOPE", "超长结果缺少当前运行的可信读取账本。")
            if spec.name in FACADE_TARGETS:
                from .primitive_facades import resolve_call_target

                target_name, _ = resolve_call_target(session, call)
                effective_tool = target_name
                registry = self.adapters.tool_registry or default_registry()
                limit = min(limit, registry.get(target_name).max_result_tokens)
                if not force and _fits(value, limit, scope):
                    return value
            handle = handle_for(call.id, call.result)
        use_skeleton = (
            offload_skeleton is True
            or (
                offload_skeleton is None
                and (getattr(self.adapters, "skeleton_offload", False) or spec.facade_only)
            )
        )
        if (
            not force
            and use_skeleton
            and scope.isolation == "main"
            and can_offload_skeleton(effective_tool, raw)
        ):
            return skeleton_view(value, handle, cap=min(limit, 4_000) - 64)
        result = page_view(value, handle, 1, min(limit, 4_000) - 64)
        if force:
            result = {key: child for key, child in result.items() if key != "preview"}
            result.update(omitted=True, read_more={
                "tool": "result.read", "arguments": {"handle": handle, "page": 1},
            })
            if can_offload_skeleton(effective_tool, raw):
                candidate = {**result, "skeleton": skeleton_summary(raw)}
                if estimate_tokens(serialized(candidate)) < estimate_tokens(serialized(value)):
                    result = candidate
        return result

    def read_callback(
        self, scope, spec, arguments, intent_key, *, source, callback,
        engine=None, read_kind="ordinary/v1", metadata=None, restore=None, resume_started=False,
        target=None,
    ):
        """Registered graph composition supplies callbacks and proof policy.

        The provider sees only the tool arguments. Even isolated raw reads bind
        the actual completed model response, and replay rechecks its source data.
        Pure results exist before claim so their immutable digest is never patched.
        """
        from .deterministic_proofs import canonical_hash
        from .tools import default_registry

        target_spec, target_args = (spec, arguments) if target is None else target
        # The isolated children read through here on a host built at startup; a given-up
        # attempt stops before claiming the read, so no new source request goes out (D269).
        check_attempt(self.superseded)
        # P185: the route is read on a connection of its own, and resolving it reaches
        # the key store. Taking it while this transaction held a connection made every
        # parallel read need two, and enough of them at once emptied the pool.
        route = self.adapters.route_for(scope)
        with self.store.transaction(scope) as (session, run):
            model = verify_read_source(
                session, scope, run, spec, arguments, source,
                self.adapters.tool_registry or default_registry(),
                route,
                catalog=self.catalog,
                intent_key=intent_key,
            )
            computed = engine.calculate(target_args) if engine is not None else None
            if engine is not None:
                read_kind = "compute/v1"
                metadata = {
                    "engine_version": engine.version, "result_digest": canonical_hash(computed)
                }
            binding = build_read_binding(
                scope, run, spec, source, model,
                read_kind=read_kind, server_metadata=metadata,
            ).model_dump(mode="json")
        if _has_fraction(arguments):
            # Decimal fields arrive as text (providers.quirks DECIMAL_TEXT). One anywhere
            # else cannot be proven by the read guard, which would fail the whole run.
            raise DomainError("VALIDATION_FAILED", "参数里的小数请写成文本，如 \"0.25\"。",
                              detail={"reason_key": "decimal_must_be_text"})
        call_id, previous = self.store.claim(
            scope, intent_key, spec.name, arguments, execution_binding=binding,
            **({"resume_started": True} if resume_started else {}),
        )
        from pdos_next.agent.subtasks.profiles import before_settlement, bind_claim

        bind_claim(target_spec, call_id)
        try:
            if previous is None and scope.isolation == "main" and target_spec.name in {
                "assistant.search", "assistant.extract",
            }:
                from pdos_next.agent.enterprise_search.assistant_depth import admit_call

                with self.store.transaction(scope, lock=True) as (session, run):
                    admit_call(session, scope, run, call_id, target_spec.name, target_args)
            if previous is not None and restore is not None:
                result = restore(previous)
            else:
                result = computed if engine is not None else callback(scope, arguments)
            from .proposal_tool_results import checked

            checked(target_spec.name, result)
            if previous is not None:
                fingerprint = canonical_hash if engine is not None else digest
                if fingerprint(result) != fingerprint(previous):
                    raise DomainError(
                        "SOURCE_STALE", "读取结果已变化，请使用新的运行重新读取。",
                        detail={"reason": "read_result_changed"},
                    )
            else:
                before_settlement(target_spec, result)
                self.store.settle(scope, call_id, result=result)
            return {
                **result,
                "execution_ref": {"call_id": str(call_id), "read_kind": read_kind},
            } if isinstance(result, dict) else result
        except Exception as error:
            if previous is None:
                code = error.code if isinstance(error, DomainError) else "SOURCE_UNAVAILABLE"
                if code in {"FORBIDDEN_SCOPE", "CANCELLED_RUN", "SOURCE_UNAVAILABLE"}:
                    # This path can release a reservation after authority is lost.
                    self.store.release_call(scope, call_id, error=code)
                else:
                    try:
                        self.store.settle(scope, call_id, error=code)
                    except DomainError as guard:
                        if guard.code in {"FORBIDDEN_SCOPE", "CANCELLED_RUN", "SOURCE_UNAVAILABLE"}:
                            self.store.release_call(scope, call_id, error=guard.code)
                        raise
            raise

    def prepare(self, scope, spec, arguments, intent_key, *, source: WriteSource | None = None):
        check_attempt(self.superseded)
        from pdos_next.domain.automations.runtime import guard_tool

        guard_tool(
            self.store,
            scope,
            getattr(spec, "name", None),
            writing=True,
            preparing=True,
            tier=getattr(spec, "tier", None),
        )
        from pdos_next.integrations.dingtalk.guards import guard_writing

        guard_writing(self.store, scope)
        if self.adapters.source_action_guard is not None:
            self.adapters.source_action_guard(scope, spec.name)
        self.current(scope)
        if spec.prepare_requires_source:
            return self.adapters.prepare_candidate(
                scope, spec, arguments, intent_key, source=source,
            )
        return self.adapters.prepare_candidate(scope, spec, arguments, intent_key)

    def write(self, scope, spec, arguments, intent_key, *, source: WriteSource):
        check_attempt(self.superseded)
        from pdos_next.domain.automations.runtime import guard_tool

        guard_tool(self.store, scope, getattr(spec, "name", None), writing=True)
        from pdos_next.integrations.dingtalk.guards import guard_writing

        guard_writing(self.store, scope, operation=getattr(spec, "name", None))
        if self.adapters.source_action_guard is not None:
            self.adapters.source_action_guard(scope, spec.name)
        self.current(scope)
        if spec.tier != "T0" or scope.isolation != "main":
            raise DomainError("NAMED_DECISION_REQUIRED", "该工具没有 AI 自动执行权。")
        from .tools import default_registry

        if not isinstance(source, WriteSource) or intent_key != execution_key(
            scope.run_id, source.model_call_id, source.response_index
        ):
            raise DomainError("FORBIDDEN_SCOPE", "执行引用须由服务器实际模型账本生成。")
        route = self.adapters.route_for(scope)  # P185: not while holding a connection.
        with self.store.transaction(scope) as (session, run):
            if run.versions.get("work_followup_action") is not None:
                raise DomainError("NAMED_DECISION_REQUIRED", "资料跟进须由本人核对后创建。")
            verify_source(
                session, scope, run, spec, arguments, source, catalog=self.catalog,
                registry=self.adapters.tool_registry or default_registry(),
                route=route,
            )
        # The domain owner repeats these checks and binds the Call in its own Session.
        try:
            return self.adapters.execute_command(
                scope, spec.operation_key, arguments, intent_key, source=source
            )
        except DomainError as error:
            if spec.name == "work.plan.apply" and error.detail.get("issues"):
                # Persist the checker feedback in the existing NPI candidate ledger
                # after the failed domain transaction has rolled back.
                self.adapters.prepare_candidate(scope, spec, arguments, intent_key)
            raise

    def recover(self, scope, spec, arguments, intent_key, *, source: WriteSource):
        check_attempt(self.superseded)
        if spec.tier != "T0" or scope.isolation != "main":
            return None
        if self.adapters.recover_command is None:
            return None
        return self.adapters.recover_command(scope, spec, arguments, intent_key, source=source)

    def receipt(self, scope, result):
        from uuid import UUID

        try:
            receipt_id = UUID(result["id"])
            if result.get("existing_result") is True:
                with self.store.transaction(scope) as (session, _):
                    row = session.get(Receipt, receipt_id)
                    if (
                        not row or row.tenant_id != scope.tenant_id
                        or row.category_id != scope.category_id
                        or row.product_id != scope.product_id
                        or {k: v for k, v in result.items() if k != "existing_result"}
                        != receipt_view(row)
                    ):
                        raise DomainError("FORBIDDEN_SCOPE", "已有回执不在当前可读范围。", 403)
                    return {**self._receipt_result(row), "existing_result": True}
            call_id = UUID(result["agent_call_id"])
        except (KeyError, TypeError, ValueError):
            raise DomainError("VALIDATION_FAILED", "工具未返回真实领域回执。") from None
        with self.store.transaction(scope) as (session, _):
            row = session.get(Receipt, receipt_id)
            call = session.get(AgentToolCall, call_id)
            if (
                not row
                or row.tenant_id != scope.tenant_id
                or row.category_id != scope.category_id
                or row.actor_id != scope.writer_id
                or row.requester_id != scope.requester_id
                or getattr(row, "agent_run_id", None) != scope.run_id
                or not call or call.tenant_id != scope.tenant_id or call.run_id != scope.run_id
                or call.state != "completed" or call.receipt_id != row.id
                or call.result != result
            ):
                raise DomainError("FORBIDDEN_SCOPE", "回执不属于服务器绑定运行。")
            return self._receipt_result(row)

    @staticmethod
    def _receipt_result(row):
        from .proposal_tool_results import checked

        value = {"id": str(row.id), "operation": row.operation,
                 "subject_id": str(row.subject_id), "result": row.result}
        if row.operation == "proposal.item.patch":
            value.update(state="committed", subject_revision=row.subject_revision)
            checked(row.operation, value)
        return value

    def verify(self, scope, result, tool_results):
        from .verification import fill_counts

        self.current(scope)
        checked = self.adapters.verify_result(scope, result, tool_results)
        return fill_counts(checked, tool_results)

    def emit(self, scope, event):
        return self.store.emit(scope, event)

    def finish(self, scope, result):
        self.store.finish(scope, result)
