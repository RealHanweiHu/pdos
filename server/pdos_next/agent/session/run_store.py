"""Run lifecycle, inputs, cancellation and withdrawal."""

from uuid import UUID, uuid4, uuid5

from sqlalchemy import func, or_, select, text

from pdos_next.core.models import Principal
from pdos_next.core.service import digest, require_access
from pdos_next.errors import DomainError

from .call_ledger import CallLedger
from .models import AgentEvent, AgentInput, AgentRun, AgentSession, AgentToolCall
from .session_bindings import current_proposal_id


class KernelStore(CallLedger):
    def emit(self, scope, body):
        with self.transaction(scope, lock=True) as (session, run):
            seq = (
                session.scalar(
                    select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
                        AgentEvent.run_id == run.id
                    )
                )
                + 1
            )
            event = AgentEvent(
                id=uuid4(), tenant_id=scope.tenant_id, run_id=run.id, sequence=seq, body=body
            )
            session.add(event)
            return event.id

    def events(self, scope, after=0, page_size=50):
        with self.transaction(scope) as (session, run):
            rows = session.scalars(
                select(AgentEvent)
                .where(AgentEvent.run_id == run.id, AgentEvent.sequence > after)
                .order_by(AgentEvent.sequence)
                .limit(min(max(page_size, 1), 200))
            ).all()
            return [{"sequence": row.sequence, "body": row.body} for row in rows]

    def finish(self, scope, result):
        with self.transaction(scope, lock=True) as (session, run):
            previous_state = run.state
            from .work_state import record_finish

            result = record_finish(session, run, result)
            run.result, run.state = (
                result,
                "partial" if result["status"] == "partial" else "completed",
            )
            from .process_view import record_state

            if previous_state != run.state:
                record_state(session, run)


