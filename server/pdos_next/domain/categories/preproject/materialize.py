"""G0 orchestration through B3 writers, sharing the common command's Session."""

import json
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from pdos_next.core.models import Artifact
from pdos_next.core.models import ObjectAudience as Audience
from pdos_next.core.models import UploadedOriginal as Original
from pdos_next.domain.categories.products import definitions
from pdos_next.domain.categories.products.service import create_product, set_g0_targets
from pdos_next.domain.projects.service import create_project

from .category_models import KnowledgeEntry
from .models import ProjectOpenItem, ProposalSource


def audience(s, ctx, typ, subject_id, owner_id, people):
    for person in set(people):
        s.execute(
            insert(Audience)
            .values(
                id=uuid4(),
                tenant_id=ctx.tenant_id,
                category_id=ctx.category_id,
                object_type=typ,
                subject_id=subject_id,
                owner_id=owner_id,
                principal_id=person,
            )
            .on_conflict_do_nothing()
        )


def grant_review_sources(s, ctx, row, sub):
    for source in s.scalars(
        select(Artifact)
        .join(
            ProposalSource,
            (ProposalSource.source_id == Artifact.id)
            & (ProposalSource.tenant_id == Artifact.tenant_id),
        )
        .where(ProposalSource.proposal_id == row.id, ProposalSource.source_type == "original")
    ):
        audience(s, ctx, "artifact_versions", source.id, source.owner_id, [sub.reviewer_id])
        if source.original_id:
            original = s.get(Original, source.original_id)
            audience(
                s, ctx, "uploaded_originals", original.id, original.owner_id, [sub.reviewer_id]
            )


def grant_definition_sources(s, ctx, row, sub, definition, people, specs):
    """P231, P234: what the G0 definition stands on goes with it to the people G0 names.

    A definition is unreadable to anyone who cannot read its sources, so the named
    project owner would otherwise be unable to open the project they were given.
    That covers the sources it cites directly and those behind the facts its
    specification rows cite. Only the proposal owner's own material; the owner and
    the reviewer already read it.
    """
    from pdos_next.core.models import Claim
    from pdos_next.domain.categories.products.models import DefinitionSource

    named = set(people) - {row.owner_id, sub.reviewer_id}
    if not named:
        return
    facts = {
        UUID(ref["id"]) for spec in specs for ref in spec["source_refs"] if ref["type"] == "claim"
    }
    cited = set(
        s.scalars(
            select(DefinitionSource.artifact_id).where(
                DefinitionSource.tenant_id == ctx.tenant_id,
                DefinitionSource.definition_id == definition.id,
            )
        )
    )
    if facts:
        cited |= set(
            s.scalars(
                select(Claim.artifact_id).where(
                    Claim.tenant_id == ctx.tenant_id,
                    Claim.id.in_(facts),
                    Claim.status == "active",
                    Claim.human_owner_id == row.owner_id,
                    Claim.artifact_id.is_not(None),
                )
            )
        )
    if not cited:
        return
    for source in s.scalars(
        select(Artifact).where(
            Artifact.tenant_id == ctx.tenant_id,
            Artifact.id.in_(cited),
            Artifact.owner_id == row.owner_id,
            Artifact.visibility != "category",
        )
    ):
        if source.original_id:
            original = s.get(Original, source.original_id)
            if original.owner_id == source.owner_id and original.visibility != "category":
                audience(s, ctx, "uploaded_originals", original.id, original.owner_id, named)
        audience(s, ctx, "artifact_versions", source.id, source.owner_id, named)


