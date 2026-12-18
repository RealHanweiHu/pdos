"""Claim, settle and reconcile durable tool and model calls."""

from contextlib import contextmanager
from threading import Lock
from uuid import UUID
from weakref import WeakKeyDictionary

from sqlalchemy import create_engine, select, text
from sqlalchemy.pool import NullPool

from pdos_next.core.database import tenant_session
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .models import AgentToolCall, ValidationBudget
from .scope_loader import ScopeLoader

_LOCK_ENGINES = WeakKeyDictionary()
_LOCK_ENGINES_GUARD = Lock()


def _lock_engine(engine):
    """Connections for session advisory locks, outside the business pool (P185).

    A composition lock is held for a whole fan-out or extraction. On a pooled
    connection it took one of the worker's few slots for minutes, and every child read
    then competed for the rest.
    """
    with _LOCK_ENGINES_GUARD:
        found = _LOCK_ENGINES.get(engine)
        if found is None:
            found = _LOCK_ENGINES[engine] = create_engine(
                engine.url, poolclass=NullPool, isolation_level="AUTOCOMMIT",
                hide_parameters=True,
            )
        return found


@contextmanager
def _composition_slot(engine):
    # P288: parallel tools, child runs and nested reads each take their own
    # session lock. Bound those sessions separately from leases and business SQL.
    slots = getattr(engine, "_pdos_composition_slots", None)
    if slots is None:
        yield
        return
    # Do not wait indefinitely while holding an outer composition lock.
    if not slots.acquire(timeout=engine.pool.timeout()):
        raise DomainError("DATABASE_BUSY", "并发读取繁忙，请稍后重试。", 503)
    try:
        yield
    finally:
        slots.release()


