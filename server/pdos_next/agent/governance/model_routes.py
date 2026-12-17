"""ModelBindings for the worker and HTTP host."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import select, text

from pdos_next.agent.kernel.context_budget import OUTPUT_BUDGET, output_budget
from pdos_next.agent.model_configuration.persistence import (
    SessionConfigurationStore,
    evaluated_version,
)
from pdos_next.agent.model_configuration.ports import SecretMaterial
from pdos_next.agent.model_configuration.service import current_secret, secret_digest
from pdos_next.agent.session.model_binding import model_facts, separate_model, task_routing
from pdos_next.agent.session.models import AgentRun, ValidationBudget
from pdos_next.core.category_scope import active_xiaopai_id
from pdos_next.core.clock import now
from pdos_next.core.contracts import SourceRead
from pdos_next.core.models import Artifact, Category, Grant, Product
from pdos_next.core.service import require_access, source_for
from pdos_next.errors import DomainError


class ModelBindings:
    def memory_query_embedding(self, assistant_adapter):
        """memory.search's own query port (P85 第 3 项, D300).

        Wired whenever the trusted host can bind an independent embedding
        connection, so selecting “本人会话记录” is enough to use episode vectors.
        Unlike assistant.search (whose production default stays keyword-only),
        nothing goes out unless an active profile selects that category, the
        owner has vectors in it, and P26 permits the Run's carried categories.
        """
        from pdos_next.agent.enterprise_search.embedding_composition import configured_ports
        from pdos_next.agent.enterprise_search.embedding_query import QueryEmbedding, QueryPorts
        from pdos_next.agent.memory.tool import MEMORY_SNAPSHOT
        from pdos_next.agent.memory.vectors import select_profile

        backend = self.ports.memory_embedding or configured_ports(self.ports, provider_io=True)
        if backend.secrets is None or backend.client is None:
            return None
        return QueryEmbedding(
            self.store, QueryPorts(backend, select_profile, run_selector=True),
            source_guard=assistant_adapter.guard, snapshot=MEMORY_SNAPSHOT,
        )

    def enterprise_query_embedding(self, assistant_adapter):
        """assistant.search's default query port (P224).

        Wired whenever the trusted host can bind an independent embedding
        connection. Nothing goes out unless an administrator explicitly enabled
        an enterprise EmbeddingProfile via T1 confirmation and P26 permits the
        Run's carried categories; otherwise retrieval stays keyword-only.
        """
        from pdos_next.agent.enterprise_search.embedding_composition import configured_ports
        from pdos_next.agent.enterprise_search.embedding_profiles import select_enterprise_profile
        from pdos_next.agent.enterprise_search.embedding_query import QueryEmbedding, QueryPorts

        backend = configured_ports(self.ports, provider_io=True)
        if backend.secrets is None or backend.client is None:
            return None
        return QueryEmbedding(
            self.store,
            QueryPorts(backend, select_enterprise_profile, run_selector=True),
            source_guard=assistant_adapter.guard,
        )

    def route(self, session, scope):
        # Lock the actual head without giving an Agent identity configuration write access.
        revision = session.scalar(
            text("SELECT kernel_model_configuration_lock(:tenant)"), {"tenant": scope.tenant_id}
        )
        # D51 停 LLM: keep the registered reason (public code stays SOURCE_UNAVAILABLE) so
        # the failed run tells its requester to ask the administrator, not to retry later.
        if revision is None:
            raise DomainError("MODEL_NOT_CONFIGURED", "租户还没有配置可用的模型。")
        version = SessionConfigurationStore(session).current(scope.tenant_id)
        if version is None:
            raise DomainError("MODEL_NOT_CONFIGURED", "租户还没有配置可用的模型。")
        if not version.enabled:
            raise DomainError("MODEL_DISABLED", "租户当前的模型已停用。")
        run = session.get(AgentRun, scope.run_id) if getattr(scope, "run_id", None) else None
        versions = run.versions if run is not None and run.tenant_id == scope.tenant_id else {}
        isolation = getattr(scope, "isolation", "main")
        decision = task_routing(versions)
        choice = child = None
        if decision is not None:
            if decision.baseline_digest != version.binding_digest:
                raise DomainError("VERSION_CONFLICT", "运行创建后租户默认模型配置已变化。")
            if "main" in decision.registrations or isolation in decision.registrations:
                from .task_routing import resolve_choices

                if self.ports.routing_configuration is None:
                    raise DomainError("VERSION_CONFLICT", "本次运行的模型路由登记不可用。")
                main, child = resolve_choices(
                    self.ports.routing_configuration(), scope.tenant_id, version,
                    decision, isolation,
                )
                choice = child or main
        elif separate_model(versions, isolation):
            baseline = versions.get("main_configuration_digest", version.binding_digest)
            if baseline != version.binding_digest:
                raise DomainError("VERSION_CONFLICT", "父运行绑定的租户模型配置已变化。")
            if self.ports.subtask_model_for:
                choice = child = self.ports.subtask_model_for(scope, version.binding_digest)
        if choice is not None:
            version = evaluated_version(session, scope.tenant_id, choice)
            if version is None:
                raise DomainError("VERSION_CONFLICT", "候选模型与登记的评测版本不一致。")
        secret = current_secret(
            self.ports.secrets, scope.tenant_id, version.metadata.protocol, version.metadata)
        # P286: a platform version pins no secret version; the current key must be available.
        if (
            secret is None
            or not secret.available
            or (
                not getattr(version, "platform", False)
                and secret_digest(secret) != secret_digest(version.secret)
            )
        ):
            raise DomainError("SOURCE_UNAVAILABLE", "模型凭据绑定尚未配置或已经变更。")
        try:
            material = self.ports.secrets.resolve(secret)
        except Exception:
            raise DomainError("SOURCE_UNAVAILABLE", "模型凭据暂不可用。") from None
        if not isinstance(material, SecretMaterial) or material.binding != secret:
            raise DomainError("SOURCE_UNAVAILABLE", "模型凭据与当前登记不一致。")
        latest = current_secret(
            self.ports.secrets, scope.tenant_id, version.metadata.protocol, version.metadata)
        if secret_digest(latest) != secret_digest(secret):
            raise DomainError("VERSION_CONFLICT", "模型凭据已轮换。")
        route = version.metadata.route(material.credential, version.metadata.model_version)
        if child is not None:
            route = replace(route, evaluated_contract=(
                child.prompt_digest, child.tool_definitions_digest, child.output_schema_digest,
            ))
        if self.ports.output_limit_for is not None:
            route = replace(route, max_output_tokens=self.ports.output_limit_for(scope, route))
        capped = replace(route, max_output_tokens=min(route.max_output_tokens,
                                                      output_budget(route)))
        if self.ports.development_budget_for is not None and (
            self.ports.development_budget_for(scope, capped)
        ):
            from .development_budget import require_local_test_database

            require_local_test_database(session)
            route = replace(route, budget_policy="development_unlimited")
            capped = replace(capped, budget_policy=route.budget_policy)
        route = replace(route, configuration_digest=version.binding_digest)
        capped = replace(capped, configuration_digest=version.binding_digest)
        # Resume an older request only if its full persisted route still matches: the
        # uncapped route from before D252, or the 16k cap from before P140. New runs and
        # any changed configuration always use the current budget.
        earlier = [item for item in (
            route,
            replace(capped, max_output_tokens=min(route.max_output_tokens, OUTPUT_BUDGET)),
        ) if item.max_output_tokens != capped.max_output_tokens]
        run_id = getattr(scope, "run_id", None)
        if run_id is not None and earlier:
            persisted = model_facts(versions, isolation).get("model_route_digest")
            for item in earlier:
                if persisted == item.digest:
                    return item
        return capped

    def route_for(self, scope):
        with self.commands.transaction(scope) as session:
            self.store.authority(session, scope)
            return self.route(session, scope)

    def provider_for(self, scope, route):
        if self.ports.provider_for is None:
            raise DomainError("SOURCE_UNAVAILABLE", "模型服务商的签约身份尚未绑定。")
        return self.ports.provider_for(scope, route)

    @staticmethod
    def writer_for(session, ctx):
        writer = active_xiaopai_id(session, ctx.tenant_id, lock=True)
        if writer is None:
            raise DomainError("SOURCE_UNAVAILABLE", "租户须登记唯一的小 Pai 执行身份。")
        return writer

    def binding_for(self, session, ctx, data):
        writer = self.writer_for(session, ctx)
        private, identities, refs = False, (), []
        proposal_facts, outbound_context = None, None
        if ctx.category_id is not None:
            require_access(session, ctx, data.product_id, lock=True)
            writer_grant = session.scalar(
                select(Grant)
                .where(Grant.category_id == ctx.category_id, Grant.principal_id == writer)
                .execution_options(populate_existing=True)
                .with_for_update(read=True)
            )
            if writer_grant is None or (
                writer_grant.expires_at is not None and writer_grant.expires_at <= now()
            ):
                raise DomainError(
                    "FORBIDDEN_SCOPE",
                    "小Pai当前没有该品类的读取授权，品类负责人可在品类页授权。",
                    403,
                )
            category = session.scalar(
                select(Category)
                .where(Category.id == ctx.category_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if category is None:
                raise DomainError("FORBIDDEN_SCOPE", "运行品类不在当前范围。", 403)
            if data.product_id is not None:
                product = session.scalar(
                    select(Product)
                    .where(Product.id == data.product_id)
                    .execution_options(populate_existing=True)
                    .with_for_update()
                )
                private = product.visibility != "category"
            if getattr(data, "project_id", None) is not None:
                from pdos_next.agent.domain_bindings.project_scope import require_project

                actual_project = require_project(
                    session, ctx, data.project_id, data.product_id, lock=True
                )
                private = private or actual_project.visibility != "category"
        elif (
            data.product_id is not None
            or data.proposal_id is not None
            or getattr(data, "project_id", None) is not None
        ):
            raise DomainError("FORBIDDEN_SCOPE", "个人入口不能绑定业务对象。", 403)
        # P91: a personal Run pins only sources its Human requester can read now,
        # each resolved and rechecked in that source's own category.
        from pdos_next.agent.session.personal_sources import category_context, resolve
        if data.proposal_id is not None:
            from pdos_next.agent.domain_bindings.proposal_context import binding, collect
            from pdos_next.domain.categories.preproject.access import proposal
            from pdos_next.domain.categories.preproject.views import read

            actual = proposal(session, ctx, data.proposal_id, lock=True)
            proposal_facts = collect(session, ctx, actual, read(session, ctx, actual.id))
            outbound_context = binding(ctx, actual, proposal_facts)
            private = private or proposal_facts.private_context
            identities = proposal_facts.customer_identities
            refs.extend(session.get(Artifact, UUID(ref["artifact_id"]))
                        for ref in proposal_facts.read_sources)
        for ref in data.sources:
            refs.append(
                source_for(session, ctx, data.product_id, ref.artifact_id, ref.expected_revision)
                if ctx.category_id is not None
                else resolve(session, ctx, ref.artifact_id, ref.expected_revision)
            )
        reads = {}
        for artifact in refs:
            from pdos_next.domain.categories.preproject.claim_access import source_privacy

            scoped = ctx if ctx.category_id is not None else category_context(ctx, artifact)
            source_for(session, scoped, artifact.product_id, artifact.id, artifact.revision)
            private = private or source_privacy(
                session, scoped, SimpleNamespace(source_kind="artifact", artifact_id=artifact.id)
            ) != "shared"
            reads[artifact.id] = {
                **SourceRead(
                    artifact_id=artifact.id, expected_revision=artifact.revision
                ).model_dump(mode="json"),
                "product_id": str(artifact.product_id) if artifact.product_id is not None else None,
            }
        reads = [reads[k] for k in sorted(reads, key=str)]
        budgets = list(
            session.scalars(
                select(ValidationBudget)
                .where(
                    ValidationBudget.requester_id == ctx.requester_id,
                    ValidationBudget.active.is_(True),
                )
                .order_by(ValidationBudget.created_at.desc(), ValidationBudget.id)
                .limit(1)
            )
        )
        categories = {"customer" if identities else "internal"}
        if proposal_facts:
            categories.update(proposal_facts.data_categories)
        if any(artifact.original_id is not None for artifact in refs):
            # Registered bytes have original provenance regardless of a free-text label.
            categories.add("customer_original")
        return SimpleNamespace(
            private_context=private,
            data_categories=tuple(sorted(categories)),
            customer_identities=identities,
            read_sources=reads,
            outbound_context=outbound_context,
            validation_budget_id=budgets[0].id if budgets else None,
            token_limit=(
                min(2_147_483_647, budgets[0].input_token_limit + budgets[0].output_token_limit)
                if budgets else 100000
            ),
        )
