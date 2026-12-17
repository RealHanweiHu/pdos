"""CommandBindings for the worker and HTTP host."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select

from pdos_next.agent.kernel.bindings import DomainBinding, WriteSource, execution_key
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.core.database import tenant_session
from pdos_next.errors import DomainError

from .execution import scope_for_run


class CommandBindings:
    def prepare_candidate(self, scope, spec, arguments, intent_key, *, source=None):
        if spec.tier not in {"T0", "T1", "T2-prepare-only"}:
            raise DomainError("FORBIDDEN_SCOPE", "该工具不是领域候选。", 403)
        if spec.name == "work.plan.apply" and arguments.get("draft") is not None:
            from pdos_next.domain.projects.npi.candidate import prepare

            return prepare(self, scope, spec, arguments, intent_key)
        if spec.name == "work.task.create":
            from pdos_next.agent.enterprise_search.work_followup_candidates import prepare

            candidate = prepare(self, scope, spec, arguments, intent_key)
            if candidate is not None:
                return candidate
        from .intake_candidates import OPERATIONS as INTAKE_OPERATIONS

        if spec.name in INTAKE_OPERATIONS:
            from .intake_candidates import prepare as prepare_intake

            # P149: a fact routed by progress_intake persists as a confirmable candidate.
            candidate = prepare_intake(self, scope, spec, arguments, intent_key)
            if candidate is not None:
                return candidate
        if spec.name == "verification.preparation.record":
            from pdos_next.agent.enterprise_search.verification_kernel import prepare

            candidate = prepare(self, scope, spec, arguments, intent_key, source=source)
            if candidate is not None:
                return candidate
        direct = False
        with self.commands.transaction(scope) as session:
            self.store.authority(session, scope)
            if spec.name == "project.create":
                from pdos_next.agent.kernel.tool_arguments import tool_arguments

                from .domain_reads import EmptyInput

                tool_arguments(EmptyInput, arguments)
                return {
                    "state": "guidance", "requires_human": True, "write_tier": "T2",
                    "proposal_id": str(scope.proposal_id) if scope.proposal_id else None,
                    "next_step": "准备提案、立项版定义和项目负责人人选后，提交 G0 评审。"
                                 "评审人批准时系统自动建立项目。",
                }
            if spec.name == "category.create":
                from .category_candidate import prepare

                return prepare(session, scope, spec, arguments, intent_key, self)
            if spec.name == "evidence.claim.record":
                from .claim_candidate import prepare

                return prepare(session, scope, spec, arguments, intent_key, self)
            if spec.name == "research.snapshot.register":
                from pdos_next.agent.subtasks.snapshot_command import prepare

                session.info["domain_command_owner"] = self.commands
                return prepare(session, scope, spec, arguments, intent_key, self)
            from pdos_next.domain.categories.preproject.provenance import (
                CONTENT_OPERATIONS,
                prepare_from_intent,
            )

            if spec.name in CONTENT_OPERATIONS:
                arguments = prepare_from_intent(
                    session,
                    scope,
                    spec.name,
                    arguments,
                    intent_key,
                    catalog=self.catalog,
                    registry=self.registry,
                    route=self.route,
                )
            command = self.commands.command(session, scope, spec.name, arguments, intent_key)
            if spec.name in CONTENT_OPERATIONS and "expected_revision" in arguments:
                # Question confirmation uses the proposal revision supplied in
                # the actual model response, rather than the category revision.
                command.expected_revision = arguments["expected_revision"]
            if spec.name == "proposal.g0.submit":
                from .domain_candidates import record_g0_submission

                event_id = record_g0_submission(
                    self, session, scope, command, arguments, intent_key,
                )
            elif spec.name == "work.status_update.create":
                from .domain_candidates import record_status_update

                event_id = record_status_update(
                    self, session, scope, command, arguments, intent_key,
                )
            elif spec.name == "work.task.create":
                from .domain_candidates import record_task_create

                event_id = record_task_create(
                    self, session, scope, command, arguments, intent_key,
                )
            elif spec.name in CONTENT_OPERATIONS:
                from .domain_candidates import record

                event_id = record(session, scope, command, intent_key)
            else:
                from .generic_candidates import record as record_generic

                event_id = record_generic(
                    self, session, scope, spec, command, arguments, intent_key
                )
                if event_id is None:
                    _refuse_unconfirmable_draft(spec.name)
                if event_id is not None:
                    from .instructed_direct import eligible

                    # P250 / D816: decided from stored facts before this transaction ends.
                    direct = eligible(self, session, scope, spec, intent_key, command)
            from .proposal_tool_results import checked

            candidate = checked(spec.name, {
                "command": command.model_dump(mode="json"),
                "requires_human": True,
                "write_tier": "T2" if spec.tier == "T2-prepare-only" else "T1",
                # P44: the person handles a prepare-only T1 command on the page.
                **({"prepare_only": True} if spec.prepare_only else {}),
                "state": "candidate",
                **({"event_id": str(event_id)} if event_id else {}),
            })
        if direct:
            from .instructed_direct import adopt

            # The candidate event is committed; the requester's own command adopts it.
            return adopt(self, scope, candidate)
        return candidate

    def recover_call(self, ctx, run_id, call_id):
        with tenant_session(
            self.engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as session:
            run, call = session.get(AgentRun, run_id), session.get(AgentToolCall, call_id)
            if (
                not run
                or run.requester_id != ctx.requester_id
                or run.category_id != ctx.category_id
                or not call
                or call.run_id != run.id
                or call.state != "completed"
            ):
                raise DomainError("FORBIDDEN_SCOPE", "调用不在当前运行的可读范围。", 403)
            try:
                binding = DomainBinding.model_validate(call.execution_binding)
                model = session.get(AgentToolCall, binding.model_call_id)
                scope = scope_for_run(run)
                original = model.result["calls"][binding.response_index]
            except (ValidationError, AttributeError, IndexError, KeyError, TypeError):
                raise DomainError("SOURCE_UNAVAILABLE", "原调用的可信模型账本不可用。") from None
            source = WriteSource(
                skill=binding.skill,
                model_call_id=binding.model_call_id,
                response_index=binding.response_index,
            )
        result = self.commands.recover(
            scope,
            self.registry.get(call.tool),
            original["arguments"],
            execution_key(run_id, source.model_call_id, source.response_index),
            source=source,
        )
        if result is None:
            raise DomainError("SOURCE_UNAVAILABLE", "原调用尚无已提交的领域回执。")
        return result

    def verify_result(self, scope, result, tool_results):
        self.store.current(scope)
        for tool in tool_results:
            value = tool.get("value", {})
            if tool.get("tier") == "T0" and isinstance(value, dict) and "id" in value:
                with self.commands.transaction(scope) as session:
                    from pdos_next.core.models import Receipt

                    row = session.get(Receipt, UUID(value["id"]))
                    if row is None:
                        raise DomainError("FORBIDDEN_SCOPE", "结果没有当前可读的领域回执。", 403)
                    self.commands.read_receipt(session, scope, row)
        from pdos_next.agent.subtasks.assistant_result import attach as attach_assistant
        from pdos_next.agent.subtasks.research_result import attach

        if hasattr(self, "_assistant_adapter"):
            from pdos_next.agent.enterprise_search.assistant_answer import (
                attach as enterprise_answer,
            )

            verified = enterprise_answer(
                self._assistant_adapter, scope, attach(result, tool_results), tool_results,
            )
        else:
            verified = attach_assistant(attach(result, tool_results), tool_results)
        from .category_candidate import report_source_block
        from .project_current_context import attach as attach_project_basis
        from .proposal_tool_results import attach_actions

        verified = report_source_block(verified, tool_results)
        return attach_project_basis(self.store, scope, attach_actions(verified, tool_results))

    def research_messages(self, scope):
        from pdos_next.agent.session.models import AgentInput

        with self.store.transaction(scope) as (session, run):
            answers = session.scalars(select(AgentInput).where(AgentInput.run_id == run.id)).all()
            # Only persisted human input supplies URL grants; model text does not.
            import json

            return [run.goal, *[json.dumps(row.answers, ensure_ascii=False) for row in answers]]

    def research_observed_urls(self, scope):
        from pdos_next.agent.session.models import AgentToolCall
        from pdos_next.errors import DomainError

        from .primitive_facades import FACADE_TARGETS, facade_tools_for, resolve_call_target

        urls = []
        queried = ("research.search", *facade_tools_for(("research.search",)))
        with self.store.transaction(scope) as (session, run):
            calls = session.scalars(
                select(AgentToolCall).where(
                    AgentToolCall.run_id == run.id,
                    AgentToolCall.tool.in_(queried),
                    AgentToolCall.state == "completed",
                )
            ).all()
            results = []
            for call in calls:
                tool = call.tool
                if tool in FACADE_TARGETS:
                    try:
                        tool, _ = resolve_call_target(session, call)
                    except DomainError:
                        continue
                if tool == "research.search":
                    results.append(call.result)
        for value in results:
            hits = value.get("hits") if isinstance(value, dict) else None
            if not isinstance(hits, list):
                continue
            for item in hits:
                url = item.get("url") if isinstance(item, dict) else None
                if isinstance(url, str) and url not in urls:
                    urls.append(url)
        return tuple(urls)

    def research_parameters(self, scope):
        from pdos_next.agent.research.types import ParameterVersion
        from pdos_next.domain.categories.preproject.category_models import ParameterCurrent

        with self.store.transaction(scope) as (session, _):
            return tuple(ParameterVersion(row.parameter_id, row.current_version) for row in
                         session.scalars(select(ParameterCurrent).where(
                             ParameterCurrent.category_id == scope.category_id,
                         ))) if scope.category_id is not None else ()


DRAFTS_WITHOUT_CARD = frozenset({"evidence.link.create"})


def _refuse_unconfirmable_draft(operation):
    """D720: a qualification-free draft write whose exemption does not hold right now.

    Normally P241 writes it directly (private_drafts.RULES). When that does not apply
    (skill paused or revoked, over the withdrawal threshold, no category scope) and the
    operation has no one-click candidate either, say so instead of a card with nothing to
    confirm.
    """
    from pdos_next.errors import DomainError

    from .generic_candidates import OPERATIONS
    from .private_drafts import EXTERNAL_WAIT, RULES

    if operation == EXTERNAL_WAIT:
        raise DomainError(
            "QUALIFICATION_REQUIRED",
            "这次不能直接登记外部等待（由其他自动运行引发、读过外部内容，或技能包不可用）。"
            "请把内容告诉本人，由本人在项目的“外部等待”里登记。",
            403,
            detail={"reason_key": "draft_fallback_unavailable", "operation": operation},
        )
    # Only the operation checked end to end (D720). Other draft operations without a generic
    # candidate may be handled by a dedicated candidate path and are reviewed one by one.
    if operation in DRAFTS_WITHOUT_CARD and operation in RULES and operation not in OPERATIONS:
        raise DomainError(
            "QUALIFICATION_REQUIRED",
            "这一步本来可以直接写成你的草稿，但现在不满足直写条件（技能包已暂停或撤销、"
            "撤回过多，或这次对话没有绑定品类）。请到资料页手动办理，或恢复技能包后再试。",
            403,
            detail={"reason_key": "draft_fallback_unavailable", "operation": operation},
        )