def approve(s, ctx, row, sub, decision, *, provenance, baseline=None):
    from .schemas import ItemInput, Reference
    from .service import _version

    doc = sub.frozen_document
    from .derivation import calculation

    compared = (
        calculation(baseline, doc, proposal_id=row.id, revision=sub.revision) if baseline else None
    )
    people = {
        row.owner_id,
        sub.reviewer_id,
        decision.project_owner_id,
        *(UUID(d["owner_id"]) for d in decision.dispositions),
    }
    # P1-2 (P246): when the proposal has zero private sources, include active category
    # administrators and the category owner in read audience so the management cockpit sees
    # newly approved projects without ever widening private source visibility.
    read_audience = set(people)
    if getattr(row, "private_source_count", 0) == 0:
        from pdos_next.core.agent_records import TenantAdministrator
        from pdos_next.core.models import Category, Grant, Principal, now

        category = s.get(Category, ctx.category_id)
        if category and category.owner_id:
            read_audience.add(category.owner_id)
        for admin_id in s.scalars(
            select(Grant.principal_id)
            .join(
                Principal,
                (Principal.tenant_id == Grant.tenant_id) & (Principal.id == Grant.principal_id),
            )
            .join(
                TenantAdministrator,
                (TenantAdministrator.tenant_id == Grant.tenant_id)
                & (TenantAdministrator.principal_id == Grant.principal_id),
            )
            .where(
                Grant.tenant_id == ctx.tenant_id,
                Grant.category_id == ctx.category_id,
                Principal.kind == "human",
                Principal.active.is_(True),
                TenantAdministrator.active.is_(True),
                (Grant.expires_at.is_(None) | (Grant.expires_at > now())),
            )
        ):
            read_audience.add(admin_id)
    variant = None
    if decision.created_variant_id:
        from pdos_next.core.models import Product
        from pdos_next.domain.categories.products.variants import create_g0_variant

        product = s.get(Product, decision.created_product_id)
        variant = create_g0_variant(
            s, ctx, product, decision, owner_id=row.owner_id, visibility=row.effective_visibility
        )
        audience(s, ctx, "product_variants", variant.id, row.owner_id, read_audience)
    else:
        product = create_product(
            s,
            ctx,
            product_id=decision.created_product_id,
            owner_id=row.owner_id,
            name=decision.creation["product_name"],
            purpose=row.brief,
            visibility=row.effective_visibility,
            decision=decision,
            parent_product_id=row.baseline_product_id,
        )
        audience(s, ctx, "products", product.id, row.owner_id, read_audience)
    chosen = decision.creation.get("target_price_item_id")  # P251 / D819
    prices = [
        i["content"].get("target_price")
        for i in doc["items"]
        if i["kind"] == "commercial_target"
        and i["content"].get("target_price")
        and (chosen is None or i["item_id"] == chosen)
    ]
    price = prices[0] if prices else {}
    if price.get("as_of"):
        price = {**price, "as_of": date.fromisoformat(price["as_of"])}
    segments = {}
    for ref in sub.context_refs:
        if ref["type"] == "knowledge":
            entry = s.get(KnowledgeEntry, UUID(ref["id"]))
            if entry and entry.kind == "segment":
                segments[entry.lineage_id] = entry
    if variant is None:
        set_g0_targets(s, ctx, product, decision, price=price, segments=segments.values())
    specs, supplements = [], []
    for item in doc["items"]:
        if item["kind"] != "spec":
            continue
        spec = item["content"]
        specs.append(
            {
                "key": spec["key"],
                "parameter": spec["parameter"],
                "value_type": spec["value_type"],
                "availability": spec["availability"],
                "value": spec.get("value"),
                "lower": spec.get("lower"),
                "upper": spec.get("upper"),
                "text": spec.get("text_value"),
                "unit": spec.get("unit"),
                "tolerance": spec.get("tolerance"),
                "test_conditions": spec.get("test_conditions", []),
                "method": spec.get("verification_method"),
                "acceptance_criterion": spec.get("acceptance_criterion"),
                "nature": spec["nature"],
                "state": "proposed",
                "owner_id": spec.get("owner_id"),
                "reason": spec.get("reason") or "",
            }
        )
        specs[-1].update(
            {
                **{
                    key: spec.get(key)
                    for key in (
                        "parameter_id",
                        "parameter_version",
                        "item_status",
                        "condition_note",
                        "modality",
                    )
                },
                **{key: item.get(key) for key in ("origin", "writer_id", "run_id", "confirmed_by")},
                "exceptions": spec["exceptions"],
                "applicable_variants": spec["applicable_variants"],
                "source_refs": item["source_refs"],
                "receipt_id": decision.receipt_id,
            }
        )
        supplements.append(item)
    references = {
        json.dumps(r, sort_keys=True): r
        for r in doc["source_refs"]
        if r["type"] in {"artifact", "original"}
    }
    from pdos_next.domain.categories.products.models import DefinitionSpecRow

    definition = definitions.create_revision(
        s,
        ctx,
        product,
        owner_id=row.owner_id,
        revision=1,
        definition_id=decision.created_definition_id,
        decision=decision,
        fields={
            "variant_id": variant.id if variant else None,
            "derived_from_definition_id": UUID(baseline["id"]) if baseline else None,
            "derived_from_definition_revision": baseline["revision"] if baseline else None,
            "title": decision.creation["product_name"],
            "purpose": row.brief,
            "visibility": row.effective_visibility,
            "use_cases": [],
            "requirements": [],
            "constraints": [],
            "unknowns": [],
            "exclusions": [],
            "change_reason": decision.rationale,
        },
        spec_table=DefinitionSpecRow.__table__,
        specs=specs,
        sources=[
            {
                "artifact_id": UUID(ref["id"]),
                "source_revision": ref["version"],
                "line": ref["line"],
                "quote": ref["quote"],
                "spec_keys": [
                    i["content"]["key"]
                    for i in supplements
                    if any(
                        Reference.model_validate(source) == Reference.model_validate(ref)
                        for source in i["source_refs"]
                    )
                ],
            }
            for ref in references.values()
        ],
    )
    grant_definition_sources(s, ctx, row, sub, definition, people, specs)
    audience(s, ctx, "definition_revisions", definition.id, row.owner_id, read_audience)
    # Children are assembled while unsealed. The parent lock in the INSERT guards
    # makes sealing and concurrent additions mutually exclusive.
    s.execute(
        text(
            "UPDATE definition_revisions SET sealed=true,source_proposal_id=:proposal,"
            "source_submission_id=:submission,source_proposal_revision=:revision,"
            "g0_decision_id=:decision WHERE id=:id AND tenant_id=:tenant"
        ),
        {
            "proposal": row.id,
            "submission": sub.id,
            "revision": sub.revision,
            "decision": decision.id,
            "id": definition.id,
            "tenant": ctx.tenant_id,
        },
    )
    if variant:
        from pdos_next.domain.categories.products.variants import bind_g0_definition

        variant_revision = bind_g0_definition(
            s, ctx, variant, definition, baseline, decision, compared
        )
        audience(s, ctx, "variant_revisions", variant_revision.id, row.owner_id, read_audience)
    project = create_project(
        s,
        ctx,
        product,
        project_id=decision.created_project_id,
        owner_id=decision.project_owner_id,
        name=decision.creation["project_name"],
        purpose=row.brief,
        scope=row.brief,
        visibility=row.effective_visibility,
        definition_id=definition.id,
        definition_revision=1,
        decision=decision,
        variant_id=variant.id if variant else None,
    )
    # P55: a project's audience is exactly its current team (enforced by
    # require_project_team_audience), so the P246 management readers widen only the
    # product, definition and variant audiences above, not the project row.
    audience(s, ctx, "projects", project.id, project.owner_id, people)
    from pdos_next.domain.projects.team.service import register_g0

    # P55: the people this decision adds to the project audience become its team.
    team = register_g0(s, ctx, project, people, decision)
    # Walkthrough PM9: the proposal owner and the named project owner each learn that
    # the project exists and what is theirs to do next. The reviewer deciding now is
    # the operator and never hears about their own action (SQL rule).
    from pdos_next.domain.my_work.notifications import service as notifications

    for person, reason in {
        project.owner_id: "project.owner_named",
        row.owner_id: "proposal.approved",
    }.items():
        notifications.emit(
            s,
            ctx,
            person,
            "assigned",
            reason,
            project_id=project.id,
            kind="project",
            subject_id=project.id,
            latest={"g0_decision_id": str(decision.id)},
        )
    by_id = {i["item_id"]: i for i in doc["items"]}
    for disp in decision.dispositions:
        item = by_id[disp["subject_id"]]
        question = disp["subject_type"] == "question"
        raw_title = item["content"]["question" if question else "parameter"]
        readable_title = (
            raw_title
            if question or "（G0" in raw_title or "(G0" in raw_title
            else f"确定{raw_title}目标值（立项遗留）"
        )
        open_item = ProjectOpenItem(
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            product_id=product.id,
            project_id=project.id,
            kind=disp["kind"],
            title=readable_title,
            note=disp["note"],
            owner_id=UUID(disp["owner_id"]),
            due_date=date.fromisoformat(disp["due_date"]),
            status="assigned" if disp["kind"] == "task" else "open",
            g0_decision_id=decision.id,
            source_question_id=UUID(disp["subject_id"]) if question else None,
            source_spec_item_id=None if question else UUID(disp["subject_id"]),
        )
        s.add(open_item)
        s.flush([open_item])
        notifications.emit(
            s,
            ctx,
            UUID(disp["owner_id"]),
            "assigned",
            "g0.open_item.assigned",
            project_id=project.id,
            kind="project",
            subject_id=project.id,
            latest={"open_item_id": str(open_item.id), "title": readable_title},
        )
        if question:
            input_item = ItemInput(
                item_id=UUID(item["item_id"]),
                kind="question",
                content=item["content"],
                source_refs=[Reference.model_validate(ref) for ref in item["source_refs"]],
            )
            input_item.content = {**input_item.content, "status": "carried"}
            # Carrying is a human decision about state; it does not rewrite the
            # origin of the question's text or impersonate its original writer.
            carry_provenance = provenance
            if item["origin"] == "ai_draft":
                carry_provenance = {
                    "origin": item["origin"],
                    "writer_id": UUID(item["writer_id"]),
                    "run_id": UUID(item["run_id"]),
                    "confirmed_by": ctx.requester_id,
                    "prepared_candidate_id": None,
                }
            _version(s, ctx, row, input_item, decision.receipt_id, provenance=carry_provenance)
    s.flush()
    return team
