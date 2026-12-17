import asyncio
import re
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from pdos_next.core.contracts import Command, OriginalScanInput, ProductInput, UploadInput
from pdos_next.core.database import category_transaction, configured_engines, tenant_session
from pdos_next.core.models import (
    Artifact,
    BudgetReservation,
    Claim,
    Grant,
    Principal,
    Product,
    Receipt,
    RequestKey,
    Run,
    UploadAttempt,
    UploadedOriginal,
    WorkRequest,
    now,
)
from pdos_next.core.service import (
    Context,
    append_receipt,
    digest,
    execute,
    preview_command,
    preview_confirmation,
    receipt_view,
    require_access,
)
from pdos_next.domain.builds.configurations.price_import import (
    PriceImportRequest,
    QuoteCompareRequest,
)
from pdos_next.domain.builds.configurations.schemas import BomImportRequest
from pdos_next.domain.builds.professional_authority.schemas import GrantListing
from pdos_next.domain.builds.start.schemas import BuildAssessmentPayload
from pdos_next.domain.categories.products.definitions import list_definitions
from pdos_next.domain.manufacturing.cost_execution.schemas import CostCaptureInput
from pdos_next.domain.manufacturing.supply_execution.schemas import SupplyCaptureInput
from pdos_next.domain.verification.results.schemas import CaptureInput
from pdos_next.errors import DomainError
from pdos_next.originals.access import object_reference, original_view, require_original, upload
from pdos_next.originals.object_storage import StorageFailure

# D371: background refreshes that check the session without counting as activity, like
# the live stream's re-checks (D74/D214). The 30-second fallback when the stream is down.
PASSIVE_PATHS = frozenset({"/v1/personal/notifications/changes"})
_FIELD_PART = re.compile(r"[a-z_][a-z0-9_]{0,63}")


def invalid_fields(exc) -> list[str]:
    """Dotted paths of the fields a validation error names; values are never echoed."""
    try:
        errors = exc.errors()
    except Exception:
        return []
    fields: list[str] = []
    for error in errors:
        parts = list(error.get("loc") or ())
        if parts and parts[0] in {"body", "query", "path", "header"}:
            parts = parts[1:]
        kept = [
            str(part)
            for part in parts
            if isinstance(part, int) or (isinstance(part, str) and _FIELD_PART.fullmatch(part))
        ]
        path = ".".join(kept)
        if path and path not in fields:
            fields.append(path)
    return fields[:8]