class CallLedger(ScopeLoader):
    @contextmanager
    def composition_lock(self, scope, call_key, *, wait=False):
        """Fence the resumable read orchestrator across processes, without a long transaction."""
        key = int(
            digest(["research-composition", scope.tenant_id, scope.run_id, call_key])[:16], 16
        )
        if key >= 2**63:
            key -= 2**64
        self.current(scope)
        with _composition_slot(self.engine), _lock_engine(self.engine).connect() as connection:
            if wait:
                connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
            elif not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
                raise RuntimeError("Research composition is already advancing in another process")
            try:
                yield
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})

    def release_call(
        self, scope, call_id, *, error, unknown=False, usage=0, request_id=None, cost_usage=None
    ):
        # This narrowly scoped DB function works after ACL revocation. It returns
        # no source/result data and only frees an existing technical reservation.
        with tenant_session(
            self.engine,
            scope.tenant_id,
            actor_id=scope.writer_id,
            requester_id=scope.requester_id,
            category_id=scope.category_id,
        ) as session:
            if cost_usage is not None:
                session.execute(
                    text("SELECT kernel_record_cost(:run,:call,:inp,:outp,:cost)"),
                    {
                        "run": scope.run_id,
                        "call": call_id,
                        "inp": cost_usage.input_tokens,
                        "outp": cost_usage.output_tokens,
                        "cost": cost_usage.micro_usd,
                    },
                )
            return session.scalar(
                text("SELECT kernel_release_call(:run,:call,:reason,:unknown,:usage,:request_id)"),
                {
                    "run": scope.run_id,
                    "call": call_id,
                    "reason": error,
                    "unknown": unknown,
                    "usage": usage,
                    "request_id": request_id,
                },
            )

    def claim(
        self,
        scope,
        call_key,
        tool,
        payload,
        *,
        reservation=0,
        cost_lease=None,
        execution_binding=None,
        resume_started=False,
        budget_policy="enforced",
    ):
        try:
            call_id, saved = self._claim(
                scope,
                call_key,
                tool,
                payload,
                reservation=reservation,
                cost_lease=cost_lease,
                execution_binding=execution_binding,
                resume_started=resume_started,
                budget_policy=budget_policy,
            )
            if saved is not None and tool != "model":
                from pdos_next.ops.tracing import span

                with span("pdos.tool.call", {
                    "pdos.span.kind": "tool_call",
                    "pdos.run_id": str(scope.run_id),
                    "pdos.call_id": str(call_id),
                    "pdos.isolation": scope.isolation,
                    "pdos.tool": tool,
                    "pdos.replayed": True,
                    "pdos.outcome": "completed",
                }):
                    pass
            return call_id, saved
        except DomainError as error:
            if error.code == "EXTERNAL_OUTCOME_UNKNOWN" and error.detail.get("call_id"):
                from uuid import UUID

                self.release_call(
                    scope,
                    UUID(error.detail["call_id"]),
                    unknown=True,
                    error="EXTERNAL_OUTCOME_UNKNOWN",
                )
            raise

    def _claim(
        self,
        scope,
        call_key,
        tool,
        payload,
        *,
        reservation=0,
        cost_lease=None,
        execution_binding=None,
        resume_started=False,
        budget_policy="enforced",
    ):
        fingerprint = digest([tool, payload])
        binding = execution_binding or {"kind": "unbound"}
        resumable_read = (
            tool in {"research.fanout", "mcp.tools.list", "mcp.read", "evidence.extract",
                     "assistant.search", "assistant.extract", "assistant.citations.read",
                     "assistant.materials.read", "assistant.compare",
                     "workspace.search", "workspace.inspect"}
            and binding.get("kind") == "read"
            and binding.get("read_kind") == "ordinary/v1"
            and binding.get("isolation") == "main"
            and reservation == 0
            and cost_lease is None
        )
        resumable_mcp = (
            binding.get("kind") == "unbound"
            and binding.get("dispatch") == "mcp-read/v1"
            and binding.get("isolation") == "mcp"
            and scope.isolation == "mcp"
            and tool.startswith("mcp.")
            and reservation == 0
            and cost_lease is None
        )
        resumable_result = (
            tool == "result.read" and binding.get("kind") == "read"
            and binding.get("read_kind") == "ordinary/v1"
            and binding.get("isolation") == scope.isolation
            and reservation == 0 and cost_lease is None
        )
        if resume_started and not (resumable_read or resumable_mcp or resumable_result):
            raise DomainError("FORBIDDEN_SCOPE", "只有已绑定的只读编排可接续原调用。")
        if binding.get("kind") == "domain_t0":
            raise DomainError("FORBIDDEN_SCOPE", "T0 调用须在领域事务内领取。")
        with self.transaction(scope, lock=True) as (session, run):
            unlimited = budget_policy == "development_unlimited"
            if budget_policy not in {"enforced", "development_unlimited"} or (
                unlimited and (tool != "model" or cost_lease is None
                               or cost_lease[3].get("provider") != "minimax")
            ):
                raise DomainError(
                    "FORBIDDEN_SCOPE", "开发期限额策略缺少实际 MiniMax 费用绑定。", 403
                )
            if unlimited:
                from pdos_next.agent.governance.development_budget import (
                    require_local_test_database,
                )

                require_local_test_database(session)
            if resume_started and resumable_mcp:
                try:
                    parent = session.get(AgentToolCall, UUID(binding["parent_read_call_id"]))
                    if (
                        not parent
                        or parent.run_id != run.id
                        or parent.tenant_id != run.tenant_id
                        or parent.tool != "mcp.read"
                        or parent.state not in {"started", "completed"}
                        or parent.execution_binding.get("kind") != "read"
                        or parent.execution_binding.get("isolation") != "main"
                    ):
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise DomainError("FORBIDDEN_SCOPE", "MCP 接续缺少实际主图读取。") from None
            call = session.scalar(
                select(AgentToolCall)
                .where(AgentToolCall.run_id == run.id, AgentToolCall.call_key == call_key)
                .with_for_update()
            )
            if call:
                if (
                    call.tool != tool
                    or call.input_digest != fingerprint
                    or call.execution_binding != binding
                ):
                    raise DomainError("DUPLICATE_INTENT_CONFLICT", "原调用绑定了不同载荷。")
                if call.state == "completed":
                    if binding.get("kind") == "read" and (
                        call.error_code is not None
                        or call.receipt_id is not None
                        or not isinstance(call.result, dict)
                    ):
                        raise DomainError(
                            "SOURCE_UNAVAILABLE",
                            "原读取没有成功完成的可信结果。",
                            detail={"reason": "read_call_invalid"},
                        )
                    return call.id, call.result
                if resume_started and call.state == "started" and call.error_code is None:
                    # Only the orchestrator resumes. Its child model/network calls retain
                    # their original completed/unknown rules and cannot be blindly reissued.
                    return call.id, None
                raise DomainError(
                    "EXTERNAL_OUTCOME_UNKNOWN",
                    "原调用须按回执对账，不能盲目重发。",
                    detail={"call_id": str(call.id)},
                )
            if reservation < 0 or not unlimited and (
                run.held_tokens + run.used_tokens + reservation > run.token_limit
            ):
                raise DomainError("RUN_BUDGET_EXHAUSTED", "本次运行的 token 额度已用完。")
            if run.trigger in {"automation_manual", "automation_service"}:
                from pdos_next.domain.automations.runtime import reserve

                reserve(session, run, reservation=reservation, cost_lease=cost_lease)
            call = AgentToolCall(
                tenant_id=scope.tenant_id,
                run_id=run.id,
                call_key=call_key,
                tool=tool,
                input_digest=fingerprint,
                execution_binding=binding,
                reserved_tokens=reservation,
            )
            if cost_lease is not None:
                budget = session.scalar(
                    select(ValidationBudget)
                    .where(ValidationBudget.id == run.validation_budget_id)
                    .with_for_update()
                )
                if not budget or budget.requester_id != run.requester_id:
                    raise DomainError("PERSONAL_BUDGET_MISSING", "你还没有可用的个人模型预算。")
                if not budget.active:
                    raise DomainError(
                        "SOURCE_UNAVAILABLE",
                        "该运行的预算已停用。请核对活动预算后以新请求开始工作；"
                        "已发生用量保留在原预算。",
                        detail={"reason_key": "budget_inactive"},
                    )
                cost, inp, outp, pricing = cost_lease
                if not unlimited and (
                    budget.calls + 1 > budget.call_limit
                    or budget.held_micro_usd + budget.spent_micro_usd + cost
                    > budget.limit_micro_usd
                    or budget.held_input_tokens + budget.used_input_tokens + inp
                    > budget.input_token_limit
                    or budget.held_output_tokens + budget.used_output_tokens + outp
                    > budget.output_token_limit
                ):
                    raise DomainError("PERSONAL_BUDGET_EXHAUSTED",
                                      "你的个人模型预算（费用、调用次数或 token）已用完。")
                if unlimited:
                    budget.development_unlimited = True
                budget.calls += 1
                budget.held_micro_usd += cost
                budget.held_input_tokens += inp
                budget.held_output_tokens += outp
                call.cost_pricing = {**pricing, **({"budget_policy": budget_policy}
                                                 if unlimited else {})}
                call.cost_state = "reserved"
                call.cost_reserved_micro_usd = cost
                call.input_token_reservation = inp
                call.output_token_reservation = outp
            session.add(call)
            run.held_tokens += reservation
            session.flush()
            return call.id, None

    def settle(
        self,
        scope,
        call_id,
        *,
        result=None,
        usage=0,
        unknown=False,
        error=None,
        receipt_id=None,
        request_id=None,
        cost_usage=None,
    ):
        with self.transaction(scope, lock=True) as (session, run):
            call = session.scalar(
                select(AgentToolCall)
                .where(AgentToolCall.id == call_id, AgentToolCall.run_id == run.id)
                .with_for_update()
            )
            if not call:
                raise DomainError("FORBIDDEN_SCOPE", "原调用不存在于当前运行。")
            if call.execution_binding.get("kind") == "domain_t0":
                raise DomainError("FORBIDDEN_SCOPE", "T0 完成须与领域回执处于同一事务。")
            if call.state in {"completed", "failed", "reconciled"}:
                return
            if usage < 0:
                raise DomainError("VALIDATION_FAILED", "用量须非负。")
            if unknown:
                # Release the active slot immediately; retain a bounded estimate for accounting.
                usage = max(usage, call.reserved_tokens)
            run.held_tokens -= call.reserved_tokens
            run.used_tokens += usage
            call.charged_tokens, call.reserved_tokens = usage, 0
            call.result, call.receipt_id, call.error_code = result, receipt_id, error
            call.provider_request_id = request_id
            call.state = "unknown" if unknown else "failed" if error else "completed"
            if cost_usage is not None:
                call.cost_state = "actual"
                call.cost_charged_micro_usd = cost_usage.micro_usd
                call.actual_input_tokens = cost_usage.input_tokens
                call.actual_output_tokens = cost_usage.output_tokens
            traced_tool = call.tool if call.tool != "model" else None
            traced_state = call.state
            traced_error = call.error_code
            traced_tokens = call.charged_tokens
        if traced_tool is not None:
            from pdos_next.ops.tracing import span

            with span("pdos.tool.call", {
                "pdos.span.kind": "tool_call",
                "pdos.run_id": str(scope.run_id),
                "pdos.call_id": str(call_id),
                "pdos.isolation": scope.isolation,
                "pdos.tool": traced_tool,
                "pdos.replayed": False,
                "pdos.outcome": traced_state,
                "pdos.tokens.charged": traced_tokens,
                "pdos.unknown_outcome": unknown,
            }) as active:
                if traced_state in {"failed", "unknown"}:
                    active.set_error(
                        traced_error or traced_state,
                        unknown_outcome=unknown,
                    )

    def reconcile(self, scope, call_id, *, receipt_lookup, final=False):
        with self.transaction(scope, lock=True) as (session, run):
            call = session.scalar(
                select(AgentToolCall)
                .where(AgentToolCall.id == call_id, AgentToolCall.run_id == run.id)
                .with_for_update()
            )
            if not call or call.state not in {"started", "unknown"}:
                return {"state": call.state if call else "unavailable"}
            if call.execution_binding.get("kind") == "domain_t0":
                raise DomainError("VERSION_CONFLICT", "T0 恢复须由共同领域事务核对。")
            receipt = receipt_lookup(session, scope, call.call_key)
            if receipt:
                if (
                    getattr(receipt, "agent_run_id", None) != scope.run_id
                    or receipt.actor_id != scope.writer_id
                    or receipt.requester_id != scope.requester_id
                    or receipt.operation != call.tool
                    or call.tool == "model"
                ):
                    raise DomainError("FORBIDDEN_SCOPE", "对账回执不属于当前 Agent 运行。")
                call.receipt_id, call.result, call.state = receipt.id, receipt.result, "completed"
            else:
                if call.state == "started":
                    # A lost Worker has no proof that the request was unsent or free.
                    # Flush unknown in this transaction to consume the estimate
                    # before final closure, without refunding it on recovery.
                    run.held_tokens -= call.reserved_tokens
                    run.used_tokens += call.reserved_tokens
                    call.charged_tokens += call.reserved_tokens
                    call.reserved_tokens, call.state = 0, "unknown"
                    call.error_code = "EXTERNAL_OUTCOME_UNKNOWN"
                    session.flush()
                if final:
                    call.state, call.error_code = "failed", "EXTERNAL_OUTCOME_UNKNOWN"
                else:
                    return {"state": "needs_reconciliation", "call_id": str(call.id)}
            run.held_tokens -= call.reserved_tokens
            call.reserved_tokens = 0
            return {
                "state": call.state,
                "receipt_id": str(call.receipt_id) if call.receipt_id else None,
                "may_retry_with_new_request": call.state == "failed",
            }