def create_run(
    session,
    ctx,
    *,
    goal,
    writer_id,
    intent_key,
    session_id=None,
    product_id=None,
    proposal_id=None,
    project_id=None,
    trigger="conversation",
    private_context=False,
    data_categories=("public",),
    customer_identities=(),
    token_limit=100000,
    read_sources=(),
    outbound_context=None,
    validation_budget_id=None,
    request_digest=None,
    continued_from_id=None,
):
    from pdos_next.core.database import require_context

    require_context(session, ctx)
    actor = session.get(Principal, ctx.actor_id)
    writer = session.get(Principal, writer_id)
    if (
        ctx.run_id
        or getattr(ctx, "agent_run_id", None)
        or ctx.actor_id != ctx.requester_id
        or not actor
        or actor.kind != "human"
        or not actor.active
        or not writer
        or writer.kind != "agent"
        or not writer.active
    ):
        raise DomainError("FORBIDDEN_SCOPE", "发起人与独立 AI 身份须由服务器绑定。")
    if project_id is not None:
        from pdos_next.agent.domain_bindings.project_scope import require_project

        actual_project = require_project(session, ctx, project_id, product_id, lock=True)
        private_context = private_context or actual_project.visibility != "category"
    fingerprint = request_digest or digest(
        [
            goal,
            session_id,
            ctx.category_id,
            product_id,
            proposal_id,
            trigger,
            validation_budget_id,
            sorted(read_sources, key=lambda r: str(r["artifact_id"])),
            *([{"project_id": project_id}] if project_id is not None else []),
        ]
    )
    if (
        not isinstance(fingerprint, str)
        or len(fingerprint) != 64
        or any(value not in "0123456789abcdef" for value in fingerprint)
    ):
        raise DomainError("INVALID_PAYLOAD", "运行请求摘要无效。", 422)
    prior = session.scalar(
        select(AgentRun).where(
            AgentRun.requester_id == ctx.requester_id, AgentRun.intent_key == intent_key
        )
    )
    if prior:
        if prior.intent_digest != fingerprint:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号对应不同目标。")
        return prior
    personal_sources = None
    if read_sources and ctx.category_id is None:
        # P91: only the Human requester's currently readable sources, per actual category.
        from .personal_sources import canonical

        if product_id is not None or proposal_id is not None or project_id is not None:
            raise DomainError("FORBIDDEN_SCOPE", "个人运行不能绑定业务对象。", 403)
        read_sources, personal_sources = canonical(session, ctx, read_sources, writer_id)
    elif read_sources:
        from pdos_next.core.contracts import SourceRead
        from pdos_next.core.service import source_for

        require_access(session, ctx, product_id)
        canonical_reads = []
        for ref in read_sources:
            parsed = SourceRead.model_validate(
                {key: value for key, value in ref.items() if key != "product_id"}
            )
            source_product = UUID(ref["product_id"]) if ref.get("product_id") else None
            actual = source_for(
                session,
                ctx,
                product_id or source_product,
                parsed.artifact_id,
                parsed.expected_revision,
            )
            actual_product = str(actual.product_id) if actual.product_id else None
            if ref.get("product_id") != actual_product:
                raise DomainError("FORBIDDEN_SCOPE", "运行来源须保留原件的实际型号范围。", 403)
            canonical_reads.append({**parsed.model_dump(mode="json"), "product_id": actual_product})
        read_sources = canonical_reads
    if session_id:
        conversation = session.get(AgentSession, session_id)
        if (
            not conversation
            or conversation.owner_id != ctx.requester_id
            or conversation.category_id != ctx.category_id
            or conversation.product_id != product_id
            or current_proposal_id(session, conversation) != proposal_id
            or getattr(conversation, "project_id", None) != project_id
        ):
            raise DomainError("FORBIDDEN_SCOPE", "会话范围不一致。")
    else:
        conversation = AgentSession(
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            product_id=product_id,
            proposal_id=proposal_id,
            project_id=project_id,
            owner_id=ctx.requester_id,
        )
        session.add(conversation)
        session.flush()
    # Taint is supplied by the trusted host source read-set, never by model arguments.
    project_metadata, project_facts = None, None
    if project_id is not None:
        from pdos_next.agent.domain_bindings.project_object_reads import bind_project_metadata

        project_metadata = bind_project_metadata(
            session, ctx, actual_project, require_access(session, ctx, product_id)
        )
        private_context = private_context or project_metadata["private_objects"]
        data_categories = tuple(sorted(set(data_categories) | {"internal"}))
        from pdos_next.agent.domain_bindings.project_current_context import (
            bind as bind_project_facts,
        )

        project_facts = bind_project_facts(session, ctx, actual_project)
        private_context = private_context or project_facts["private_context"]
        data_categories = tuple(sorted(
            set(data_categories) | set(project_facts["data_categories"]),
        ))
        # Native context dependencies classify and recheck this Run independently.
        # Only the existing Human/proposal binding supplies explicit read_sources.
    run = AgentRun(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product_id,
        proposal_id=proposal_id,
        project_id=project_id,
        session_id=conversation.id,
        continued_from_id=continued_from_id,
        requester_id=ctx.requester_id,
        writer_id=writer_id,
        trigger=trigger,
        goal=goal,
        intent_key=intent_key,
        intent_digest=fingerprint,
        private_context=private_context,
        data_categories=list(data_categories),
        customer_identities=list(customer_identities),
        token_limit=token_limit,
        read_sources=list(read_sources),
        versions={
            "subtask_routing": 1,
            **({"proposal_context": outbound_context} if outbound_context is not None else {}),
            **({"project_metadata_context": project_metadata} if project_metadata else {}),
            **({"project_current_context": project_facts} if project_facts else {}),
            **({"personal_sources": personal_sources} if personal_sources else {}),
        },
        validation_budget_id=validation_budget_id,
    )
    session.add(run)
    session.flush()
    return run

def cancel_run(session, ctx, run_id):
    from pdos_next.core.database import require_context

    require_context(session, ctx)
    run = session.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
    if (
        not run
        or run.requester_id != ctx.actor_id
        or ctx.run_id
        or getattr(ctx, "agent_run_id", None)
        or ctx.actor_id != ctx.requester_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "只能取消本人运行。")
    if not run.reverted_at and run.state not in {"completed", "partial", "failed", "cancelled"}:
        calls = session.scalars(
            select(AgentToolCall)
            .where(AgentToolCall.run_id == run.id, AgentToolCall.state == "started")
            .with_for_update()
        ).all()
        for call in calls:
            run.used_tokens += call.reserved_tokens
            call.charged_tokens += call.reserved_tokens
            call.reserved_tokens, call.state, call.error_code = 0, "unknown", "CANCELLED_RUN"
        run.held_tokens, run.state = 0, "cancelled"
        run.cancel_epoch += 1
        from .work_state import record_finish

        record_finish(session, run, run.result or {})
        from .process_view import record_state

        record_state(session, run)
    return {
        "run_id": str(run.id),
        "status": run.state,
        "cancel_epoch": run.cancel_epoch,
        "held_tokens": run.held_tokens,
    }

