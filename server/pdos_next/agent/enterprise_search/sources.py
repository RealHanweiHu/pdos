"""Source projectors share one authoritative RLS relation for indexing and retrieval."""

from collections import defaultdict
from functools import lru_cache
from hashlib import sha256

from sqlalchemy import (
    Boolean,
    Text,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    select,
    text,
    tuple_,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID, array

from pdos_next.core.models import Artifact, OriginalSecurity, Product, UploadedOriginal
from pdos_next.domain.categories.preproject.category_models import KnowledgeCurrent, KnowledgeEntry


def bound_tenant():
    """Indexable narrowing from the server-established session, in addition to RLS."""
    return cast(func.nullif(func.current_setting("pdos.tenant_id", True), ""), UUID)


def prepare_read(session, source_types):
    # Correlated RLS plans exceed PostgreSQL's generic JIT cost threshold even
    # for small interactive reads. Keep this setting local to the transaction;
    # neither authority nor source predicates change, and it is done once/batch.
    transaction = session.get_nested_transaction() or session.get_transaction()
    if set(source_types) - {"artifact"} and (
        transaction is None or session.info.get("enterprise_no_jit") is not transaction
    ):
        session.execute(text("SET LOCAL jit=off"))
        session.info["enterprise_no_jit"] = (
            session.get_nested_transaction() or session.get_transaction()
        )


def _hash(value):
    return func.encode(func.sha256(func.convert_to(value, "UTF8")), "hex")


def catalog(source_types=None):
    from .schemas import SOURCE_TYPES

    return _catalog(tuple(sorted(set(SOURCE_TYPES if source_types is None else source_types))))


def retrieval_catalog(source_types):
    """New retrieval excludes unavailable/changed knowledge before all counts.

    Fixed citation history keeps its separate signed dependency recheck; a new
    retrieval must not silently reinterpret an old knowledge dependency version.
    """
    return _catalog(tuple(sorted(set(source_types))), retrieval="knowledge" in source_types)


@lru_cache(maxsize=1)
def _artifacts():
    a, o, security = Artifact, UploadedOriginal, OriginalSecurity
    return (
        select(
            literal("artifact").label("source_type"),
            a.id.label("source_id"),
            a.tenant_id,
            a.category_id,
            a.product_id,
            null().cast(UUID).label("project_id"),
            null().cast(UUID).label("proposal_id"),
            a.owner_id,
            a.revision.label("source_revision"),
            a.title,
            a.content_hash,
            a.content.label("body"),
            null().cast(JSONB).label("structured"),
            literal("untrusted").label("nature"),
            (
                (a.visibility != "category")
                | func.coalesce(Product.visibility != "category", False)
                | func.coalesce(o.visibility != "category", False)
            ).label("private"),
            a.original_id.is_not(None).label("customer_original"),
            literal(True, Boolean).label("is_current"),
            a.created_at,
            a.original_id,
            a.id.label("object_id"),
            case(
                (a.original_id.is_not(None), array([a.original_id])), else_=array([], type_=UUID)
            ).label("original_ids"),
            literal("current").label("read_basis_status"),
        )
        .outerjoin(Product, and_(Product.tenant_id == a.tenant_id, Product.id == a.product_id))
        .outerjoin(
            o,
            and_(
                o.tenant_id == a.tenant_id,
                o.id == a.original_id,
                o.category_id == a.category_id,
                o.product_id.is_not_distinct_from(a.product_id),
            ),
        )
        .outerjoin(
            security,
            and_(security.tenant_id == o.tenant_id, security.original_id == o.id),
        )
        .where(
            a.tenant_id == bound_tenant(),
            a.status == "active",
            a.category_id.is_not(None),
            a.product_id.is_(None) | Product.id.is_not(None),
            a.original_id.is_(None)
            | and_(
                o.id.is_not(None),
                o.status == "parsed",
                o.scan_status == "clean",
                security.source_state == "active",
                security.disposition == "active",
                security.current_request_id.is_not(None),
            ),
        )
        .cte("enterprise_readable_artifacts")
    )


def _knowledge():
    k, c = KnowledgeEntry, KnowledgeCurrent
    body = cast(k.content, Text)
    return (
        select(
            literal("knowledge").label("source_type"),
            k.id.label("source_id"),
            k.tenant_id,
            k.category_id,
            null().cast(UUID).label("product_id"),
            null().cast(UUID).label("project_id"),
            null().cast(UUID).label("proposal_id"),
            k.writer_id.label("owner_id"),
            k.version.label("source_revision"),
            func.coalesce(
                k.content["title"].astext, k.content["name"].astext, literal("品类知识 · ") + k.kind
            ).label("title"),
            _hash(body).label("content_hash"),
            body.label("body"),
            func.jsonb_build_object(
                "kind",
                k.kind,
                "origin",
                k.origin,
                "content",
                k.content,
                "source_refs",
                k.source_refs,
            )
            .cast(JSONB)
            .label("structured"),
            case((k.origin == "imported", "untrusted"), else_="structured").label("nature"),
            literal(False, Boolean).label("private"),
            literal(False, Boolean).label("customer_original"),
            (c.current_entry_id == k.id).label("is_current"),
            k.created_at,
            null().cast(UUID).label("original_id"),
            k.lineage_id.label("object_id"),
            array([], type_=UUID).label("original_ids"),
            literal("current").label("read_basis_status"),
        )
        .join(
            c,
            and_(
                c.tenant_id == k.tenant_id,
                c.category_id == k.category_id,
                c.lineage_id == k.lineage_id,
            ),
        )
        .where(k.tenant_id == bound_tenant(), c.status == "active", k.action != "withdraw")
    )


@lru_cache(maxsize=512)
def _catalog(source_types, retrieval=False):
    # Cache immutable SQL syntax. Every source, pointer and proof root is
    # evaluated under the caller's current RLS within the statement.
    from .business_sources import projectors
    from .knowledge_sources import retrieval_sources
    from .schemas import SOURCE_TYPES
    from .verified_knowledge import annotated_sources, published_rules

    selected = set(source_types)
    artifacts = _artifacts()
    if "knowledge" in selected:
        roots = _catalog(tuple(sorted(set(SOURCE_TYPES) - {"knowledge"})))
        knowledge = union_all(_knowledge(), published_rules(artifacts)).cte("native_knowledge")
        legacy = retrieval_sources(knowledge, artifacts).element.cte("verified_native_knowledge")
        proof_roots = union_all(select(roots), select(legacy)).cte("verified_fixed_roots")
        reviewed = annotated_sources(knowledge, proof_roots)
        if retrieval:
            reviewed = retrieval_sources(reviewed, artifacts)
        if selected == {"knowledge"}:
            return reviewed
        # Review proofs and legacy knowledge references apply only to knowledge.
        # Business rows already carry the authority of their native projectors.
        other_types = sorted(selected - {"knowledge"})
        branches = [select(reviewed), select(roots).where(roots.c.source_type.in_(other_types))]
    else:
        branches = [select(artifacts)] if "artifact" in selected else []
        branches.extend(projectors(artifacts, selected))
    suffix = sha256("|".join(source_types).encode()).hexdigest()[:16]
    prefix = "retrieval_sources_" if retrieval else "authoritative_sources_"
    return union_all(*branches).cte(prefix + suffix)


def select_sources(*, source_type=None, source_id=None, include_body=False, source_types=None):
    sources = catalog([source_type] if source_type else source_types)
    fields = [
        column for column in sources.c if include_body or column.key not in {"body", "structured"}
    ]
    query = select(*fields)
    if source_type is not None:
        query = query.where(sources.c.source_type == source_type)
    if source_id is not None:
        query = query.where(sources.c.source_id == source_id)
    return query


def identity_keys(source_types, identity):
    """Cheap index selectors, never a substitute for the final authority join."""
    from .business_sources import projectors

    selected = set(source_types)
    branches = projectors(None, selected, identity=identity)
    if "knowledge" in selected:
        from pdos_next.domain.knowledge.models import DesignRuleVersion

        branches.append(
            select(
                literal("knowledge").label("source_type"), DesignRuleVersion.id.label("source_id")
            ).where(
                DesignRuleVersion.tenant_id == bound_tenant(),
                DesignRuleVersion.rule_id == identity,
            )
        )
        branches.append(
            select(
                literal("knowledge").label("source_type"), KnowledgeEntry.id.label("source_id")
            ).where(
                KnowledgeEntry.tenant_id == bound_tenant(), KnowledgeEntry.lineage_id == identity
            )
        )
    return union_all(*branches) if branches else None


def _direct_scan_cover(session, direct, parameters=None):
    """Prove that following edges cannot add a scannable original in this snapshot."""
    from .models import SearchSource

    hinted = select(func.unnest(SearchSource.original_ids)).join_from(
        SearchSource, direct,
        and_(
            SearchSource.tenant_id == bound_tenant(),
            SearchSource.source_type == direct.c.source_type,
            SearchSource.source_id == direct.c.source_id,
        ),
    )
    # Every safe_originals result must identify a readable parsed original.
    # A direct index hit is already in the ordinary discovery union. If its
    # hints cover *all* such originals, additional edge or legacy discovery
    # cannot change the set that passes the live scan. Bound work for tenants
    # with large original collections and use the exact existing path there.
    limit = 32
    rows = session.execute(
        select(UploadedOriginal.id, UploadedOriginal.id.in_(hinted).label("hinted"))
        .where(UploadedOriginal.tenant_id == bound_tenant(), UploadedOriginal.status == "parsed")
        .limit(limit + 1),
        parameters,
    ).all()
    if len(rows) <= limit and all(row.hinted for row in rows):
        return {row.id for row in rows}
    return None


def dependency_originals(session, source_types, candidates, *, direct=None, parameters=None):
    """Possible scan targets, never authority: the final source query stays current."""
    from .models import SearchSource

    if direct is not None and session.info.get("read_snapshot"):
        covered = _direct_scan_cover(session, direct, parameters)
        if covered is not None:
            return covered
    keys = candidates.cte("potential_source_keys")
    rows = session.execute(
        select(keys.c.source_type, keys.c.source_id, SearchSource.original_ids)
        .select_from(keys)
        .outerjoin(SearchSource, and_(
            SearchSource.tenant_id == bound_tenant(),
            SearchSource.source_type == keys.c.source_type,
            SearchSource.source_id == keys.c.source_id,
        )),
        parameters,
    ).all()
    possible = {identity for row in rows if row.original_ids is not None
                for identity in row.original_ids}
    missing = [(row.source_type, row.source_id) for row in rows if row.original_ids is None]
    if missing:
        # Old/unindexed metadata uses the existing ordinary-authority discovery.
        # Cached IDs can only widen the scan check, never make a source readable:
        # safe_originals and the final current catalog validate the real root set.
        if parameters is not None and "keyword_authority" in parameters:
            # The exact keys are already known. Keep the legacy discovery
            # rules but never splice the entire graph into every projector.
            by_kind = defaultdict(list)
            for kind, identity in missing:
                by_kind[kind].append(identity)
            for kind, identities in by_kind.items():
                uncached = select(
                    literal(kind).label("source_type"),
                    func.unnest(cast(identities, ARRAY(UUID))).label("source_id"),
                ).cte("uncached_original_source_keys")
                possible.update(_authoritative_originals(session, [kind], uncached, parameters))
        else:
            uncached = select(keys).where(
                tuple_(keys.c.source_type, keys.c.source_id).in_(missing)
            ).cte("uncached_original_source_keys")
            possible.update(_authoritative_originals(session, source_types, uncached, parameters))
    return possible


def _authoritative_originals(session, source_types, keys, parameters):
    """Original discovery for rows without the derived scan-target hint."""
    from .business_sources import projectors

    artifact = catalog(["artifact"])
    branches = projectors(artifact, set(source_types), dependencies=keys)
    if "artifact" in source_types:
        branches.append(
            select(artifact.c.original_ids).join(
                keys,
                and_(keys.c.source_type == "artifact", keys.c.source_id == artifact.c.source_id),
            )
        )
    if "knowledge" in source_types:
        if parameters is not None and "review_roots" in parameters:
            from .family_reads import family_catalog

            knowledge = family_catalog("knowledge", True)
        else:
            knowledge = retrieval_catalog(["knowledge"])
        branches.append(
            select(knowledge.c.original_ids).join(
                keys,
                and_(keys.c.source_type == "knowledge", keys.c.source_id == knowledge.c.source_id),
            )
        )
    if not branches:
        return set()
    return {identity for values in session.scalars(union_all(*branches), parameters)
            for identity in values}