def create_app(
    engine=None,
    auth_engine=None,
    *,
    provider=None,
    synthetic_mode=False,
    object_store=None,
    workflow_enabled=None,
    security_runtime=None,
    security_runtime_factory=None,
    lifecycle_policy=None,
    lifecycle_enabled=False,
    professional_synthetic_scope=None,
    professional_synthetic_profiles=None,
    operational_synthetic_profile=None,
    operational_synthetic_profiles=None,
    test_resource_synthetic_profile=None,
    test_resource_synthetic_profiles=None,
    quality_synthetic_profile=None,
    quality_synthetic_profiles=None,
    quality_followup_synthetic_profile=None,
    quality_followup_synthetic_profiles=None,
    capa_facts_synthetic_profile=None,
    capa_facts_synthetic_profiles=None,
    capa_fact_material_owner=None,
    agent_runtime_ports=None,
    agent_api_ports=None,
    embedding_ports=None,
    dingtalk_runtime=None,
):
    # Host startup choices are explicit; reject ambiguous choices before touching
    # any engine, issuer registry or other integration configuration.
    for name, single, profiles in (
        ("professional", professional_synthetic_scope, professional_synthetic_profiles),
        ("operational", operational_synthetic_profile, operational_synthetic_profiles),
        ("test_resource", test_resource_synthetic_profile, test_resource_synthetic_profiles),
        ("quality", quality_synthetic_profile, quality_synthetic_profiles),
        (
            "quality_followup",
            quality_followup_synthetic_profile,
            quality_followup_synthetic_profiles,
        ),
        ("capa_facts", capa_facts_synthetic_profile, capa_facts_synthetic_profiles),
    ):
        if single is not None and profiles is not None:
            raise ValueError(f"Use one explicit {name} host configuration")
        if profiles is not None and (
            type(profiles) is not list
            or not profiles
            or any(not isinstance(profile, dict) for profile in profiles)
        ):
            raise ValueError(f"Use a nonempty {name} host profile list of mappings")
    if capa_fact_material_owner is not None and (
        capa_facts_synthetic_profile is not None or capa_facts_synthetic_profiles is not None
    ):
        raise ValueError("Use one explicit fact host configuration")
    if engine is None:
        engine, auth_engine = configured_engines()
    if object_store is not None:
        from pdos_next.domain.verification.results.service import configure_store

        configure_store(engine, object_store)
        from pdos_next.domain.change.execution.service import (
            configure_store as configure_change_store,
        )
        from pdos_next.domain.quality.execution.service import configure_result_bridge
        from pdos_next.domain.quality.result_bridge import (
            fixed_failure_result,
            fixed_failure_scope,
            read_failure_batch,
            recheck_fixed_failure_result,
        )

        configure_change_store(engine, object_store)
        configure_result_bridge(
            engine,
            fixed_failure_result,
            refresh=recheck_fixed_failure_result,
            scope=fixed_failure_scope,
            read_batch=read_failure_batch,
        )
        from pdos_next.originals.lifecycle.worker import configure_lifecycle

        configure_lifecycle(
            engine, object_store, policy=lifecycle_policy, allow_local_profile=lifecycle_enabled
        )
    if security_runtime is not None:
        from pdos_next.originals.security import configure

        configure(engine, security_runtime)
    if workflow_enabled is None:
        workflow_enabled = not synthetic_mode
    if provider is not None and not synthetic_mode:
        raise RuntimeError(
            "Only synthetic providers may be injected into the API; "
            "production models must use the Temporal worker's trusted host ports"
        )
    if synthetic_mode:
        from pdos_next.core.safety import verify_test_target

        verify_test_target(engine)
    if professional_synthetic_scope is not None:
        from pdos_next.core.safety import verify_test_target
        from pdos_next.domain.builds.professional_authority.service import configure_local_synthetic

        verify_test_target(engine)
        if set(professional_synthetic_scope) != {"tenant_id", "product_id"}:
            raise ValueError("Local professional profile needs an exact server-owned scope")
        configure_local_synthetic(
            engine,
            tenant_id=UUID(str(professional_synthetic_scope["tenant_id"])),
            product_id=UUID(str(professional_synthetic_scope["product_id"])),
            enabled=True,
        )
    if professional_synthetic_profiles is not None:
        from pdos_next.core.safety import verify_test_target
        from pdos_next.domain.builds.professional_authority.service import (
            configure_local_synthetic_profiles,
        )

        verify_test_target(engine)
        configure_local_synthetic_profiles(engine, professional_synthetic_profiles, enabled=True)

    if operational_synthetic_profile is not None:
        from pdos_next.bootstrap.operational import configure_local_profile

        configure_local_profile(engine, operational_synthetic_profile)
    elif operational_synthetic_profiles is not None:
        from pdos_next.bootstrap.operational import configure_local_profiles

        configure_local_profiles(engine, operational_synthetic_profiles)

    if test_resource_synthetic_profile is not None:
        from pdos_next.bootstrap.test_resources import configure_local_profile

        configure_local_profile(engine, test_resource_synthetic_profile)
    elif test_resource_synthetic_profiles is not None:
        from pdos_next.bootstrap.test_resources import configure_local_profiles

        configure_local_profiles(engine, test_resource_synthetic_profiles)

    if not hasattr(engine, "_pdos_test_resource_issuers") and not hasattr(
        engine, "_pdos_test_resource_issuer_epochs"
    ):
        engine._pdos_test_resource_issuers = {}
        engine._pdos_test_resource_issuer_epochs = {}

    if quality_synthetic_profile is not None:
        from pdos_next.bootstrap.quality import configure_local_profile

        configure_local_profile(engine, quality_synthetic_profile)
    elif quality_synthetic_profiles is not None:
        from pdos_next.bootstrap.quality import configure_local_profiles

        configure_local_profiles(engine, quality_synthetic_profiles)

    from pdos_next.domain.manufacturing.baseline.service import configure as configure_manufacturing

    configure_manufacturing(engine)
    from pdos_next.domain.manufacturing.baseline.publication_service import (
        configure as configure_manufacturing_publication,
    )

    configure_manufacturing_publication(engine)
    from pdos_next.domain.manufacturing.trials.native_service import configure as configure_pilots

    configure_pilots(engine)
    from pdos_next.domain.manufacturing.release.service import configure as configure_release

    configure_release(engine)
    from pdos_next.domain.manufacturing.external_handoff.service import (
        configure as configure_external_handoff,
    )

    configure_external_handoff(engine)
    from pdos_next.domain.manufacturing.release.exceptions.service import (
        configure as configure_release_exceptions,
    )

    configure_release_exceptions(engine)
    from pdos_next.domain.quality.followup_integration import configure_integration

    configure_integration(
        engine,
        synthetic_completion_profile=quality_followup_synthetic_profile,
        synthetic_completion_profiles=quality_followup_synthetic_profiles,
    )

    from pdos_next.domain.quality.capa.service import configure as configure_capa_candidate

    configure_capa_candidate(engine)

    from pdos_next.domain.quality.capa.fact_owner import ActualFactOwner
    from pdos_next.domain.quality.capa.fact_service import configure as configure_capa_facts

    if capa_facts_synthetic_profile is not None:
        from pdos_next.domain.quality.capa.rule_publisher import (
            configure_local_profile as configure_rule_profile,
        )

        capa_fact_material_owner = ActualFactOwner(
            publisher=configure_rule_profile(engine, capa_facts_synthetic_profile)
        )
    elif capa_facts_synthetic_profiles is not None:
        from pdos_next.domain.quality.capa.rule_publisher import (
            configure_local_profiles as configure_rule_profiles,
        )

        capa_fact_material_owner = ActualFactOwner(
            publisher=configure_rule_profiles(engine, capa_facts_synthetic_profiles)
        )
    from pdos_next.domain.quality.capa.named_rule import NamedRulePublisher

    fact_owner = capa_fact_material_owner or ActualFactOwner(publisher=NamedRulePublisher())
    from pdos_next.domain.quality.paired_followup_adapter import (
        configure as configure_paired_followup,
    )
    from pdos_next.domain.quality.paired_output_bridge import LivePairedOwner

    paired_owner = LivePairedOwner()
    if type(fact_owner) is ActualFactOwner and fact_owner.review_owner is None:
        from pdos_next.domain.change.action_fulfillment_owner import (
            ApprovedChangeActionFulfillmentOwner,
        )
        from pdos_next.domain.quality.capa.applicability_owner import (
            ActualActionFulfillmentOwner,
            ActualApplicabilityOwner,
        )
        from pdos_next.domain.quality.capa.candidate_commands import semantic_owner
        from pdos_next.domain.quality.capa.named_review_owner import ActualNamedReviewOwner

        fact_owner.review_owner = ActualNamedReviewOwner(
            fact_owner,
            candidate_semantic_owner=semantic_owner(),
            paired_owner=paired_owner,
            applicability_owner=ActualApplicabilityOwner(
                fact_owner,
                paired_owner=paired_owner,
                action_owner=ActualActionFulfillmentOwner(
                    implementation_owner=ApprovedChangeActionFulfillmentOwner(engine)
                ),
            ),
        )
    configure_capa_facts(engine, fact_owner)
    configure_paired_followup(engine, paired_owner)

    from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
    from pdos_next.agent.session.temporal_port import RuntimeTemporal, TemporalPort

    kernel_bootstrap = Bootstrap(engine, ports=agent_runtime_ports)
    kernel_temporal = RuntimeTemporal()
    from pdos_next.integrations.dingtalk.host import (
        close_runtime as close_dingtalk_runtime,
    )
    from pdos_next.integrations.dingtalk.host import (
        configure_from_host as configure_dingtalk_host,
    )

    configured_dingtalk, owns_dingtalk = configure_dingtalk_host(
        engine, runtime=dingtalk_runtime
    )

    @asynccontextmanager
    async def lifespan(_app):
        import asyncio
        import os

        if workflow_enabled and agent_api_ports is None and os.environ.get("PDOS_TEMPORAL_ADDRESS"):
            from temporalio.client import Client

            try:
                client = await asyncio.wait_for(
                    Client.connect(
                        os.environ["PDOS_TEMPORAL_ADDRESS"],
                        namespace=os.environ.get("PDOS_TEMPORAL_NAMESPACE", "default"),
                    ),
                    timeout=5,
                )
                kernel_temporal.port = TemporalPort(client, task_queue="pdos-next-domain-v1")
            except Exception:
                kernel_temporal.port = None
        if security_runtime_factory is not None:
            from pdos_next.originals.security import configure

            configure(engine, await security_runtime_factory())
        try:
            yield
        finally:
            kernel_temporal.port = None
            installed = getattr(engine, "_pdos_security_runtime", None)
            if security_runtime_factory is not None and installed:
                close = getattr(installed.scanner, "close", None)
                if close:
                    await close()
            if owns_dingtalk:
                close_dingtalk_runtime(configured_dingtalk)

    app = FastAPI(title="PDOS Next · 品类与小Pai", version="0.1.0", lifespan=lifespan)
    from pdos_next.core.public_api import install

    install(app)

    @app.exception_handler(DomainError)
    async def domain_error(_request: Request, exc: DomainError):
        return JSONResponse(status_code=exc.status, content=exc.payload())

    from pdos_next.originals.lifecycle.types import LifecycleFailure

    @app.exception_handler(LifecycleFailure)
    async def lifecycle_error(_request: Request, exc: LifecycleFailure):
        error = DomainError(exc.code, str(exc))
        return JSONResponse(status_code=error.status, content=error.payload())

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def invalid_payload(_request: Request, exc):
        # D988: name the offending fields (paths only, never the submitted values) so a
        # page can say which entry to fix instead of a bare "wrong format".
        fields = invalid_fields(exc)
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_FAILED",
                "message": "内容不符合此操作的专用格式。",
                "detail": {"reason": "INVALID_PAYLOAD", **({"fields": fields} if fields else {})},
            },
        )

    @app.exception_handler(IntegrityError)
    async def conflict(_request: Request, exc):
        state = getattr(exc.orig, "sqlstate", None)
        category, status, reason = {
            "23505": ("DUPLICATE_INTENT_CONFLICT", 409, "UNIQUE_INTENT_CONFLICT"),
            "23503": ("VERSION_CONFLICT", 409, "REFERENCE_CHANGED"),
            "23514": ("VALIDATION_FAILED", 422, "CONSTRAINT_VALIDATION_FAILED"),
        }.get(state, ("INTERNAL_ERROR", 500, "DATABASE_CONSTRAINT_UNCLASSIFIED"))
        if (
            state == "23514"
            and getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            == "category_source_reference_fence"
        ):
            category, status, reason = "SOURCE_UNAVAILABLE", 409, "SOURCE_PENDING_LIFECYCLE"
        return JSONResponse(
            status_code=status,
            content={
                "code": category,
                "message": "请求条件发生冲突，未提交此操作。",
                "detail": {"reason": reason},
            },
        )

    def authenticated(request: Request, authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise DomainError("UNAUTHENTICATED", "需要有效会话。", 401)
        from pdos_next.core.accounts.sign_in import resolve

        # Revoked, expired and idle sessions all end here (D214). A background refresh
        # checks the session without counting as the person's activity (D371).
        login = resolve(auth_engine, authorization[7:], touch=request.url.path not in PASSIVE_PATHS)
        if login is None:
            raise DomainError("UNAUTHENTICATED", "会话已失效，请重新登录。", 401)
        category_path = request.path_params.get("category_id")
        try:
            category_id = UUID(category_path) if category_path else None
        except ValueError as exc:
            raise DomainError("VALIDATION_FAILED", "品类标识无效。", 422) from exc
        ctx = Context(
            login.tenant_id, login.principal_id, login.principal_id, category_id=category_id
        )
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            if ctx.category_id is None:
                actor = s.get(Principal, ctx.actor_id)
                if not actor or not actor.active or actor.kind != "human":
                    raise DomainError("UNAUTHENTICATED", "当前会话身份不可用。", 401)
            else:
                from sqlalchemy import exists

                from pdos_next.core.models import Category

                row = s.execute(
                    select(
                        Principal.active,
                        Principal.kind,
                        exists(select(Category.id).where(Category.id == ctx.category_id)).label(
                            "has_category"
                        ),
                    ).where(Principal.id == ctx.actor_id)
                ).one_or_none()
                if not row or not row.active or row.kind != "human":
                    raise DomainError("UNAUTHENTICATED", "当前会话身份不可用。", 401)
                if not row.has_category:
                    raise DomainError("FORBIDDEN_SCOPE", "品类不在当前授权范围。", 403)
        return ctx

    auth_dependency = Depends(authenticated)
    from pdos_next.core.accounts.api import register_routes as register_accounts

    register_accounts(app, engine, auth_engine, auth_dependency)
    from pdos_next.agent.session.api import router as kernel_router

    app.include_router(
        kernel_router(
            engine,
            context_dependency=authenticated,
            ports=agent_api_ports or kernel_bootstrap.api_ports(kernel_temporal),
        )
    )
    from pdos_next.integrations.dingtalk.api import register_routes as register_dingtalk

    register_dingtalk(app, engine, auth_engine, auth_dependency, kernel_bootstrap)
    from pdos_next.domain.change.execution.api import register_routes as register_change_routes
    from pdos_next.domain.quality.execution.api import register_routes as register_quality_routes

    register_quality_routes(app, engine, auth_dependency)
    from pdos_next.domain.change.public_integration import configure as configure_change_owners

    configure_change_owners(engine)
    register_change_routes(app, engine, auth_dependency)
    from pdos_next.domain.categories.preproject.api import (
        register_routes as register_preproject_routes,
    )

    register_preproject_routes(app, engine, auth_dependency)
    from pdos_next.domain.my_work.views import register_routes as register_personal_routes

    register_personal_routes(app, engine, auth_dependency)
    from pdos_next.domain.my_work.inbox.api import register_routes as register_inbox

    register_inbox(app, engine, auth_dependency)
    from pdos_next.domain.projects.sets.api import register_routes as register_project_sets

    register_project_sets(app, engine, auth_dependency)
    from pdos_next.domain.projects.team.api import register_routes as register_project_team

    register_project_team(app, engine, auth_dependency)
    # Read-only single-project overview and manager cockpit (D37 ⑦).
    from pdos_next.domain.projects.cockpit.api import register_routes as register_cockpit

    register_cockpit(app, engine, auth_dependency)
    # P34 discussions, comments, notifications and live delivery (D37 ⑤).
    from pdos_next.domain.my_work.notifications.api import register_routes as register_notes
    from pdos_next.domain.projects.discussions.api import register_routes as register_discussions

    # @小Pai in a shared thread starts the one 小Pai workflow (D37 ⑥).
    register_discussions(
        app,
        engine,
        auth_dependency,
        agent_ports=agent_api_ports or kernel_bootstrap.api_ports(kernel_temporal),
    )
    register_notes(app, engine, auth_dependency, auth_engine)
    from pdos_next.domain.my_work.attention_api import register_routes as register_attention

    register_attention(app, engine, auth_dependency)
    from pdos_next.domain.my_work.preferences_api import register_routes as register_preferences

    register_preferences(app, engine, auth_dependency)
    # D90/P230 role cold-start guide: self-owned UI state plus fact-computed steps.
    from pdos_next.domain.my_work.getting_started_api import (
        register_routes as register_getting_started,
    )

    register_getting_started(app, engine, auth_dependency)
    # D221 tenant working calendars (administrator-maintained tenant configuration).
    from pdos_next.domain.work_calendar.api import register_routes as register_work_calendar

    register_work_calendar(app, engine, auth_dependency)
    from pdos_next.agent.enterprise_search.similar_history_api import (
        register_routes as register_similar_history,
    )

    register_similar_history(app, engine, auth_dependency)
    from pdos_next.agent.governance.management_api import (
        register_routes as register_governance_routes,
    )

    register_governance_routes(app, engine, auth_dependency)
    from pdos_next.domain.quality.followup_api import register_routes as register_followup_routes

    register_followup_routes(app, engine, auth_dependency)

    from pdos_next.domain.quality.capa.candidate_api import (
        register_routes as register_candidate_routes,
    )

    register_candidate_routes(app, engine, auth_dependency)

    from pdos_next.domain.quality.capa.fact_api import register_routes as register_fact_routes

    register_fact_routes(app, engine, auth_dependency)

    from pdos_next.domain.manufacturing.resources.api import (
        register_routes as register_resource_read_routes,
    )

    register_resource_read_routes(app, engine, auth_dependency)
    from pdos_next.domain.exports.api import register_routes as register_export_routes

    register_export_routes(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.supply_commitments.api import (
        register_routes as register_supply_commitment_routes,
    )

    register_supply_commitment_routes(app, engine, auth_dependency)
    from pdos_next.domain.engineering.interfaces.api import (
        register_routes as register_interface_routes,
    )

    register_interface_routes(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.tool_trials.api import (
        register_routes as register_tool_trial_routes,
    )

    register_tool_trial_routes(app, engine, auth_dependency)
    from pdos_next.domain.knowledge.scope_notes.api import (
        register_routes as register_scope_note_routes,
    )

    register_scope_note_routes(app, engine, auth_dependency)
    from pdos_next.domain.quality.capa_effectiveness.api import (
        register_routes as register_effectiveness_routes,
    )

    register_effectiveness_routes(app, engine, auth_dependency)
    from pdos_next.domain.delivery.certificates.api import register_routes as certificate_routes
    from pdos_next.domain.delivery.customer_acceptance.api import (
        register_routes as register_customer_acceptance_routes,
    )

    certificate_routes(app, engine, auth_dependency)
    register_customer_acceptance_routes(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.alternate_approvals.api import (
        register_routes as register_alternate_approval_routes,
    )

    register_alternate_approval_routes(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.fixture_acceptance.api import (
        register_routes as register_fixture_acceptance_routes,
    )

    register_fixture_acceptance_routes(app, engine, auth_dependency)

    from pdos_next.ops.metrics import register_metrics

    register_metrics(app, engine)

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "slice": "wave1-source-definition",
            "durable_queue_enabled": workflow_enabled,
        }

    @app.get("/v1/session")
    def session_info(ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            from pdos_next.core.accounts.management import own_account

            p = s.get(Principal, ctx.actor_id)
            return {"name": p.name, "principal_id": str(p.id), **own_account(s, ctx)}

    @app.get("/v1/categories")
    def categories(ctx: Context = auth_dependency):
        from pdos_next.core.category_capabilities import product_management_categories
        from pdos_next.core.models import Category
        from pdos_next.domain.categories.preproject.models import Proposal

        with tenant_session(
            engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id
        ) as s:
            visible = list(s.scalars(select(Category).order_by(Category.created_at)))
            if not visible:
                return []
            product_management = product_management_categories(s, ctx, [c.id for c in visible])
            category_ids = [c.id for c in visible]
            # All aggregates use the caller's RLS session and only visible roots.
            owners = dict(s.execute(select(Principal.id, Principal.name).where(
                Principal.id.in_([c.owner_id for c in visible])
            )).all())
            product_counts = dict(s.execute(select(Product.category_id, func.count()).where(
                Product.category_id.in_(category_ids)
            ).group_by(Product.category_id)).all())
            draft_counts = dict(s.execute(select(Proposal.category_id, func.count()).where(
                Proposal.category_id.in_(category_ids), Proposal.owner_id == ctx.actor_id,
                Proposal.status == "draft",
            ).group_by(Proposal.category_id)).all())
            return [
                {
                    "id": str(c.id),
                    "key": c.key,
                    "name": c.name,
                    "purpose": c.purpose,
                    "revision": c.revision,
                    "status": c.status,
                    "capabilities": {"product_management": c.id in product_management},
                    "owner_name": owners.get(c.owner_id),
                    "readable_product_count": product_counts.get(c.id, 0),
                    "my_draft_count": draft_counts.get(c.id, 0),
                }
                for c in visible
            ]

    from pdos_next.core.category_members import MemberRevoke
    from pdos_next.core.category_scope import (
        CategoryCreate,
        MemberGrant,
        create_category,
        grant_member,
    )

    @app.post("/v1/categories", status_code=201)
    async def category_create(data: CategoryCreate, ctx: Context = auth_dependency):
        def create():
            with tenant_session(
                engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id
            ) as s:
                value = create_category(s, ctx, data)
                proof = value.get("result", {})
                if proof.get("adoption_input_ref"):
                    from pdos_next.agent.session.models import AgentRun

                    run = s.get(AgentRun, UUID(proof["prepared_by_run_id"]))
                    if run and run.state in {"queued", "running", "waiting_input"}:
                        return value, (run.id, UUID(proof["adoption_input_ref"]))
                return value, None

        # D907 / D936: the transaction runs off the event loop, like P273's handlers.
        value, continuation = await asyncio.to_thread(create)
        if continuation:
            signal = agent_api_ports.signal_workflow if agent_api_ports else kernel_temporal.signal
            try:
                await signal(ctx.tenant_id, *continuation)
            except Exception:
                # Creation committed; the Outbox preserves the same resume reference.
                value["continuation_state"] = "awaiting_delivery"
            else:
                value["continuation_state"] = "signalled"
        return value

    @app.post("/v1/categories/preview")
    def category_create_preview(data: CategoryCreate, ctx: Context = auth_dependency):
        from pdos_next.domain.categories.preproject.category_creation import preview

        with tenant_session(
            engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id
        ) as s:
            return preview(s, ctx, data)

    @app.get("/v1/category-seeds/{seed_key}")
    def category_seed_preview(seed_key: str, ctx: Context = auth_dependency):
        from pdos_next.domain.categories.preproject.category_creation import load_seed

        return load_seed(seed_key)

    @app.post("/v1/categories/{category_id}/members")
    def category_member_grant(data: MemberGrant, ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return grant_member(s, ctx, data)

    @app.post("/v1/categories/{category_id}/members/revoke")
    def category_member_revoke(data: MemberRevoke, ctx: Context = auth_dependency):
        from pdos_next.core.category_members import revoke_member

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return revoke_member(s, ctx, data)

    @app.get("/v1/categories/{category_id}/professional-grants", response_model=GrantListing)
    def professional_grants(ctx: Context = auth_dependency):
        from pdos_next.domain.builds.professional_authority.grants import listing

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return listing(s, ctx)

    @app.get("/v1/categories/{category_id}/members")
    def category_members(ctx: Context = auth_dependency):
        from pdos_next.core.category_members import members

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return members(s, ctx)

    @app.get("/v1/personal/recent-access")
    def personal_recent_access(ctx: Context = auth_dependency):
        """D667: categories someone else gave me access to in the last two weeks."""
        from concurrent.futures import ThreadPoolExecutor
        from contextvars import copy_context

        from sqlalchemy import or_

        from pdos_next.core.category_members import recent_access_for
        from pdos_next.core.models import Grant

        at = now()
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            read_snapshot=True,
        ) as s:
            category_ids = list(
                s.scalars(
                    select(Grant.category_id).where(
                        Grant.tenant_id == ctx.tenant_id,
                        Grant.principal_id == ctx.requester_id,
                        or_(Grant.expires_at.is_(None), Grant.expires_at > at),
                    )
                )
            )
        if not category_ids:
            return {"items": []}

        def _read_category(category_id):
            with tenant_session(
                engine,
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=category_id,
                read_snapshot=True,
            ) as s:
                grant = s.scalar(
                    select(Grant).where(
                        Grant.category_id == category_id, Grant.principal_id == ctx.requester_id
                    )
                )
                return grant and recent_access_for(s, ctx, grant)

        items = []
        if len(category_ids) == 1:
            found = _read_category(category_ids[0])
            if found:
                items.append(found)
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(category_ids))) as pool:
                futures = [
                    pool.submit(copy_context().run, _read_category, cid) for cid in category_ids
                ]
                for fut in futures:
                    found = fut.result()
                    if found:
                        items.append(found)
        items.sort(key=lambda item: item["granted_at"], reverse=True)
        return {"items": items}

    @app.get("/v1/categories/{category_id}/members/{principal_id}/impact")
    def category_member_impact(principal_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.core.category_members import member_impact

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return member_impact(s, ctx, principal_id)

    @app.get("/v1/categories/{category_id}/xiaopai-access")
    def category_xiaopai_access(ctx: Context = auth_dependency):
        from pdos_next.core.category_members import xiaopai_access

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return xiaopai_access(s, ctx)

    @app.get("/v1/categories/{category_id}/products")
    def products(ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            rows = s.scalars(
                select(Product)
                .join(Grant, Grant.category_id == Product.category_id)
                .where(
                    Grant.principal_id == ctx.actor_id,
                    (Grant.expires_at.is_(None) | (Grant.expires_at > now())),
                )
                .order_by(Product.created_at)
            )
            return [
                {
                    "id": str(p.id),
                    "category_id": str(p.category_id),
                    "visibility": p.visibility,
                    "name": p.name,
                    "purpose": p.purpose,
                    "revision": p.revision,
                    "status": p.status,
                }
                for p in rows
            ]

    @app.post("/v1/categories/{category_id}/products", status_code=201)
    def create_product(data: ProductInput, ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            s.scalar(select(Principal).where(Principal.id == ctx.actor_id).with_for_update())
            d = digest(data.model_dump())
            key = s.scalar(
                select(RequestKey).where(
                    RequestKey.actor_id == ctx.actor_id,
                    RequestKey.key == data.idempotency_key,
                )
            )
            if key:
                if key.digest != d:
                    raise DomainError("DUPLICATE_INTENT_CONFLICT", "相同请求编号对应不同产品。")
                return receipt_view(s.get(Receipt, key.receipt_id))
            from pdos_next.domain.categories.products.service import create_product

            product = create_product(s, ctx, name=data.name, purpose=data.purpose)
            cmd = Command(
                command_id=uuid4(),
                idempotency_key=data.idempotency_key,
                operation="product.create",
                category_id=ctx.category_id,
                product_id=product.id,
                expected_revision=1,
                payload={"name": data.name, "purpose": data.purpose},
            )
            r = append_receipt(
                s,
                ctx,
                cmd,
                "product",
                product,
                d,
                digest(["product.create", ctx.actor_id, data.idempotency_key]),
                "category",
            )
            s.add(
                RequestKey(
                    tenant_id=ctx.tenant_id,
                    actor_id=ctx.actor_id,
                    key=data.idempotency_key,
                    digest=d,
                    receipt_id=r.id,
                )
            )
            return receipt_view(r)

    from pdos_next.agent.enterprise_search.embedding_composition import (
        bind_session,
        configured_ports,
    )

    embedding_host = embedding_ports if embedding_ports is not None else configured_ports(
        kernel_bootstrap.ports,
    )
    from pdos_next.agent.enterprise_search.embedding_api import (
        register_routes as register_embedding_routes,
    )

    register_embedding_routes(app, engine, auth_dependency)

    @app.post("/v1/categories/{category_id}/commands")
    def command(data: Command, ctx: Context = auth_dependency):
        def apply_command(s):
            s.info["model_configuration_secrets"] = kernel_bootstrap.ports.secrets
            bind_session(s, embedding_host)
            return execute(s, ctx, data, synthetic_mode=synthetic_mode)

        result = category_transaction(engine, ctx, apply_command)
        if data.operation == "work.task.change.decide":
            from pdos_next.domain.projects.work.changes import auto_apply_ready

            # The decide receipt is returned unchanged so an idempotent replay matches it;
            # the auto-applied task version is read back through the workspace.
            auto_apply_ready(engine, ctx, data, result)
        if data.operation == "evidence.lifecycle.upload.abandon" and object_store is not None:
            from pdos_next.originals.upload_lifecycle import reconcile_terminal

            try:
                with tenant_session(
                    engine,
                    ctx.tenant_id,
                    actor_id=ctx.actor_id,
                    requester_id=ctx.requester_id,
                    category_id=ctx.category_id,
                ) as s:
                    reconcile_terminal(
                        s, ctx, data.product_id, UUID(result["subject_id"]), object_store
                    )
            except (StorageFailure, DomainError):
                # The named terminal decision committed. Its secondary journal may be unknown.
                pass
        return result

    @app.post("/v1/categories/{category_id}/commands/preview")
    def material_preview(data: Command, ctx: Context = auth_dependency):
        def preview(s):
            s.info["model_configuration_secrets"] = kernel_bootstrap.ports.secrets
            bind_session(s, embedding_host)
            return preview_command(s, ctx, data)

        return category_transaction(engine, ctx, preview)

    from pdos_next.agent.domain_bindings.candidate_package import CandidatePackage

    @app.post("/v1/categories/{category_id}/agent-runs/{run_id}/candidates/confirm")
    def candidate_package(run_id: UUID, data: CandidatePackage, ctx: Context = auth_dependency):
        """D77: each item is its own command in its own transaction (see candidate_package)."""
        from pdos_next.agent.domain_bindings.candidate_package import confirm

        def execute_one(item):
            def apply_command(s):
                s.info["model_configuration_secrets"] = kernel_bootstrap.ports.secrets
                bind_session(s, embedding_host)
                return execute(s, ctx, item, synthetic_mode=synthetic_mode)

            return category_transaction(engine, ctx, apply_command)

        return confirm(engine, ctx, run_id, data, execute_one)

    from pdos_next.core.contracts import TenantModelCommand

    @app.post("/v1/model-configuration/preview")
    def tenant_model_preview(data: TenantModelCommand, ctx: Context = auth_dependency):
        return material_preview(data, ctx)

    @app.post("/v1/model-configuration")
    def tenant_model_save(data: TenantModelCommand, ctx: Context = auth_dependency):
        return command(data, ctx)

    @app.get("/v1/model-configuration")
    @app.get("/v1/categories/{category_id}/model-configuration")
    def model_configuration(ctx: Context = auth_dependency):
        from pdos_next.agent.model_configuration.commands import reading

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            s.info["model_configuration_secrets"] = kernel_bootstrap.ports.secrets
            return reading(s, ctx)

    from pdos_next.agent.model_configuration.connections import (
        register_routes as register_model_connections,
    )

    register_model_connections(app, engine, auth_dependency, kernel_bootstrap)

    @app.get("/v1/categories/{category_id}/products/{product_id}/workspace")
    def workspace(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.originals.security import preload_source_statuses, source_status

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            require_access(s, ctx, product_id)
            p = s.get(Product, product_id)
            sources = list(
                s.scalars(
                    select(Artifact)
                    .where(
                        Artifact.product_id == product_id,
                    )
                    .order_by(Artifact.created_at)
                )
            )
            source_ids = {a.id for a in sources}
            preload_source_statuses(s, sources)
            source_states = {a.id: source_status(s, a) for a in sources}
            originals = list(
                s.scalars(
                    select(UploadedOriginal)
                    .where(
                        UploadedOriginal.product_id == product_id,
                    )
                    .order_by(UploadedOriginal.created_at)
                )
            )
            originals_by_id = {row.id: row for row in originals}
            claims = list(
                s.scalars(
                    select(Claim)
                    .where(
                        Claim.product_id == product_id,
                    )
                    .order_by(Claim.created_at)
                )
            )
            works = list(
                s.scalars(
                    select(WorkRequest)
                    .where(
                        WorkRequest.product_id == product_id,
                        WorkRequest.accountable_owner_id == ctx.actor_id,
                    )
                    .order_by(WorkRequest.created_at)
                )
            )
            receipts = list(
                s.scalars(
                    select(Receipt)
                    .where(
                        Receipt.product_id == product_id,
                    )
                    .order_by(Receipt.created_at.desc())
                    .limit(60)
                )
            )
            return {
                "product": {
                    "id": str(p.id),
                    "category_id": str(p.category_id),
                    "name": p.name,
                    "purpose": p.purpose,
                    "revision": p.revision,
                },
                "originals": [original_view(s, row, ctx, object_store) for row in originals],
                "sources": [
                    {
                        "id": str(a.id),
                        "title": a.title,
                        "source_label": a.source_label,
                        "original_id": str(a.original_id) if a.original_id else None,
                        "locator_map": (
                            originals_by_id[a.original_id].locator_map
                            if a.original_id in originals_by_id
                            else s.get(UploadedOriginal, a.original_id).locator_map
                        )
                        if a.original_id
                        else [],
                        "content": a.content,
                        "content_hash": a.content_hash,
                        "visibility": a.visibility,
                        "status": source_states[a.id],
                        "revision": a.revision,
                    }
                    for a in sources
                ],
                "claims": [
                    {
                        "id": str(c.id),
                        "artifact_id": str(c.artifact_id),
                        "line": c.line,
                        "quote": c.quote,
                        "statement": c.statement,
                        "nature": c.nature,
                        "availability": c.availability,
                        "status": c.status,
                        "revision": c.revision,
                        "visibility": c.visibility,
                        "source_status": source_states[c.artifact_id],
                    }
                    for c in claims
                    if c.artifact_id in source_ids
                ],
                "works": [
                    {
                        "id": str(w.id),
                        "goal": w.goal,
                        "artifact_id": str(w.artifact_id),
                        "source_revision": w.source_revision,
                        "status": w.status,
                        "error_code": w.error_code,
                        "result_id": str(w.result_id) if w.result_id else None,
                        "revision": w.revision,
                    }
                    for w in works
                    if w.artifact_id in source_ids
                ],
                "receipts": [receipt_view(r) for r in receipts],
                "as_of": now().isoformat(),
            }

    @app.post(
        "/v1/categories/{category_id}/products/{product_id}/receipts/{receipt_id}/revert-preview"
    )
    def revert_preview(product_id: UUID, receipt_id: UUID, ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return preview_confirmation(s, ctx, product_id, "ai.run.revert", receipt_id)

    @app.post("/v1/categories/{category_id}/agent-runs/{run_id}/revert-preview")
    def run_revert_preview(run_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.agent.session.run_store import prepare_run_revert

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            run, _ = prepare_run_revert(s, ctx, run_id, lock=False)
            data = Command(
                command_id=uuid4(),
                idempotency_key=str(uuid4()),
                operation="ai.run.revert",
                category_id=ctx.category_id,
                product_id=run.product_id,
                expected_revision=run.cancel_epoch + 1,
                payload={"run_id": str(run.id)},
            )
            return preview_command(s, ctx, data)


    @app.get("/v1/categories/{category_id}/products/{product_id}/definitions")
    def definitions(product_id: UUID, ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            require_access(s, ctx, product_id)
            return list_definitions(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/variants")
    def variants(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.categories.products.variants import list_variants

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_variants(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/variants/{variant_id}/compare")
    def compare_variant(
        product_id: UUID,
        variant_id: UUID,
        parent_definition_id: UUID,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.categories.products.variants import compare_variant as compare

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return compare(s, ctx, product_id, variant_id, parent_definition_id)

    from pdos_next.domain.projects.api import register_routes as register_planning_routes

    register_planning_routes(app, engine, auth_dependency)
    from pdos_next.domain.projects.governance.api import (
        register_routes as register_governance_routes,
    )
    register_governance_routes(app, engine, auth_dependency)

    def read_project_planning(product_id, project_id, ctx):
        from pdos_next.domain.projects.service import list_projects

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_projects(s, ctx, product_id, project_id=project_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/projects")
    def projects(product_id: UUID, ctx: Context = auth_dependency):
        return read_project_planning(product_id, None, ctx)

    @app.get("/v1/categories/{category_id}/products/{product_id}/projects/{project_id}")
    def project_planning(product_id: UUID, project_id: UUID, ctx: Context = auth_dependency):
        return read_project_planning(product_id, project_id, ctx)

    from pdos_next.domain.manufacturing.baseline.api import (
        register_routes as register_manufacturing,
    )

    register_manufacturing(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.baseline.publication_api import (
        register_routes as register_manufacturing_publication,
    )

    register_manufacturing_publication(app, engine, auth_dependency)

    from pdos_next.domain.manufacturing.trials.native_api import register_routes as register_pilots

    register_pilots(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.release.api import register_routes as register_release

    register_release(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.external_handoff.api import (
        register_routes as register_external_handoff,
    )

    register_external_handoff(app, engine, auth_dependency)
    from pdos_next.domain.manufacturing.release.exceptions.api import (
        register_routes as register_release_exceptions,
    )

    register_release_exceptions(app, engine, auth_dependency)
    from pdos_next.domain.projects.activity_api import (
        register_routes as register_project_activity,
    )

    register_project_activity(app, engine, auth_dependency)

    from pdos_next.domain.projects.work.api import register_routes as register_project_work

    register_project_work(app, engine, auth_dependency)

    from pdos_next.domain.projects.external_wait.api import (
        register_routes as register_external_waits,
    )

    register_external_waits(app, engine, auth_dependency)

    from pdos_next.domain.knowledge.api import register_routes as register_knowledge_experience

    register_knowledge_experience(app, engine, auth_dependency)

    from pdos_next.domain.quality.field_feedback.api import (
        register_routes as register_field_feedback,
    )

    register_field_feedback(app, engine, auth_dependency)

    from pdos_next.domain.automations.api import register_routes as register_automations

    register_automations(app, engine, auth_dependency,
                         agent_api_ports or kernel_bootstrap.api_ports(kernel_temporal))

    @app.get("/v1/categories/{category_id}/products/{product_id}/configurations")
    def configurations(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.builds.configurations.service import list_configurations

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_configurations(s, ctx, product_id)

    @app.get(
        "/v1/categories/{category_id}/products/{product_id}/configurations/boms/{bom_id}/review"
    )
    def bom_review(product_id: UUID, bom_id: UUID, ctx: Context = auth_dependency):
        """D98/D282: this version against its fixed predecessor, plus the rule card."""
        from pdos_next.domain.builds.configurations.bom_diff import get_bom_review

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return get_bom_review(s, ctx, product_id, bom_id)

    @app.post("/v1/categories/{category_id}/products/{product_id}/configurations/bom-import/inputs")
    def bom_import_inputs(
        product_id: UUID,
        data: BomImportRequest,
        ctx: Context = auth_dependency,
    ):
        """READ: deterministic conversion of a parsed original; saving is engineering.bom.revise."""
        from pdos_next.domain.builds.configurations.bom_import import inputs

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return inputs(s, ctx, product_id, data)

    @app.post("/v1/categories/{category_id}/products/{product_id}/configurations/price-import/inputs")
    def price_import_inputs(
        product_id: UUID, data: PriceImportRequest, ctx: Context = auth_dependency
    ):
        """READ (F6): unit prices from a parsed original; saving is the cost command."""
        from pdos_next.domain.builds.configurations.price_import import inputs

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return inputs(s, ctx, product_id, data)

    @app.post("/v1/categories/{category_id}/products/{product_id}/configurations/quote-comparison")
    def price_import_compare(
        product_id: UUID, data: QuoteCompareRequest, ctx: Context = auth_dependency
    ):
        """READ (D325): supplier quotes compared item by item; nothing is written."""
        from pdos_next.domain.builds.configurations.price_import import compare

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return compare(s, ctx, product_id, data)

    @app.get("/v1/categories/{category_id}/products/{product_id}/builds")
    def builds(product_id: UUID, project_id: UUID | None = None, ctx: Context = auth_dependency):
        from pdos_next.domain.builds.service import list_builds

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_builds(s, ctx, product_id, project_id=project_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/build-execution")
    def build_execution(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.builds.execution.service import list_execution

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_execution(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/build-execution/compare")
    def compare_actual_configuration(
        product_id: UUID,
        build_id: UUID,
        engineering_configuration_id: UUID,
        manufacturing_configuration_id: UUID,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.builds.execution.service import compare

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return compare(
                s,
                ctx,
                product_id,
                build_id,
                engineering_configuration_id,
                manufacturing_configuration_id,
            )

    @app.post("/v1/categories/{category_id}/products/{product_id}/supply-captures")
    def supply_capture(
        product_id: UUID,
        data: SupplyCaptureInput,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.manufacturing.supply_execution.service import prepare_capture

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return prepare_capture(s, ctx, product_id, data)

    @app.get("/v1/categories/{category_id}/products/{product_id}/supply")
    def supply(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.manufacturing.supply_execution.service import list_supply

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_supply(s, ctx, product_id)

    @app.post("/v1/categories/{category_id}/products/{product_id}/cost-captures")
    def cost_capture(
        product_id: UUID,
        data: CostCaptureInput,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.manufacturing.cost_execution.service import prepare_capture

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return prepare_capture(s, ctx, product_id, data)

    @app.get("/v1/categories/{category_id}/products/{product_id}/costs")
    def costs(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.manufacturing.cost_execution.service import list_costs

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_costs(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/verification")
    def verification(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.verification.execution.service import list_verification

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_verification(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/verification-professional")
    def verification_professional(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.verification.preparation.service import list_verification

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_verification(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/build-start")
    def build_start(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.domain.builds.start.service import list_build_start

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_build_start(s, ctx, product_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/sample-handoff")
    def sample_handoff(
        product_id: UUID,
        purpose: str | None = Query(default=None, min_length=1, max_length=160),
        build_id: UUID | None = None,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.builds.sample_handoff.service import list_sample_handoff

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_sample_handoff(s, ctx, product_id, purpose=purpose, build_id=build_id)

    @app.get("/v1/categories/{category_id}/products/{product_id}/verification-handoff")
    def verification_handoff(
        product_id: UUID, build_id: UUID | None = None, ctx: Context = auth_dependency
    ):
        from pdos_next.domain.verification.handoff.service import list_verification_handoff

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_verification_handoff(s, ctx, product_id, build_id=build_id)

    @app.post("/v1/categories/{category_id}/products/{product_id}/build-start/assessment-inputs")
    def build_assessment_inputs(
        product_id: UUID, data: BuildAssessmentPayload, ctx: Context = auth_dependency
    ):
        from pdos_next.domain.builds.start.service import assessment_inputs

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return assessment_inputs(s, ctx, product_id, data)

    from pdos_next.domain.builds.test_resources import human as test_resources_human

    @app.post(
        "/v1/categories/{category_id}/products/{product_id}/verification-launch/confirm-resources"
    )
    def confirm_test_resources(
        product_id: UUID, data: test_resources_human.Confirmation, ctx: Context = auth_dependency
    ):
        from pdos_next.core.database import category_transaction

        return category_transaction(
            engine, ctx, lambda s: test_resources_human.confirm(s, ctx, product_id, data)
        )

    @app.get("/v1/categories/{category_id}/products/{product_id}/verification-launch")
    def verification_launch(
        product_id: UUID, build_id: UUID | None = None, ctx: Context = auth_dependency
    ):
        from pdos_next.domain.verification.launch.service import list_launch

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_launch(s, ctx, product_id, build_id=build_id)

    @app.post("/v1/categories/{category_id}/products/{product_id}/verification-launch/inputs")
    def verification_launch_inputs(product_id: UUID, data: Command, ctx: Context = auth_dependency):
        from pdos_next.domain.verification.launch.service import inputs

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return inputs(s, ctx, product_id, data)

    @app.get("/v1/categories/{category_id}/products/{product_id}/model-calls")
    def model_calls(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.agent.model_gateway.reconciliation import preview

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            require_access(s, ctx, product_id, write=True, lock=True)
            rows = s.scalars(
                select(BudgetReservation)
                .join(
                    Run,
                    Run.id == BudgetReservation.run_id,
                )
                .where(Run.product_id == product_id, Run.requester_id == ctx.requester_id)
                .order_by(BudgetReservation.created_at.desc())
                .limit(101)
            ).all()
            return {
                "items": [preview(s, ctx, product_id, row.call_id) for row in rows[:100]],
                "has_more": len(rows) > 100,
            }

    @app.get("/v1/categories/{category_id}/products/{product_id}/verification-results")
    def verification_results(
        product_id: UUID,
        build_id: UUID | None = None,
        run_id: UUID | None = None,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.verification.results.service import list_results

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return list_results(s, ctx, product_id, build_id=build_id, run_id=run_id)

    @app.post("/v1/categories/{category_id}/products/{product_id}/verification-results/inputs")
    def verification_result_inputs(product_id: UUID, data: Command, ctx: Context = auth_dependency):
        from pdos_next.domain.verification.results.service import inputs

        if data.product_id != product_id:
            raise DomainError("FORBIDDEN_SCOPE", "命令不在当前型号范围。", 403)
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            return inputs(s, ctx, product_id, data)

    @app.post("/v1/categories/{category_id}/products/{product_id}/verification-results/captures")
    def verification_result_capture(
        product_id: UUID, data: CaptureInput, ctx: Context = auth_dependency
    ):
        from pdos_next.domain.verification.results.service import (
            extract_capture,
            prepare_capture,
            read_capture_report,
            recover_capture,
        )

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            existing = recover_capture(s, ctx, product_id, data)
            if existing is not None:
                return existing
            if object_store is None:
                raise DomainError("STORAGE_UNAVAILABLE", "原报告存储尚未配置。", 503)
            report = read_capture_report(s, ctx, product_id, data, object_store)
        prepared = extract_capture(data, report)
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return prepare_capture(s, ctx, product_id, data, prepared)

    @app.post("/v1/categories/{category_id}/products/{product_id}/originals")
    def original_upload(product_id: UUID, data: UploadInput, ctx: Context = auth_dependency):
        if object_store is None:
            raise DomainError("STORAGE_UNAVAILABLE", "原件存储尚未配置。", 503)
        attempt_id = None
        if hasattr(object_store, "put_scoped"):
            from pdos_next.originals.upload_lifecycle import reserve

            with tenant_session(
                engine,
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=ctx.category_id,
            ) as s:
                attempt_id = reserve(s, ctx, product_id, data)
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            attempt = s.get(UploadAttempt, attempt_id) if attempt_id else None
            result = upload(s, ctx, product_id, data, object_store, attempt=attempt)
        if hasattr(object_store, "mark_registered"):
            # Only a completed domain transaction can declare registration. If the
            # secondary journal acknowledgement fails, retain its honest unknown state.
            with tenant_session(
                engine,
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=ctx.category_id,
            ) as s:
                s.scalar(select(Product).where(Product.id == product_id).with_for_update())
                row = require_original(s, ctx, product_id, UUID(result["subject_id"]))
                reference = object_reference(row)
                try:
                    object_store.mark_registered(reference.id, reference)
                except StorageFailure:
                    pass
        return result

    @app.post("/v1/categories/{category_id}/originals")
    def category_original_upload(data: UploadInput, ctx: Context = auth_dependency):
        return original_upload(None, data, ctx)

    @app.get("/v1/categories/{category_id}/originals")
    def category_originals(ctx: Context = auth_dependency):
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        ) as s:
            require_access(s, ctx, None)
            rows = s.scalars(select(UploadedOriginal).where(UploadedOriginal.product_id.is_(None)))
            return [original_view(s, row, ctx, object_store) for row in rows]

    class LifecycleCandidateInput(BaseModel):
        model_config = ConfigDict(extra="forbid")
        action: str

    @app.get("/v1/categories/{category_id}/products/{product_id}/original-lifecycle")
    def lifecycle_inventory(product_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.originals.lifecycle.access import inventory

        if object_store is None:
            raise DomainError("STORAGE_UNAVAILABLE", "原件存储尚未配置。", 503)
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return inventory(s, ctx, product_id, object_store)

    @app.post(
        "/v1/categories/{category_id}/products/{product_id}/original-lifecycle/{object_id}/candidate"
    )
    def lifecycle_candidate(
        product_id: UUID,
        object_id: UUID,
        data: LifecycleCandidateInput,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.originals.lifecycle.execution.service import preview

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return preview(s, ctx, product_id, object_id, data.action)

    @app.post(
        "/v1/categories/{category_id}/products/{product_id}/original-lifecycle/intents/{intent_id}/reconcile"
    )
    def lifecycle_reconcile(product_id: UUID, intent_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.core.models import LifecycleIntentRecord
        from pdos_next.originals.lifecycle.access import product_gate
        from pdos_next.originals.lifecycle.worker import process

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            product_gate(s, ctx, product_id)
            row = s.get(LifecycleIntentRecord, intent_id)
            if not row or row.product_id != product_id or row.actor_id != ctx.requester_id:
                raise DomainError("SOURCE_UNAVAILABLE", "生命周期意图不在当前本人范围。", 403)
        return process(
            engine,
            {
                "tenant_id": str(ctx.tenant_id),
                "category_id": str(ctx.category_id),
                "actor_id": str(ctx.actor_id),
                "requester_id": str(ctx.requester_id),
                "product_id": str(product_id) if product_id else None,
                "subject_id": str(intent_id),
            },
            observe_only=True,
        )

    @app.get("/v1/categories/{category_id}/original-lifecycle")
    def category_lifecycle_inventory(ctx: Context = auth_dependency):
        return lifecycle_inventory(None, ctx)

    @app.post("/v1/categories/{category_id}/original-lifecycle/{object_id}/candidate")
    def category_lifecycle_candidate(
        object_id: UUID, data: LifecycleCandidateInput, ctx: Context = auth_dependency
    ):
        return lifecycle_candidate(None, object_id, data, ctx)

    @app.post("/v1/categories/{category_id}/original-lifecycle/intents/{intent_id}/reconcile")
    def category_lifecycle_reconcile(intent_id: UUID, ctx: Context = auth_dependency):
        return lifecycle_reconcile(None, intent_id, ctx)

    @app.post("/v1/categories/{category_id}/products/{product_id}/originals/{original_id}/scan")
    def original_scan(
        product_id: UUID, original_id: UUID, data: OriginalScanInput, ctx: Context = auth_dependency
    ):
        from pdos_next.originals.security import request_scan

        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            return request_scan(
                s,
                ctx,
                product_id,
                original_id,
                expected_epoch=data.expected_epoch,
                idempotency_key=data.idempotency_key,
            )

    @app.post("/v1/categories/{category_id}/originals/{original_id}/scan")
    def category_original_scan(
        original_id: UUID, data: OriginalScanInput, ctx: Context = auth_dependency
    ):
        return original_scan(None, original_id, data, ctx)

    @app.get("/v1/categories/{category_id}/products/{product_id}/originals/{original_id}/download")
    def original_download(product_id: UUID, original_id: UUID, ctx: Context = auth_dependency):
        if object_store is None:
            raise DomainError("STORAGE_UNAVAILABLE", "原件存储尚未配置。", 503)
        with tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
        ) as s:
            from pdos_next.originals.security import require_safe

            s.scalar(select(Product).where(Product.id == product_id).with_for_update())
            row = require_original(s, ctx, product_id, original_id, lock=True)
            require_safe(s, ctx, row)
            reference, filename = object_reference(row), row.filename
            # Current ACL and object integrity are both checked before bytes leave this service.
            try:
                from pdos_next.originals.access import read_registered_bytes

                content = read_registered_bytes(
                    object_store, reference, ctx.tenant_id, product_id, ctx.category_id
                )
                require_safe(s, ctx, row)
            except StorageFailure:
                raise DomainError(
                    "STORAGE_UNAVAILABLE", "原件读取失败，未返回内容。", 503
                ) from None
        from urllib.parse import quote

        return Response(
            content,
            media_type=reference.media_type,
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename),
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/v1/categories/{category_id}/originals/{original_id}/download")
    def category_original_download(original_id: UUID, ctx: Context = auth_dependency):
        return original_download(None, original_id, ctx)

    return app