def prepare_run_revert(session, ctx, run_id, *, lock=False):
    """Return the complete, readable actual receipt set in the caller's existing UOW.

    The narrowly scoped database index includes hidden receipt IDs so RLS cannot
    silently truncate this set. Public domain owners validate reversibility and
    dependencies, then reverse every business object in this same transaction.
    """
    from pdos_next.core.database import require_context
    from pdos_next.core.models import Receipt

    require_context(session, ctx)
    actor = session.get(Principal, ctx.actor_id)
    query = select(AgentRun).where(AgentRun.id == run_id)
    run = session.scalar(query.with_for_update() if lock else query)
    if (
        not run
        or run.tenant_id != ctx.tenant_id
        or run.category_id != ctx.category_id
        or run.requester_id != ctx.requester_id
        or ctx.actor_id != ctx.requester_id
        or ctx.run_id
        or getattr(ctx, "agent_run_id", None)
        or not actor
        or not actor.active
        or actor.kind != "human"
    ):
        raise DomainError("FORBIDDEN_SCOPE", "只能以当前授权撤回本人运行。")
    if run.category_id and not session.scalar(
        text("SELECT category_access(:tenant,:category,true)"),
        {"tenant": ctx.tenant_id, "category": ctx.category_id},
    ):
        raise DomainError("FORBIDDEN_SCOPE", "整次撤回需要当前品类写入授权。")
    ids = set(session.scalars(text("SELECT kernel_run_receipt_ids(:id)"), {"id": run.id}))
    receipts = (
        session.scalars(
            select(Receipt).where(Receipt.id.in_(ids)).order_by(Receipt.created_at, Receipt.id)
        ).all()
        if ids
        else []
    )
    recorded = set(
        session.scalars(
            select(AgentToolCall.receipt_id).where(
                AgentToolCall.run_id == run.id, AgentToolCall.receipt_id.is_not(None)
            )
        )
    )
    if {r.id for r in receipts} != ids or not recorded.issubset(ids):
        raise DomainError("FORBIDDEN_SCOPE", "运行有缺失或当前不可读回执，不能部分撤回。")
    for receipt in receipts:
        from pdos_next.domain.projects.npi.origins import receipt_is_candidate

        if (
            receipt.tenant_id != run.tenant_id
            or receipt.category_id != run.category_id
            or (run.product_id is not None and receipt.product_id != run.product_id)
            or not (
                receipt.actor_id == run.writer_id
                or (
                    receipt.actor_id == run.requester_id
                    and receipt.result.get("origin") == "ai_draft"
                    and receipt.result.get("writer_id") == str(run.writer_id)
                    and receipt_is_candidate(session, ctx, receipt)
                )
                or (
                    # P282: the requester adopted this run's own snapshot candidate (T1),
                    # with its confirmation and adoption event (``s0_1029`` checks both).
                    receipt.actor_id == run.requester_id
                    and receipt.operation == "research.snapshot.register"
                    and receipt.result.get("prepared_by_run_id") == str(run.id)
                    and receipt.confirmation_id is not None
                    and session.scalar(
                        select(AgentEvent.id).where(
                            AgentEvent.tenant_id == run.tenant_id,
                            AgentEvent.run_id == run.id,
                            AgentEvent.body["type"].astext == "snapshot_candidate_adopted",
                            AgentEvent.body["receipt_id"].astext == str(receipt.id),
                        )
                    )
                    is not None
                )
                or (
                    receipt.actor_id == run.requester_id
                    and receipt.operation
                    in {"evidence.claim.record", "product.definition.item.patch"}
                    and receipt.result.get("origin") == "ai_draft"
                    and receipt.result.get("writer_id") == str(run.writer_id)
                    and receipt.result.get("confirmed_by") == str(run.requester_id)
                )
            )
            or receipt.requester_id != run.requester_id
            or receipt.agent_run_id != run.id
            or receipt.run_id is not None
        ):
            raise DomainError("FORBIDDEN_SCOPE", "回执与实际运行身份或范围不一致。")
    return run, receipts

