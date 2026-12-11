"""Thin authenticated run API; no synchronous model path or model-supplied authority."""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select, text
from sqlalchemy.orm import load_only

from pdos_next.agent.domain_bindings.category_revision import (
    CategoryRevision,
    SaveDraft,
    prepare_revision,
    save_edits,
)
from pdos_next.agent.domain_bindings.requested_skills import RequestedSkill
from pdos_next.agent.enterprise_search.verification_actions import VerificationAction
from pdos_next.agent.enterprise_search.work_followup_actions import WorkFollowupAction
from pdos_next.agent.governance.run_reconciliation import ReconcileInput
from pdos_next.core.contracts import SourceRead
from pdos_next.core.database import tenant_session
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest, require_access
from pdos_next.errors import DomainError
from pdos_next.ops.request_context import current_request_id

from .models import AgentEvent, AgentRun, AgentSession
from .run_failure import describe as describe_failure
from .run_feedback import FeedbackInput
from .run_store import (
    cancel_run,
    create_run,
    pending_question,
    run_revert_status,
    submit_answers,
)
from .search_preferences import SearchPreferences
from .stream_notifications import RunNotifications, wait_for_change

_READABLE_DAILY_STATES = {"queued", "running", "completed"}
_READABLE_ANSWER_STREAM_STATES = {"queued", "running", "completed", "partial"}


class StartInput(StrictModel):
    goal: str = Field(min_length=1, max_length=8000)
    idempotency_key: str = Field(min_length=8, max_length=160)
    session_id: UUID | None = None
    continue_from_run_id: UUID | None = None
    category_revision: CategoryRevision | None = None
    restart_from_run_id: UUID | None = None
    product_id: UUID | None = None
    proposal_id: UUID | None = None
    project_id: UUID | None = None
    sources: list[SourceRead] = Field(default_factory=list)
    requested_skills: list[RequestedSkill] = Field(default_factory=list, max_length=8)
    excluded_continued_skills: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=2,
    )
    search_preferences: SearchPreferences | None = None
    verification_action: VerificationAction | None = None
    work_followup_action: WorkFollowupAction | None = None
    lookup_depth: Literal["deep"] | None = None
    context_revision: int | None = Field(default=None, ge=1, strict=True)
    # P85 第 5 项: only a brand-new Session takes the switch here; later changes use
    # the Session memory-mode endpoint. Omitted means the Session's current mode.
    memory_off: bool | None = None
    # P121 第 8 项 “本轮不记”: this Run only reads no personal memory and leaves no
    # episode or proposal; the Session's own switch is not changed.
    memory_turn_off: Literal[True] | None = None


class SteerInput(StrictModel):
    """P180: a message added while the Run is still working."""

    text: str = Field(min_length=1, max_length=8000)
    idempotency_key: str = Field(min_length=8, max_length=150)


class AnswerInput(StrictModel):
    answers: dict
    idempotency_key: str = Field(min_length=8, max_length=160)
    question_sequence: int | None = Field(default=None, ge=1, strict=True)


@dataclass(frozen=True)
class ApiPorts:
    writer_for: object
    binding_for: object
    start_workflow: object
    signal_workflow: object
    cancel_workflow: object
    recover_call: object | None = None
    routing_configuration: object | None = None


def reference(row, ctx):
    return {
        "tenant_id": str(row.tenant_id),
        "category_id": str(row.category_id or ""),
        "actor_id": str(ctx.actor_id),
        "requester_id": str(row.requester_id),
        "subject_id": str(row.id),
    }


