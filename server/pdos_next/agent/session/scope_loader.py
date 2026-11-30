"""Reconstruct run scope and recheck authority under the transaction."""

from contextlib import contextmanager

from sqlalchemy import or_, select

from pdos_next.agent.kernel.types import RunScope
from pdos_next.core.clock import now
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Category, Grant, Principal
from pdos_next.core.service import Context, require_access
from pdos_next.errors import DomainError

from .models import AgentRun


class ScopeLoader:
    def __init__(self, engine):
        self.engine = engine

    @contextmanager
    def transaction(self, scope, *, lock=False):
        with tenant_session(
            self.engine,
            scope.tenant_id,
            actor_id=scope.writer_id,
            requester_id=scope.requester_id,
            category_id=scope.category_id,
        ) as session:
            run = session.scalar(
                select(AgentRun).where(AgentRun.id == scope.run_id).with_for_update()
                if lock
                else select(AgentRun).where(AgentRun.id == scope.run_id)
            )
            if (
                not run
                or run.tenant_id != scope.tenant_id
                or run.requester_id != scope.requester_id
                or run.writer_id != scope.writer_id
                or run.category_id != scope.category_id
                or run.product_id != scope.product_id
                or run.proposal_id != scope.proposal_id
                or getattr(run, "project_id", None) != getattr(scope, "project_id", None)
                or run.session_id != scope.session_id
                or scope.daily_reply != (
                    (run.versions or {}).get("reply_profile") == "daily-text/v1"
                )
                or run.trigger != scope.trigger
                or run.private_context != scope.private_context
                or frozenset(run.data_categories) != scope.data_categories
                or tuple(run.customer_identities) != scope.customer_identities
            ):
                raise DomainError("FORBIDDEN_SCOPE", "运行与服务器范围不一致。")
            if (
                run.reverted_at
                or run.cancel_epoch != scope.cancel_epoch
                or run.state == "cancelled"
            ):
                raise DomainError("CANCELLED_RUN", "运行已取消；已办理动作保留。")
            self.authority(session, scope)
            # Budget admission belongs to the new model reservation below. Reading
            # committed calls/events does not spend or require an active budget.
            yield session, run

    def authority(self, session, scope):
        from pdos_next.integrations.dingtalk.guards import run_guard

        run_guard(session, session.get(AgentRun, scope.run_id))
        if scope.trigger == "automation_service":
            from pdos_next.domain.automations.service_runtime import run_binding

            run_binding(session, session.get(AgentRun, scope.run_id))
        # D757: within one page check, the checks below are proven once per distinct
        # input. Every field they read is in the key, all from the server-built RunScope
        # (never model arguments); the per-Run guards above still run on every call.
        from pdos_next.agent.enterprise_search.assistant_ledger import page_memo

        page = page_memo(session)
        if page is None:
            return self._shared_authority(session, scope)
        key = (scope.tenant_id, scope.writer_id, scope.requester_id, scope.category_id,
               scope.product_id, scope.proposal_id, getattr(scope, "project_id", None))
        outcome = page["authority"].get(key)
        if outcome is None:
            try:
                self._shared_authority(session, scope)
                outcome = page["authority"][key] = (None,)
            except DomainError as error:
                outcome = page["authority"][key] = (error,)
        if outcome[0] is not None:
            raise outcome[0]

    def _shared_authority(self, session, scope):
        for person in {scope.writer_id, scope.requester_id}:
            row = session.get(Principal, person)
            if not row or row.tenant_id != scope.tenant_id or not row.active:
                raise DomainError("FORBIDDEN_SCOPE", "运行身份失效。")
        if scope.product_id:
            require_access(
                session,
                Context(
                    scope.tenant_id,
                    scope.writer_id,
                    scope.requester_id,
                    category_id=scope.category_id,
                ),
                scope.product_id,
                write=False,
            )
        elif scope.category_id:
            category = session.get(Category, scope.category_id)
            grants = session.scalars(
                select(Grant).where(
                    Grant.category_id == scope.category_id,
                    Grant.principal_id.in_({scope.writer_id, scope.requester_id}),
                    or_(Grant.expires_at.is_(None), Grant.expires_at > now()),
                )
            ).all()
            if not category or {g.principal_id for g in grants} != {
                scope.writer_id,
                scope.requester_id,
            }:
                raise DomainError("FORBIDDEN_SCOPE", "品类运行授权失效。")
        if scope.proposal_id is not None:
            from pdos_next.domain.categories.preproject.access import proposal

            proposal(
                session,
                Context(
                    scope.tenant_id,
                    scope.writer_id,
                    scope.requester_id,
                    category_id=scope.category_id,
                ),
                scope.proposal_id,
            )
        if getattr(scope, "project_id", None) is not None:
            from pdos_next.agent.domain_bindings.project_scope import require_project

            require_project(
                session,
                Context(
                    scope.tenant_id,
                    scope.writer_id,
                    scope.requester_id,
                    category_id=scope.category_id,
                ),
                scope.project_id,
                scope.product_id,
            )

    def scope(self, *, tenant_id, requester_id, writer_id, category_id, run_id):
        with tenant_session(
            self.engine,
            tenant_id,
            actor_id=writer_id,
            requester_id=requester_id,
            category_id=category_id,
        ) as session:
            run = session.get(AgentRun, run_id)
            if not run or run.requester_id != requester_id or run.writer_id != writer_id:
                raise DomainError("FORBIDDEN_SCOPE", "运行不可用。")
            if run.reverted_at:
                raise DomainError("CANCELLED_RUN", "整次运行已撤回；不能恢复执行。")
            from pdos_next.agent.domain_bindings.execution import run_artifact_ids

            scope = RunScope(
                tenant_id,
                requester_id,
                writer_id,
                run.session_id,
                run.id,
                run.category_id,
                run.product_id,
                run.proposal_id,
                run.cancel_epoch,
                run.private_context,
                frozenset(run.data_categories),
                tuple(run.customer_identities),
                artifact_ids=run_artifact_ids(run),
                daily_reply=(run.versions or {}).get("reply_profile") == "daily-text/v1",
                trigger=run.trigger,
                project_id=getattr(run, "project_id", None),
            )
            self.authority(session, scope)
            return scope

    def current(self, scope):
        with self.transaction(scope):
            pass