def finish_run_revert(session, ctx, run_id, *, revert_receipt_id, expected_cancel_epoch):
    """Stamp only technical state after the public owner flushed its Human receipt."""
    from pdos_next.core.models import Receipt

    run, _receipts = prepare_run_revert(session, ctx, run_id, lock=True)
    if run.reverted_at:
        if run.revert_receipt_id != revert_receipt_id:
            raise DomainError("VERSION_CONFLICT", "运行已由另一撤回回执完成。")
        return run_revert_status(run)
    if run.cancel_epoch != expected_cancel_epoch:
        raise DomainError("VERSION_CONFLICT", "运行已改变，请重新确认整次撤回。")
    receipt = session.get(Receipt, revert_receipt_id)
    if (
        not receipt
        or receipt.tenant_id != run.tenant_id
        or receipt.category_id != run.category_id
        or receipt.product_id != run.product_id
        or receipt.actor_id != ctx.actor_id
        or receipt.requester_id != ctx.requester_id
        or receipt.operation != "ai.run.revert"
        or receipt.subject_type != "agent_run"
        or receipt.subject_id != run.id
        or receipt.agent_run_id is not None
        or receipt.run_id is not None
    ):
        raise DomainError("FORBIDDEN_SCOPE", "须使用公共命令的实际整次撤回回执。")
    calls = session.scalars(
        select(AgentToolCall)
        .where(AgentToolCall.run_id == run.id, AgentToolCall.state == "started")
        .order_by(AgentToolCall.id)
        .with_for_update()
    ).all()
    consumed = 0
    for call in calls:
        # A started send has unknown outcome; retain its conservative token/fee cost.
        consumed += call.reserved_tokens
        call.charged_tokens += call.reserved_tokens
        call.reserved_tokens, call.state, call.error_code = 0, "unknown", "CANCELLED_RUN"
    session.flush()
    run.used_tokens += consumed
    run.held_tokens = 0
    run.cancel_epoch += 1
    run.reverted_at, run.reverted_by, run.revert_receipt_id = (
        receipt.created_at,
        ctx.actor_id,
        receipt.id,
    )
    sequence = (
        session.scalar(
            select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
                AgentEvent.run_id == run.id
            )
        )
        + 1
    )
    session.add(
        AgentEvent(
            tenant_id=run.tenant_id,
            run_id=run.id,
            sequence=sequence,
            body={
                "type": "run_reverted",
                "receipt_id": str(receipt.id),
                "cancel_epoch": run.cancel_epoch,
            },
        )
    )
    session.flush()
    return run_revert_status(run)

def run_revert_status(run):
    return {
        "reverted": run.reverted_at is not None,
        "reverted_at": run.reverted_at.isoformat() if run.reverted_at else None,
        "reverted_by": str(run.reverted_by) if run.reverted_by else None,
        "revert_receipt_id": str(run.revert_receipt_id) if run.revert_receipt_id else None,
        "cancel_epoch": run.cancel_epoch,
    }

def current_wait_event(session, run):
    """Read the event that opened the current wait, excluding later node replays."""
    if run.state != "waiting_input" or run.error_code or run.reverted_at:
        return None
    events = select(AgentEvent).where(AgentEvent.run_id == run.id)
    kind = AgentEvent.body["type"].astext
    wait_sequence = session.scalar(
        select(func.max(AgentEvent.sequence)).where(
            AgentEvent.run_id == run.id, kind == "run_state",
            AgentEvent.body["status"].astext == "waiting_input",
        )
    )
    if wait_sequence is not None:
        # The route node emits the question again when it consumes the signal.
        # Only events before entering this particular wait can have opened it.
        events = events.where(AgentEvent.sequence < wait_sequence)
    return session.scalar(events.where(or_(
        kind.in_(("needs_input", "category_candidate", "category_adopted")),
        (kind == "run_state") & (AgentEvent.body["status"].astext == "running"),
    )).order_by(AgentEvent.sequence.desc()).limit(1))

