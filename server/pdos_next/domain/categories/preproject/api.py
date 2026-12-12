"""M3 reads use the same authenticated category root and common command endpoints."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query
from sqlalchemy import func, select, text

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context, require_access
from pdos_next.domain.categories import policy_defaults

from .category_metadata import CategoryMetadata
from .market_import import MarketImportPreviewInput
from .standard_match import StandardMatchInput


def register_routes(app, engine, auth_dependency):
    def scope(ctx):
        return tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            category_id=ctx.category_id,
            read_snapshot=True,
        )

    @app.get("/v1/categories/{category_id}/policy-defaults")
    def category_policy_defaults(ctx: Context = auth_dependency):
        with scope(ctx) as session:
            return policy_defaults.read(session, ctx)

    @app.post("/v1/categories/{category_id}/policy-defaults")
    def category_policy_update(data: policy_defaults.Edit, ctx: Context = auth_dependency):
        from pdos_next.core.database import category_transaction

        return category_transaction(
            engine, ctx, lambda session: policy_defaults.update(session, ctx, data)
        )

    @app.get("/v1/categories/{category_id}/metadata")
    def category_metadata_read(ctx: Context = auth_dependency):
        from .category_metadata import read

        with scope(ctx) as session:
            return read(session, ctx)

    @app.get("/v1/categories/{category_id}/home")
    def category_home_read(
        status: str | None = "active",
        ctx: Context = auth_dependency,
    ):
        """Composite read snapshot for the CategoryHome page (replaces 7 parallel GETs)."""
        from pdos_next.core.category_members import members as read_members
        from pdos_next.core.category_members import xiaopai_access as read_xiaopai_access
        from pdos_next.core.clock import now as clock_now
        from pdos_next.core.models import Grant, Product
        from pdos_next.domain.knowledge.scope_notes.reads import listing as read_scope_notes
        from pdos_next.errors import DomainError

        from .access import fail
        from .category_metadata import read as read_metadata
        from .category_reads import knowledge as read_knowledge
        from .category_reads import parameters as read_parameters

        if status not in {None, "active", "withdrawn"}:
            fail("VALIDATION_FAILED", "knowledge_status_invalid", "资料状态无效。", 422)

        with scope(ctx) as session:
            metadata_view = read_metadata(session, ctx)
            product_rows = session.scalars(
                select(Product)
                .join(Grant, Grant.category_id == Product.category_id)
                .where(
                    Grant.principal_id == ctx.actor_id,
                    (Grant.expires_at.is_(None) | (Grant.expires_at > clock_now())),
                )
                .order_by(Product.created_at)
            ).all()
            products_view = [
                {
                    "id": str(p.id),
                    "category_id": str(p.category_id),
                    "visibility": p.visibility,
                    "name": p.name,
                    "purpose": p.purpose,
                    "revision": p.revision,
                    "status": p.status,
                }
                for p in product_rows
            ]
            knowledge_view = read_knowledge(session, ctx, status=status, page_size=200)
            parameters_view = read_parameters(session, ctx, page_size=200)
            members_view = read_members(session, ctx)
            xiaopai_view = read_xiaopai_access(session, ctx)
            try:
                notes_view = read_scope_notes(session, ctx, "category", ctx.category_id)
            except DomainError:
                notes_view = None
            return {
                "version": "category-home/v1",
                "category_id": str(ctx.category_id),
                "metadata": metadata_view,
                "products": products_view,
                "knowledge": knowledge_view,
                "parameters": parameters_view,
                "members": members_view,
                "xiaopai_access": xiaopai_view,
                "scope_notes": notes_view,
            }

    @app.post("/v1/categories/{category_id}/metadata")
    def category_metadata_update(data: CategoryMetadata, ctx: Context = auth_dependency):
        from pdos_next.core.database import category_transaction

        from .category_metadata import update

        return category_transaction(engine, ctx, lambda session: update(session, ctx, data))

    @app.post("/v1/categories/{category_id}/standard-match")
    def standard_match(payload: StandardMatchInput, ctx: Context = auth_dependency):
        from .standard_match import match

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return match(s, ctx, payload)

    @app.post("/v1/categories/{category_id}/market-imports/preview")
    def market_import_preview(
        payload: MarketImportPreviewInput, ctx: Context = auth_dependency
    ):
        from .market_import import preview_market_import

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return preview_market_import(s, ctx, payload)

    @app.get("/v1/categories/{category_id}/products/{product_id}/baseline")
    def product_baseline(
        product_id: UUID,
        variant_id: UUID | None = None,
        definition_revision: int | None = Query(default=None, gt=0),
        ctx: Context = auth_dependency,
    ):
        from .baseline import read_baseline

        with scope(ctx) as s:
            return read_baseline(
                s,
                ctx,
                product_id,
                variant_id=variant_id,
                definition_revision=definition_revision,
            )

    @app.get("/v1/categories/{category_id}/platforms")
    def platform_list(
        product_id: UUID | None = None,
        variant_id: UUID | None = None,
        code: str | None = None,
        name_query: str | None = None,
        include_history: bool = False,
        cursor: UUID | None = None,
        page_size: int = Query(default=50, ge=1, le=200),
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.categories.products.platforms import read

        with scope(ctx) as s:
            return read(
                s,
                ctx,
                {
                    "product_id": product_id,
                    "variant_id": variant_id,
                    "code": code,
                    "name_query": name_query,
                    "include_history": include_history,
                    "cursor": cursor,
                    "page_size": page_size,
                },
            )

    @app.get("/v1/categories/{category_id}/platforms/{platform_id}")
    def platform_detail(
        platform_id: UUID,
        include_history: bool = False,
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.categories.products.platforms import read

        with scope(ctx) as s:
            return read(s, ctx, {"platform_id": platform_id, "include_history": include_history})

    @app.get("/v1/categories/{category_id}/products/{product_id}/platform-links")
    def product_platform_links(
        product_id: UUID,
        variant_id: UUID | None = None,
        include_history: bool = False,
        cursor: UUID | None = None,
        page_size: int = Query(default=50, ge=1, le=200),
        ctx: Context = auth_dependency,
    ):
        from pdos_next.domain.categories.products.platforms import read

        with scope(ctx) as s:
            return read(
                s,
                ctx,
                {
                    "product_id": product_id,
                    "variant_id": variant_id,
                    "include_history": include_history,
                    "cursor": cursor,
                    "page_size": page_size,
                },
            )

    @app.get("/v1/categories/{category_id}/proposals/{proposal_id}/derivation-diff")
    def derivation_diff(proposal_id: UUID, ctx: Context = auth_dependency):
        from .access import fail, proposal
        from .derivation import calculation, validate_baseline
        from .views import document

        with scope(ctx) as s:
            require_access(s, ctx, None)
            row = proposal(s, ctx, proposal_id)
            doc = document(s, row)
            baseline = validate_baseline(s, ctx, row, doc)
            if baseline is None:
                fail("VALIDATION_FAILED", "not_a_derivative", "此立项书没有固定派生父版。", 422)
            return calculation(baseline, doc, proposal_id=row.id, revision=row.revision)

    @app.get("/v1/categories/{category_id}/parameters")
    def parameters(
        parameter_ids: Annotated[list[UUID] | None, Query()] = None,
        include_history: bool = False,
        cursor: str | None = None,
        page_size: int = Query(default=50, ge=1, le=200),
        ctx: Context = auth_dependency,
    ):
        from .category_reads import parameters as read_parameters

        with scope(ctx) as s:
            return read_parameters(
                s,
                ctx,
                parameter_ids=parameter_ids,
                include_history=include_history,
                cursor=cursor,
                page_size=page_size,
            )

    @app.get("/v1/categories/{category_id}/claims")
    def claims(
        proposal_id: UUID | None = None,
        status: str | None = "active",
        cursor: UUID | None = None,
        page_size: int = Query(default=50, ge=1, le=200),
        ctx: Context = auth_dependency,
    ):
        from .evidence_reads import claims as read_claims

        with scope(ctx) as s:
            return read_claims(
                s, ctx, proposal_id=proposal_id, status=status, cursor=cursor, page_size=page_size
            )

    @app.get("/v1/categories/{category_id}/claims/{claim_id}")
    def claim_read(claim_id: UUID, ctx: Context = auth_dependency):
        from .evidence_reads import claim

        with scope(ctx) as s:
            return claim(s, ctx, claim_id)

    @app.get("/v1/categories/{category_id}/knowledge")
    def knowledge(
        kind: str | None = None,
        status: str | None = "active",
        origin: str | None = None,
        region: str | None = None,
        include_history: bool = False,
        cursor: str | None = None,
        page_size: int = Query(default=50, ge=1, le=200),
        ctx: Context = auth_dependency,
    ):
        from .category_reads import knowledge as read_knowledge

        with scope(ctx) as s:
            return read_knowledge(
                s,
                ctx,
                kind=kind,
                status=status,
                origin=origin,
                region=region,
                include_history=include_history,
                cursor=cursor,
                page_size=page_size,
            )

    @app.get("/v1/categories/{category_id}/promotion-proofs/{proof_id}")
    def promotion_proof(proof_id: UUID, ctx: Context = auth_dependency):
        from .category_reads import promotion_proof as read_proof

        with scope(ctx) as s:
            return read_proof(s, ctx, proof_id)

    @app.get("/v1/categories/{category_id}/proposals")
    def proposals(
        cursor: UUID | None = None,
        q: str = Query(default="", max_length=160),
        status: str | None = Query(
            default=None, pattern="^(draft|returned|in_review|approved|rejected|withdrawn)$"
        ),
        page_size: int = Query(default=50, ge=1, le=200),
        ctx: Context = auth_dependency,
    ):
        from .access import installed
        from .models import Proposal

        with scope(ctx) as s:
            require_access(s, ctx, None)
            installed(s)
            query = select(Proposal).order_by(Proposal.id).limit(page_size + 1)
            if q.strip():
                query = query.where(Proposal.title.icontains(q.strip(), autoescape=True))
            if status:
                query = query.where(Proposal.status == status)
            if cursor:
                query = query.where(Proposal.id > cursor)
            rows = list(s.scalars(query))
            # 我的工作 · 继续立项书 shows 入口 and 更新 (D38); the latest revision is the update.
            from .models import ProposalRevision

            updated = dict(
                s.execute(
                    select(ProposalRevision.proposal_id, func.max(ProposalRevision.created_at))
                    .where(ProposalRevision.proposal_id.in_([p.id for p in rows[:page_size]]))
                    .group_by(ProposalRevision.proposal_id)
                ).all()
            ) if rows else {}
            return {
                "items": [
                    {
                        "id": str(p.id),
                        "title": p.title,
                        "status": p.status,
                        "revision": p.revision,
                        "owner_id": str(p.owner_id),
                        "visibility": p.effective_visibility,
                        "entry_kind": p.entry_kind,
                        "updated_at": max(p.created_at, updated.get(p.id) or p.created_at)
                        .isoformat(),
                    }
                    for p in rows[:page_size]
                ],
                "next_cursor": str(rows[page_size - 1].id) if len(rows) > page_size else None,
                "as_of": s.scalar(text("SELECT transaction_timestamp()")).isoformat(),
            }

    @app.get("/v1/categories/{category_id}/proposals/{proposal_id}")
    def proposal_read(proposal_id: UUID, ctx: Context = auth_dependency):
        from .proposal_views import read_document

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return read_document(s, ctx, proposal_id)

    @app.get("/v1/categories/{category_id}/proposals/{proposal_id}/items")
    def proposal_items(
        proposal_id: UUID, include_history: bool = False, ctx: Context = auth_dependency
    ):
        from .access import proposal
        from .views import items

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return {
                "items": items(s, proposal(s, ctx, proposal_id), include_history=include_history)
            }

    @app.get("/v1/categories/{category_id}/participants")
    def category_participants(ctx: Context = auth_dependency):
        from pdos_next.core.clock import now
        from pdos_next.core.models import Grant, Principal

        with scope(ctx) as s:
            require_access(s, ctx, None)
            rows = s.execute(
                select(Principal)
                .join(
                    Grant,
                    (Grant.tenant_id == Principal.tenant_id) & (Grant.principal_id == Principal.id),
                )
                .where(
                    Grant.category_id == ctx.category_id,
                    Principal.active.is_(True),
                    Principal.kind == "human",
                    Grant.expires_at.is_(None) | (Grant.expires_at > now()),
                )
                .order_by(Principal.name, Principal.id)
            ).scalars()
            return {"items": [{"id": str(person.id), "name": person.name} for person in rows]}

    @app.get("/v1/categories/{category_id}/proposals/{proposal_id}/participants")
    def proposal_participants(proposal_id: UUID, ctx: Context = auth_dependency):
        from pdos_next.core.clock import now
        from pdos_next.core.models import Grant, Principal

        from .access import proposal
        from .service import self_review_allowed

        with scope(ctx) as s:
            require_access(s, ctx, None)
            row = proposal(s, ctx, proposal_id)
            owner_self_approve = self_review_allowed(
                s, ctx.tenant_id, ctx.category_id, row.owner_id
            )
            # D337: the same audience rule that `proposal.question.create` enforces,
            # so the page can list only eligible question owners. Read-only.
            audience = func.m3_audience_member(row.tenant_id, row.category_id, row.id, Principal.id)
            query = (
                select(
                    Principal,
                    Grant,
                    audience,
                    func.g0_administrator_eligible(row.tenant_id, row.category_id, Principal.id),
                )
                .join(
                    Grant,
                    (Grant.tenant_id == Principal.tenant_id) & (Grant.principal_id == Principal.id),
                )
                .where(
                    Grant.category_id == ctx.category_id,
                    Principal.active.is_(True),
                    Principal.kind == "human",
                    Grant.expires_at.is_(None) | (Grant.expires_at > now()),
                )
            )
            return {
                "items": [
                    {
                        "id": str(person.id),
                        "name": person.name,
                        "can_write": grant.can_write,
                        "reviewer_eligible": (grant.product_manager or administrator)
                        and (person.id != row.owner_id or owner_self_approve),
                        "solo_self_review": False,
                        "can_read_proposal": bool(readable),
                    }
                    for person, grant, readable, administrator in s.execute(query)
                ]
            }

    @app.get("/v1/categories/{category_id}/category-matrix")
    def category_matrix(
        price_breaks: Annotated[list[Decimal] | None, Query()] = None,
        ctx: Context = auth_dependency,
    ):
        from .category_matrix import read

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return read(s, ctx, breaks=price_breaks)

    @app.get("/v1/categories/{category_id}/views/{view_name}")
    def proposal_view(
        view_name: Literal[
            "positioning", "spec-benchmark", "feature-config", "definition-maturity"
        ],
        proposal_id: UUID,
        parameter_ids: Annotated[list[UUID] | None, Query()] = None,
        ctx: Context = auth_dependency,
    ):
        from .proposal_views import read

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return read(s, ctx, view_name, proposal_id, parameter_ids)

    @app.get("/v1/categories/{category_id}/projects/{project_id}/open-items")
    def project_items(project_id: UUID, ctx: Context = auth_dependency):
        from .models import ProjectOpenItem

        with scope(ctx) as s:
            require_access(s, ctx, None)
            return {
                "items": [
                    {
                        "id": str(item.id),
                        "kind": item.kind,
                        "title": item.title,
                        "owner_id": str(item.owner_id),
                        "due_date": item.due_date.isoformat(),
                        "status": item.status,
                        "g0_decision_id": str(item.g0_decision_id),
                    }
                    for item in s.scalars(
                        select(ProjectOpenItem).where(ProjectOpenItem.project_id == project_id)
                    )
                ]
            }

    @app.get("/v1/categories/{category_id}/proposals/{proposal_id}/voices")
    def proposal_voices(proposal_id: UUID, ctx: Context = auth_dependency):
        from .proposal_voices import read

        with scope(ctx) as s:
            return read(s, ctx, proposal_id)

    @app.get("/v1/categories/{category_id}/competitors/{entry_id}/segment-assignment")
    def competitor_segment_assignment(entry_id: UUID, ctx: Context = auth_dependency):
        from .competitor_segments import read

        with scope(ctx) as s:
            return read(s, ctx, entry_id)

    @app.get("/v1/categories/{category_id}/proposals/{proposal_id}/handoff")
    def proposal_handoff(proposal_id: UUID, ctx: Context = auth_dependency):
        from .handoff import read

        with scope(ctx) as s:
            return read(s, ctx, proposal_id)

    @app.get("/v1/categories/{category_id}/g0-definitions/{definition_id}")
    def g0_definition(definition_id: UUID, ctx: Context = auth_dependency):
        from .access import fail, installed

        with scope(ctx) as s:
            require_access(s, ctx, None)
            installed(s)
            row = (
                s.execute(
                    text(
                        "SELECT id,product_id,revision,sealed,source_proposal_id,"
                        "source_submission_id,source_proposal_revision,g0_decision_id "
                        "FROM definition_revisions WHERE id=:id AND sealed"
                    ),
                    {"id": definition_id},
                )
                .mappings()
                .first()
            )
            if not row:
                fail("NOT_FOUND", "definition_not_found", "定义不存在或不可读。", 404)
            specs = s.execute(
                text(
                    "SELECT id,key,parameter,value_type,value,lower,upper,text AS text_value,"
                    "unit,condition_note,method AS verification_method,acceptance_criterion,"
                    "item_status,availability,nature,modality,exceptions,applicable_variants,"
                    "source_refs,origin,writer_id,run_id,confirmed_by FROM definition_specs "
                    "WHERE definition_id=:id ORDER BY key"
                ),
                {"id": definition_id},
            ).mappings()
            return {**row, "specs": [dict(spec) for spec in specs]}