def router(engine, *, context_dependency, ports: ApiPorts):
    result = APIRouter()
    notifications = RunNotifications(engine)

    auth_dependency = Depends(context_dependency)

    def scoped_context(request: Request, ctx=auth_dependency):
        category = request.path_params.get("category_id")
        if str(ctx.category_id or "") != str(category or ""):
            raise DomainError("FORBIDDEN_SCOPE", "入口品类与已鉴权范围不一致。")
        return ctx

    run_dependency = Depends(scoped_context)

    def transaction(ctx, *, read_snapshot=False):
        return tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=read_snapshot,
        )

    def visible_run(session, ctx, row):
        if row is None or row.requester_id != ctx.requester_id:
            raise DomainError("FORBIDDEN_SCOPE", "运行不在当前可读范围。", 403)
        if row.proposal_id is not None:
            from pdos_next.domain.categories.preproject.access import proposal

            proposal(session, ctx, row.proposal_id)
        from pdos_next.agent.domain_bindings.project_scope import require_project

        require_project(session, ctx, row.project_id, row.product_id)
        return row

    from .session_views import router as session_router

    result.include_router(
        session_router(transaction=transaction, context_dependency=run_dependency)
    )

    from .session_presentation_api import router as presentation_router

    result.include_router(
        presentation_router(
            transaction=transaction, context_dependency=run_dependency, engine=engine
        )
    )

    from .source_views import router as source_router

    result.include_router(source_router(transaction=transaction, context_dependency=run_dependency))

    from .upload_views import router as upload_router

    result.include_router(upload_router(transaction=transaction, context_dependency=run_dependency))

    from .work_products import router as work_product_router

    result.include_router(
        work_product_router(transaction=transaction, context_dependency=run_dependency)
    )

    from pdos_next.agent.enterprise_search.api import router as enterprise_search_router

    from .work_state import router as work_state_router

    result.include_router(
        enterprise_search_router(transaction=transaction, context_dependency=run_dependency,
                                 engine=engine)
    )

    result.include_router(
        work_state_router(transaction=transaction, context_dependency=run_dependency)
    )

    from pdos_next.agent.memory.api import router as memory_router

    result.include_router(memory_router(transaction=transaction, context_dependency=run_dependency))

    @result.get("/v1/personal/agent-skills")
    def personal_skills(ctx=run_dependency):
        from pdos_next.agent.domain_bindings.requested_skills import reading

        with transaction(ctx, read_snapshot=True) as session:
            return reading(session, ctx)

    @result.post("/v1/categories/{category_id}/agent-runs", status_code=202)
    @result.post("/v1/personal/agent-runs", status_code=202)
    async def start(data: StartInput, ctx=run_dependency):
        if data.verification_action is not None and data.work_followup_action is not None:
            raise DomainError("INVALID_PAYLOAD", "一次续接只准备一个明确的行动。", 422)
        request_digest = digest(
            {
                "category_id": ctx.category_id,
                "request": data.model_dump(
                    exclude={"idempotency_key"}
                    | ({"project_id"} if data.project_id is None else set())
                    | ({"requested_skills"} if not data.requested_skills else set())
                    | ({"search_preferences"} if data.search_preferences is None else set())
                    | ({"verification_action"} if data.verification_action is None else set())
                    | ({"work_followup_action"} if data.work_followup_action is None else set())
                    | ({"lookup_depth"} if data.lookup_depth is None else set())
                    | ({"context_revision"} if data.context_revision is None else set())
                    | ({"category_revision"} if data.category_revision is None else set())
                    | ({"restart_from_run_id"} if data.restart_from_run_id is None else set())
                    | ({"memory_off"} if data.memory_off is None else set())
                    | ({"memory_turn_off"} if data.memory_turn_off is None else set())
                    | ({"excluded_continued_skills"}
                       if not data.excluded_continued_skills else set())
                ),
            }
        )
        def _admit():
            requested_for_event = data.requested_skills
            # Host callback binds proposal audience/source taint, not a client boolean.
            with transaction(ctx) as s:
                lock_key = (
                    f"xiaopai-start:{ctx.tenant_id}:{ctx.requester_id}:{data.idempotency_key}"
                )
                s.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": lock_key},
                )
                row = s.scalar(
                    select(AgentRun).where(
                        AgentRun.requester_id == ctx.requester_id,
                        AgentRun.intent_key == data.idempotency_key,
                    )
                )
                if row is not None:
                    if row.intent_digest != request_digest:
                        raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号对应不同目标。")
                    if ctx.category_id is not None:
                        require_access(s, ctx, row.product_id)
                    visible_run(s, ctx, row)
                else:
                    from .conversation import merge_binding, prepare

                    restart = None
                    if data.restart_from_run_id is not None:
                        from .context_restart import prepare as prepare_restart

                        effective, restart = prepare_restart(s, ctx, data)
                        parent = None
                    else:
                        effective, parent = prepare(s, ctx, data)
                    from pdos_next.agent.enterprise_search.assistant_depth import starting_profile

                    depth_profile = starting_profile(data.lookup_depth, parent)
                    from pdos_next.agent.domain_bindings.requested_skills import (
                        validate as validate_skills,
                    )

                    validate_skills(s, ctx, data.requested_skills)
                    from pdos_next.agent.enterprise_search.verification_actions import prepare_start

                    effective, action, requested_for_event = prepare_start(
                        s, ctx, effective, parent, data.verification_action,
                    )
                    work_action = None
                    if data.work_followup_action is not None:
                        from pdos_next.agent.enterprise_search.work_followup_actions import (
                            prepare_start,
                        )

                        effective, work_action, requested_for_event = prepare_start(
                            s, ctx, effective, parent, data.work_followup_action,
                        )
                    from pdos_next.agent.domain_bindings.requested_skills import validate_start

                    merged_skills = validate_start(
                        s, ctx, requested_for_event, parent=restart.parent if restart else parent,
                        excluded=data.excluded_continued_skills,
                    )
                    if restart is not None:
                        requested_for_event = merged_skills
                    binding = merge_binding(
                        ports.binding_for(s, ctx, effective), restart.parent if restart else parent,
                    )
                    if data.category_revision:
                        prepare_revision(s, ctx, data, parent=parent)
                    row = create_run(
                        s,
                        ctx,
                        goal=data.goal,
                        writer_id=ports.writer_for(s, ctx),
                        intent_key=data.idempotency_key,
                        session_id=effective.session_id,
                        product_id=effective.product_id,
                        proposal_id=effective.proposal_id,
                        project_id=effective.project_id,
                        continued_from_id=parent.id if parent else None,
                        private_context=binding.private_context,
                        data_categories=binding.data_categories,
                        customer_identities=binding.customer_identities,
                        read_sources=binding.read_sources,
                        outbound_context=getattr(binding, "outbound_context", None),
                        token_limit=getattr(binding, "token_limit", 100000),
                        validation_budget_id=getattr(binding, "validation_budget_id", None),
                        request_digest=request_digest,
                    )
                    from pdos_next.agent.kernel.daily_reply import PROFILE, eligible

                    row.versions = {**row.versions, "assistant_depth": depth_profile}
                    if eligible(data, row, parent=parent):
                        row.versions = {**row.versions, "reply_profile": PROFILE}
                    from pdos_next.agent.domain_bindings.category_interview import (
                        run_requires_research,
                    )

                    draft_origin = (
                        s.get(AgentRun, data.category_revision.run_id)
                        if data.category_revision
                        else None
                    )
                    if any(
                        run_requires_research(origin)
                        for origin in (draft_origin, parent)
                        if origin is not None
                    ):
                        row.versions = {**row.versions, "category_research_required": True}
                    if data.category_revision:
                        row.versions = {
                            **row.versions,
                            "category_revision": data.category_revision.model_dump(mode="json"),
                        }
                        if data.session_id:
                            # A draft can stay pending confirmation while its owner discusses it.
                            # Keep the display link separate from a completed-run continuation.
                            row.versions["draft_discussion_from_id"] = str(
                                data.category_revision.run_id
                            )
                    if action is not None:
                        row.versions = {**row.versions, "verification_action": action}
                    if work_action is not None:
                        row.versions = {**row.versions, "work_followup_action": work_action}
                    from .search_preferences import configure_start

                    configure_start(s, ctx, row, data.search_preferences)
                    from .context_corrections import configure_start as configure_context_start

                    configure_context_start(s, ctx, row, data, effective, parent)
                    from pdos_next.agent.memory.mode import configure_start as configure_memory

                    configure_memory(
                        s, ctx, row, data.memory_off,
                        new_session=data.session_id is None and data.continue_from_run_id is None
                        and data.restart_from_run_id is None,
                    )
                    from pdos_next.agent.memory.mode import configure_turn
                    from pdos_next.agent.memory.session_deletion import require_startable

                    configure_turn(row, data.memory_turn_off)
                    if data.session_id is not None or data.continue_from_run_id is not None \
                            or data.restart_from_run_id is not None:
                        require_startable(s, ctx, row, origin_run_ids=(
                            data.continue_from_run_id, data.restart_from_run_id))
                    if restart is not None:
                        from .context_restart import install

                        install(s, row, restart)
                    from pdos_next.agent.governance.task_routing import freeze_at_start

                    freeze_at_start(s, row, ports)
                ref = reference(row, ctx)
                value = {
                    "run_id": str(row.id),
                    "session_id": str(row.session_id),
                    "status": row.state,
                    "continued_from_id": (
                        str(row.continued_from_id) if row.continued_from_id else None
                    ),
                    **({"restarted_from_id": row.versions["work_state_restart"]["source_run_id"]}
                       if "work_state_restart" in row.versions else {}),
                }
                if not s.scalar(select(AgentEvent.id).where(AgentEvent.run_id == row.id)):
                    s.add(
                        AgentEvent(
                            tenant_id=ctx.tenant_id,
                            run_id=row.id,
                            sequence=1,
                            body={
                                "type": "accepted",
                                "status": "queued",
                                # W19: the API request that started this run.
                                **({"request_id": request_id}
                                   if (request_id := current_request_id()) else {}),
                                **(
                                    {
                                        "requested_skills": [
                                            item.model_dump(mode="json")
                                            for item in requested_for_event
                                        ]
                                    }
                                    if requested_for_event
                                    else {}
                                ),
                                **({"excluded_continued_skills": data.excluded_continued_skills}
                                   if data.excluded_continued_skills
                                   and data.restart_from_run_id is None else {}),
                            },
                        )
                    )
            return ref, value

        ref, value = await asyncio.to_thread(_admit)
        # A crash here leaves a stable queued Run. Repeating the same request starts the same
        # workflow ID; unavailable Temporal never falls back to local inference.
        try:
            await ports.start_workflow(ref)
        except Exception:
            value["execution_state"] = "durable_runtime_unavailable"
        return value

    @result.post("/v1/categories/{category_id}/agent-runs/{run_id}/calls/{call_id}/recover")
    def recover(run_id: UUID, call_id: UUID, ctx=run_dependency):
        if ports.recover_call is None:
            raise DomainError("SOURCE_UNAVAILABLE", "领域回执恢复端口尚未配置。")
        return ports.recover_call(ctx, run_id, call_id)

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}")
    @result.get("/v1/personal/agent-runs/{run_id}")
    def read(run_id: UUID, ctx=run_dependency):
        from pdos_next.agent.enterprise_search.assistant_answer import (
            readable_runs,
            stored_answer,
        )
        from pdos_next.agent.governance.run_reconciliation import completed_record
        from pdos_next.agent.subtasks.research_result import retained

        from .conversation import answered, links
        from .process_view import read_process
        from .session_bindings import current_proposal_id
        from .steering import view as steer_view

        with transaction(ctx, read_snapshot=True) as s:
            actual = s.get(AgentRun, run_id)
            if actual is None:
                from .owner_history import goals, hidden_detail

                recorded = goals(s, ctx, run_id=run_id)
                if recorded:
                    return hidden_detail(recorded[0])
            row = visible_run(s, ctx, actual)
            conversation = s.get(AgentSession, row.session_id)
            if conversation is None:
                raise DomainError("FORBIDDEN_SCOPE", "原会话不在当前可读范围。", 403)
            session_proposal_id = current_proposal_id(s, conversation)
            if session_proposal_id is not None and session_proposal_id != row.proposal_id:
                from pdos_next.domain.categories.preproject.access import proposal

                proposal(s, ctx, session_proposal_id)
            # D757: after the scope checks, the check every Session list also uses. A Run
            # whose carried sources are gone reads as the same hidden head, not a bare 403.
            sources = readable_runs(s, [row]).get(row.id)
            if sources is None:
                from .owner_history import hidden_detail, source_hidden_goal

                return hidden_detail(source_hidden_goal(row, conversation, session_proposal_id))
            from pdos_next.domain.my_work.summary_runtime import checked_result

            answer = checked_result(s, ctx, row)
            if answer is None:
                answer = stored_answer(s, row, sources)
            from pdos_next.agent.domain_bindings.project_current_context import (
                checked_result as checked_project_result,
            )

            answer = checked_project_result(s, ctx, row, answer)
            revert_result = None
            if row.revert_receipt_id:
                from pdos_next.core.models import Receipt

                reverted = s.get(Receipt, row.revert_receipt_id)
                if (
                    reverted and reverted.subject_type == "agent_run"
                    and reverted.subject_id == row.id and reverted.operation == "ai.run.revert"
                    and reverted.requester_id == ctx.requester_id
                ):
                    revert_result = {"receipt_id": str(reverted.id), **reverted.result}
            return {
                "run_id": str(row.id),
                "goal": row.goal,
                "session_id": str(row.session_id),
                "conversation": links(s, row),
                "product_id": str(row.product_id) if row.product_id else None,
                "proposal_id": str(row.proposal_id) if row.proposal_id else None,
                "session_proposal_id": str(session_proposal_id) if session_proposal_id else None,
                "project_id": str(row.project_id) if row.project_id else None,
                "status": row.state,
                "result": answer,
                "retained_research": retained(s, row)
                if not ((answer or {}).get("result") or {}).get("research") else None,
                "error_code": row.error_code,
                "failure": describe_failure(row),
                "reconciliation": completed_record(s, row),
                "process": read_process(s, row),
                "steers": steer_view(s, row),
                "answers": answered(s, row),
                "versions": row.versions,
                "revert_result": revert_result,
                **run_revert_status(row),
            }

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/process")
    @result.get("/v1/personal/agent-runs/{run_id}/process")
    def process(
        run_id: UUID,
        before: int | None = Query(default=None, ge=1),
        source_cursor: UUID | None = None,
        receipt_cursor: UUID | None = None,
        page_size: int = Query(default=25, ge=1, le=100),
        ctx=run_dependency,
    ):
        from .process_view import read_process

        with transaction(ctx, read_snapshot=True) as session:
            row = session.scalar(
                select(AgentRun)
                .where(AgentRun.id == run_id)
                .options(
                    load_only(
                        AgentRun.id,
                        AgentRun.tenant_id,
                        AgentRun.category_id,
                        AgentRun.proposal_id,
                        AgentRun.product_id,
                        AgentRun.project_id,
                        AgentRun.requester_id,
                        # Receipt visibility also validates fixed service-run bindings.
                        AgentRun.trigger,
                        AgentRun.writer_id,
                        AgentRun.intent_digest,
                        AgentRun.goal,
                        AgentRun.validation_budget_id,
                        AgentRun.token_limit,
                        AgentRun.state,
                        AgentRun.error_code,
                        AgentRun.created_at,
                        AgentRun.reverted_at,
                        AgentRun.read_sources,
                        raiseload=True,
                    )
                )
            )
            return read_process(
                session,
                visible_run(session, ctx, row),
                before=before,
                page_size=page_size,
                source_cursor=source_cursor,
                receipt_cursor=receipt_cursor,
            )

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/trace")
    @result.get("/v1/personal/agent-runs/{run_id}/trace")
    def run_trace(run_id: UUID, ctx=run_dependency):
        """W19: nodes, model calls, context and time of the requester's own run."""
        from .run_trace import read_trace

        with transaction(ctx, read_snapshot=True) as session:
            row = visible_run(session, ctx, session.get(AgentRun, run_id))
            return read_trace(session, row)

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/continuation")
    @result.get("/v1/personal/agent-runs/{run_id}/continuation")
    def continuation(run_id: UUID, ctx=run_dependency):
        from pdos_next.agent.governance.run_reconciliation import owner

        with transaction(ctx, read_snapshot=True) as session:
            row = session.scalar(
                select(AgentRun)
                .where(AgentRun.id == run_id)
                .options(
                    load_only(
                        AgentRun.id,
                        AgentRun.tenant_id,
                        AgentRun.category_id,
                        AgentRun.proposal_id,
                        AgentRun.product_id,
                        AgentRun.project_id,
                        AgentRun.requester_id,
                        AgentRun.state,
                        AgentRun.reverted_at,
                        AgentRun.session_id,
                        AgentRun.versions,
                        raiseload=True,
                    )
                )
            )
            owner(session, ctx, visible_run(session, ctx, row))
            from pdos_next.agent.domain_bindings.requested_skills import recent

            from .context_restart import recovery_view
            from .conversation import next_turn

            child = session.execute(next_turn(row)).one_or_none()
            return {
                "run_id": str(row.id),
                "owner_id": str(row.requester_id),
                "continued_skills": [
                    item.model_dump(mode="json") for item in recent(session, row.id)
                ],
                "context_restart": recovery_view(session, row),
                "can_continue": not row.reverted_at
                and row.state in {"completed", "partial", "failed", "cancelled"}
                and child is None,
                "existing": {
                    "run_id": str(child.id),
                    "goal": child.goal,
                    "idempotency_key": child.intent_key,
                }
                if child
                else None,
            }

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/reconciliation")
    @result.get("/v1/personal/agent-runs/{run_id}/reconciliation")
    def inspect_reconciliation(
        run_id: UUID,
        call_cursor: UUID | None = None,
        receipt_cursor: UUID | None = None,
        page_size: int = Query(default=50, ge=1, le=100),
        ctx=run_dependency,
    ):
        from pdos_next.agent.governance.run_reconciliation import inspect

        with transaction(ctx) as session:
            row = visible_run(session, ctx, session.get(AgentRun, run_id))
            return inspect(
                session,
                ctx,
                row,
                call_cursor=call_cursor,
                receipt_cursor=receipt_cursor,
                page_size=page_size,
            )

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/feedback")
    @result.get("/v1/personal/agent-runs/{run_id}/feedback")
    def feedback(
        run_id: UUID,
        before: int | None = Query(default=None, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        request_key: UUID | None = None,
        ctx=run_dependency,
    ):
        from .run_feedback import lookup, read

        with transaction(ctx, read_snapshot=True) as session:
            return read(
                session,
                ctx,
                visible_run(session, ctx, lookup(session, run_id)),
                before=before,
                page_size=page_size,
                request_key=request_key,
            )

    @result.post("/v1/categories/{category_id}/agent-runs/{run_id}/feedback")
    @result.post("/v1/personal/agent-runs/{run_id}/feedback")
    def save_feedback(run_id: UUID, data: FeedbackInput, ctx=run_dependency):
        from .run_feedback import lookup, record

        with transaction(ctx) as session:
            row = lookup(session, run_id, lock=True)
            return record(session, ctx, visible_run(session, ctx, row), data)

    @result.post("/v1/categories/{category_id}/agent-runs/{run_id}/reconciliation")
    @result.post("/v1/personal/agent-runs/{run_id}/reconciliation")
    async def finalize_reconciliation(run_id: UUID, data: ReconcileInput, ctx=run_dependency):
        from pdos_next.agent.governance.run_reconciliation import finalize

        def _finalize_sync():
            value = finalize(engine, ctx, run_id, expected_cancel_epoch=data.expected_cancel_epoch)
            if value["reconciliation"] is not None:
                with transaction(ctx) as session:
                    visible_run(session, ctx, session.get(AgentRun, run_id))
            return value

        # P273 (D907): offload sync reconciliation DB transaction off the asyncio event loop.
        value = await asyncio.to_thread(_finalize_sync)
        if value["reconciliation"] is not None:
            try:
                await ports.cancel_workflow(ctx.tenant_id, run_id)
            except Exception:
                value["workflow_cleanup_pending"] = True
        return value

    @result.get("/v1/categories/{category_id}/agent-runs")
    @result.get("/v1/personal/agent-runs")
    def history(
        cursor: UUID | None = None,
        page_size: int = 50,
        proposal_id: UUID | None = None,
        project_id: UUID | None = None,
        ctx=run_dependency,
    ):
        from pdos_next.agent.enterprise_search.assistant_answer import hidden_runs

        from .session_views import _after, _anchor, _head, _human, _runs, _sessions

        with transaction(ctx, read_snapshot=True) as s:
            _human(s, ctx, proposal_id, project_id)
            heads = _runs(_sessions(ctx, proposal_id, project_id))
            query = select(heads)
            if cursor is not None:
                anchor = _anchor(s, select(
                    heads.c.created_at, heads.c.run_id.label("identity"),
                ).where(heads.c.run_id == cursor))
                query = _after(query, heads.c.created_at, heads.c.run_id, anchor)
            limit = min(max(page_size, 1), 200)
            rows = s.execute(query.order_by(
                heads.c.created_at.desc(), heads.c.run_id.desc(),
            ).limit(limit + 1)).mappings().all()
            page = rows[:limit]
            readable = {row.id: row for row in s.scalars(select(AgentRun).where(
                AgentRun.id.in_([row["run_id"] for row in page if row["status"] != "hidden"]),
            ))} if page else {}
            hidden = hidden_runs(s, list(readable.values()))
            items = []
            for head in page:
                if head["status"] == "hidden" or head["run_id"] in hidden:
                    items.append({**_head(head, hidden=hidden),
                        "product_id": str(head["product_id"]) if head["product_id"] else None,
                        "proposal_id": None,
                        "project_id": str(head["project_id"]) if head["project_id"] else None})
                    continue
                row = readable[head["run_id"]]
                items.append({
                    "run_id": str(row.id), "goal": row.goal,
                    "product_id": str(row.product_id) if row.product_id else None,
                    "proposal_id": str(row.proposal_id) if row.proposal_id else None,
                    "project_id": str(row.project_id) if row.project_id else None,
                    "status": row.state, "error_code": row.error_code,
                    "created_at": row.created_at.isoformat(), **run_revert_status(row),
                })
            return {
                "items": items,
                "next_cursor": str(page[-1]["run_id"]) if len(rows) > limit else None,
            }

    @result.post("/v1/personal/agent-runs/{run_id}/category-draft-edits")
    def save_category_draft(run_id: UUID, data: SaveDraft, ctx=run_dependency):
        with transaction(ctx) as s:
            return save_edits(s, ctx, run_id, data)

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/events")
    @result.get("/v1/personal/agent-runs/{run_id}/events")
    def events(run_id: UUID, after: int = 0, page_size: int = 50, ctx=run_dependency):
        from pdos_next.agent.domain_bindings.category_candidate import event_views
        from pdos_next.agent.enterprise_search.assistant_answer import checked_sources

        with transaction(ctx, read_snapshot=True) as s:
            row = visible_run(s, ctx, s.get(AgentRun, run_id))
            checked_sources(s, row)
            daily = row.versions.get("reply_profile") == "daily-text/v1"
            # node_span is diagnostic timing for the run trace (W19), not stream content.
            query = select(AgentEvent).where(
                AgentEvent.run_id == row.id, AgentEvent.sequence > after,
                AgentEvent.body["type"].astext.is_distinct_from("node_span"),
            )
            if not daily or row.reverted_at or row.state not in _READABLE_DAILY_STATES:
                query = query.where(AgentEvent.body["type"].astext.is_distinct_from(
                    "daily_text_delta"
                ))
            if row.reverted_at or row.state not in _READABLE_ANSWER_STREAM_STATES:
                query = query.where(AgentEvent.body["type"].astext.is_distinct_from(
                    "answer_text_delta"
                ))
            rows = s.scalars(
                query.order_by(AgentEvent.sequence).limit(min(max(page_size, 1), 200))
            ).all()
            question = pending_question(s, row)
            return {
                "items": event_views(s, row, rows),
                "daily_reply": daily,
                "next_cursor": rows[-1].sequence if rows else after,
                "question_sequence": question.sequence if question else None,
                "status": row.state,
                "reverted": row.reverted_at is not None,
            }

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/candidates")
    def candidates(
        run_id: UUID,
        after: int = Query(default=0, ge=0),
        page_size: int = Query(default=50, ge=1, le=200),
        ctx=run_dependency,
    ):
        from pdos_next.agent.domain_bindings.domain_candidates import read as read_candidates

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            row = visible_run(s, ctx, s.get(AgentRun, run_id))
            return read_candidates(s, ctx, row, after=after, page_size=page_size)

    @result.post("/v1/categories/{category_id}/agent-runs/{run_id}/answers", status_code=202)
    @result.post("/v1/personal/agent-runs/{run_id}/answers", status_code=202)
    async def answer(run_id: UUID, data: AnswerInput, ctx=run_dependency):
        def _commit():
            with transaction(ctx) as s:
                entry, was_created = submit_answers(
                    s, ctx, run_id, answers=data.answers, idempotency_key=data.idempotency_key,
                    question_sequence=data.question_sequence,
                )
                entry_id = str(entry.id)
                visible_run(s, ctx, s.get(AgentRun, run_id))
                return entry_id, was_created

        identity, created = await asyncio.to_thread(_commit)
        if created:
            # Low-latency first attempt. The same transaction as the input already
            # enqueued the reference, even if this process dies before the signal.
            try:
                await ports.signal_workflow(ctx.tenant_id, run_id, identity)
            except Exception as error:
                logging.getLogger(__name__).warning(
                    "Answer signal deferred to worker: %s", type(error).__name__
                )

        return {"run_id": str(run_id), "answer_ref": identity, "status": "resume_requested"}

    @result.post("/v1/categories/{category_id}/agent-runs/{run_id}/steer", status_code=202)
    @result.post("/v1/personal/agent-runs/{run_id}/steer", status_code=202)
    def steer(run_id: UUID, data: SteerInput, ctx=run_dependency):
        # P180: committed only. The model node reads it at its next turn; no signal.
        from .steering import record_steer, view

        with transaction(ctx) as s:
            row = visible_run(s, ctx, s.get(AgentRun, run_id))
            entry = record_steer(
                s, ctx, run_id, text=data.text, idempotency_key=data.idempotency_key,
            )
            return {"run_id": str(run_id), "steer_id": str(entry.id), "status": "accepted",
                    "steers": view(s, row)}

    @result.post("/v1/categories/{category_id}/agent-runs/{run_id}/cancel")
    @result.post("/v1/personal/agent-runs/{run_id}/cancel")
    async def cancel(run_id: UUID, ctx=run_dependency):
        def _commit():
            with transaction(ctx) as s:
                return cancel_run(s, ctx, run_id)

        value = await asyncio.to_thread(_commit)
        try:
            await ports.cancel_workflow(ctx.tenant_id, run_id)
        except Exception:
            value["workflow_cancel_pending"] = True
        return value

    @result.get("/v1/categories/{category_id}/agent-runs/{run_id}/stream")
    @result.get("/v1/personal/agent-runs/{run_id}/stream")
    async def stream(run_id: UUID, request: Request, after: int = 0, ctx=run_dependency):
        # Authenticate before headers, and re-read RLS on every page. Disconnecting
        # the process panel leaves the durable workflow running.
        resume_after = max(0, after)
        header_id = request.headers.get("last-event-id")
        if header_id and header_id.isascii() and header_id.isdigit():
            resume_after = max(resume_after, int(header_id))
        initial = await asyncio.to_thread(events, run_id, resume_after, 1, ctx)

        async def frames(changed):
            cursor = resume_after
            first_page = True
            while not await request.is_disconnected():
                changed.clear()
                try:
                    page = await asyncio.to_thread(events, run_id, cursor, 100, ctx)
                except DomainError:
                    yield 'event: unavailable\ndata: {"code":"FORBIDDEN_SCOPE"}\n\n'
                    return
                readable_text = page["status"] in _READABLE_DAILY_STATES
                if initial["daily_reply"] and (page["reverted"] or not readable_text):
                    yield 'event: unavailable\ndata: {}\n\n'
                    return
                if first_page:
                    # P249: emit ready for both daily and live runs so SSE reconnects
                    # restore buffered streaming text instead of staying blank.
                    yield "event: ready\ndata: {}\n\n"
                first_page = False
                for item in page["items"]:
                    cursor = item["sequence"]
                    yield (
                        f"id: {cursor}\nevent: process\ndata: "
                        + json.dumps(item["event"], ensure_ascii=False)
                        + "\n\n"
                    )
                if len(page["items"]) == 100:
                    continue
                if page["reverted"] or page["status"] in {
                    "completed",
                    "partial",
                    "cancelled",
                    "failed",
                }:
                    yield (
                        "event: end\ndata: "
                        + json.dumps({"status": page["status"], "reverted": page["reverted"]})
                        + "\n\n"
                    )
                    return
                yield ": heartbeat\n\n"
                # Recheck access even when a grant expires without a new run event.
                await wait_for_change(changed, 1 if initial["daily_reply"] else 2)

        async def generate():
            with notifications.subscribe(run_id) as changed:
                async for frame in frames(changed):
                    yield frame

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return result