def answer_wait(session, run):
    """The question (or model availability retry) the server is currently waiting on."""
    if run.state != "waiting_input" or run.reverted_at:
        return None
    return session.scalar(select(AgentEvent).where(
        AgentEvent.tenant_id == run.tenant_id, AgentEvent.run_id == run.id,
        AgentEvent.sequence == func.kernel_answer_wait_turn(run.tenant_id, run.id),
    ))




# W22 D941 helpers moved to core so domain readers need not import this module.
from pdos_next.core.run_waits import current_wait_answered, wait_events  # noqa: E402,F401


def pending_question(session, run):

    event = answer_wait(session, run)
    if not event or event.body["type"] != "needs_input":
        return None
    submitted = session.scalar(select(AgentInput.id).where(
        AgentInput.run_id == run.id, AgentInput.waiting_turn_id == event.sequence,
    ))
    return event if submitted is None else None


def record_answers(session, ctx, run_id, **submission):
    entry, _ = submit_answers(session, ctx, run_id, **submission)
    return entry


def submit_answers(session, ctx, run_id, *, answers, idempotency_key, question_sequence=None):
    """Return the immutable input and whether this transaction created it."""
    from pdos_next.core.database import require_context


    require_context(session, ctx)
    if answers.get("type") == "category_adoption" or idempotency_key.startswith(
        "category-adoption:"
    ):
        raise DomainError("FORBIDDEN_SCOPE", "品类采用须经本人确认创建并取得实际回执。")
    if answers.get("type") == "steer" or idempotency_key.startswith("steer:"):
        # P180: a mid-run message has its own entry (steering.record_steer).
        raise DomainError("FORBIDDEN_SCOPE", "处理过程中的补充消息须经补充入口提交。")
    run = session.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
    if (
        not run
        or run.category_id != ctx.category_id
        or run.requester_id != ctx.actor_id
        or ctx.run_id
        or getattr(ctx, "agent_run_id", None)
        or ctx.actor_id != ctx.requester_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "只能回答本人运行中的待答问题。")
    if run.reverted_at:
        raise DomainError("CANCELLED_RUN", "运行已整次撤回，不能继续答复。")
    fingerprint = digest(answers)
    prior = session.scalar(
        select(AgentInput).where(
            AgentInput.run_id == run.id, AgentInput.idempotency_key == idempotency_key
        )
    )
    if prior:
        if prior.waiting_turn_id is None:
            raise DomainError("VERSION_CONFLICT", "旧答复缺少可核对的轮次，请读取当前问题。")
        if (prior.payload_digest != fingerprint or
                (question_sequence is not None and question_sequence != prior.waiting_turn_id)):
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "原答复编号绑定了不同回答。")
        return prior, False
    if run.state != "waiting_input":
        raise DomainError("VERSION_CONFLICT", "运行当前没有待答问题。")
    if run.error_code == "EXTERNAL_OUTCOME_UNKNOWN":
        raise DomainError("VERSION_CONFLICT", "原调用结果待核对，普通答复不能重发此调用。")
    event = answer_wait(session, run)
    if event is None or question_sequence not in (None, event.sequence):
        raise DomainError("VERSION_CONFLICT", "当前问题已结束，请读取最新进展。")
    if session.scalar(select(AgentInput.id).where(
        AgentInput.run_id == run.id, AgentInput.waiting_turn_id == event.sequence,
    )):
        raise DomainError("VERSION_CONFLICT", "当前问题已经收到答复。")
    if question_sequence is None and event.body["type"] == "needs_input":
        # Older clients omitted the sequence. Only the very first wait is unambiguous.
        earlier = select(AgentEvent.id).where(
            AgentEvent.run_id == run.id, AgentEvent.sequence < event.sequence,
            or_(AgentEvent.body["type"].astext == "needs_input",
                (AgentEvent.body["type"].astext == "run_state")
                & (AgentEvent.body["status"].astext == "waiting_input")),
        ).exists()
        if session.scalar(select(earlier)):
            raise DomainError("VERSION_CONFLICT", "请按最新问题的轮次提交答复。")
    row = AgentInput(
        id=uuid5(event.id, "answer"),
        waiting_turn_id=event.sequence,
        tenant_id=ctx.tenant_id,
        run_id=run.id,
        requester_id=ctx.requester_id,
        idempotency_key=idempotency_key,
        payload_digest=fingerprint,
        answers=answers,
    )
    session.add(row)
    session.flush()
    return row, True
