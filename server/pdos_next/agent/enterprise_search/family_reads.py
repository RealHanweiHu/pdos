"""Request-local native authority reads for the keyword page and citation batches."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache, wraps
from uuid import UUID as PyUUID

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    Text,
    any_,
    bindparam,
    column,
    func,
    literal,
    select,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from pdos_next.core.models import Grant
from pdos_next.domain.knowledge.assistant_models import KnowledgeAnswerReview
from pdos_next.errors import DomainError

from .business_sources import projectors
from .knowledge_sources import retrieval_sources
from .schemas import SOURCE_TYPES
from .snapshot_reads import collect, native_context
from .sources import _artifacts, _knowledge, bound_tenant
from .verified_knowledge import annotated_sources, published_rules

# Only metadata required by ranking, index health and one-hop relations crosses
# the query boundary. Bodies stay in their native projector.
PROOF = {
    "source_type": Text,
    "source_id": UUID,
    "tenant_id": UUID,
    "category_id": UUID,
    "source_revision": Integer,
    "content_hash": Text,
    "private": Boolean,
    "customer_original": Boolean,
    "original_ids": ARRAY(UUID),
}
PAGE = {
    **PROOF,
    "product_id": UUID,
    "project_id": UUID,
    "proposal_id": UUID,
    "object_id": UUID,
    "title": Text,
    "nature": Text,
    "is_current": Boolean,
    "read_basis_status": Text,
    "created_at": DateTime(timezone=True),
    "original_id": UUID,
    "knowledge_review": JSONB,
    "body_chars": Integer,
}


def recordset(name, fields):
    return (
        func.jsonb_to_recordset(bindparam(name, type_=JSONB))
        .table_valued(*(column(key, typ) for key, typ in fields.items()))
        .render_derived(name=name + "_rows", with_types=True)
    )


class _ReadChanged(DomainError):
    def __init__(self):
        super().__init__("SOURCE_STALE", "读取期间来源或授权已变化，请重新检索。")


def retry_changed_read(read):
    @wraps(read)
    def run(*args, **kwargs):
        for attempt in range(3):
            try:
                return read(*args, **kwargs)
            except _ReadChanged:
                if attempt == 2:
                    raise

    return run


@dataclass(frozen=True)
class ReadStamp:
    binding: tuple | None
    started_at: datetime
    expires_at: datetime | None


@contextmanager
def coherent_read(session):
    """Production reads use RR. Never combine different snapshots in other callers."""
    check = not session.info.get("read_snapshot")
    # Several native RLS predicates legitimately allocate the caller's xid.
    # Assign it before the first snapshot so our own read cannot simulate a commit.
    if check:
        session.scalar(select(func.pg_current_xact_id()))
    snapshot = func.pg_current_snapshot().cast(Text)
    # A readable category exposes its grants under ordinary RLS. Grant expiry
    # uses statement time, unlike MVCC revocation, so fence that boundary too.
    deadline = (
        select(func.min(Grant.expires_at))
        .where(
            Grant.tenant_id == bound_tenant(),
            Grant.expires_at > func.statement_timestamp(),
        )
        .scalar_subquery()
    )
    scope = session.info.get("scope")
    # Check the database-bound identity even when a caller changes its role or
    # GUCs inside the same SQLAlchemy transaction. Only an ordinary Human RR
    # transaction may reuse the immediately preceding page's projection.
    reuse = not check and scope and scope[1] == scope[2]

    context = native_context() if reuse else literal(None, Text)
    before, started_at, expires_at, binding = session.execute(
        select(snapshot, func.statement_timestamp(), deadline, context)
    ).one()
    key = (session.get_transaction(), tuple(binding)) if binding else None
    yield ReadStamp(key, started_at, expires_at)
    if check or expires_at is not None:
        after, end = session.execute(select(snapshot, func.clock_timestamp())).one()
        if (check and after != before) or (expires_at is not None and end >= expires_at):
            raise _ReadChanged()


ARTIFACT_ROOT = {
    "tenant_id": UUID,
    "category_id": UUID,
    "source_id": UUID,
    "source_revision": Integer,
    "content_hash": Text,
    "original_id": UUID,
    "private": Boolean,
    "customer_original": Boolean,
}


@lru_cache(maxsize=1)
def _artifact_relation():
    return recordset("artifact_roots", ARTIFACT_ROOT)


@lru_cache(maxsize=1)
def _artifact_query():
    source = _artifacts()
    rows = select(*(source.c[k] for k in ARTIFACT_ROOT)).subquery()
    return select(func.to_jsonb(rows.table_valued())).limit(_SHARED_ROOT_LIMIT + 1)


_SHARED_ROOT_LIMIT = 512


def family_parameters(session, families):
    parameters = review_parameters(session, families)
    if len(families) > 1:
        # Share compact roots only while the bind stays small. Larger collections
        # use the exact same RLS relation directly in each native statement.
        roots = list(session.scalars(_artifact_query()))
        if len(roots) <= _SHARED_ROOT_LIMIT:
            parameters["artifact_roots"] = roots
    return parameters


@lru_cache(maxsize=2)
def _native_knowledge(artifacts):
    return _knowledge().union_all(published_rules(artifacts)).cte("native_knowledge")


@lru_cache(maxsize=32)
def family_catalog(kind, retrieval=False, shared=False):
    if kind == "artifact":
        return _artifacts()
    artifacts = _artifact_relation() if shared else _artifacts()
    if kind != "knowledge":
        branches = projectors(artifacts, {kind}, family_read=True)
        return union_all(*branches).cte("enterprise_family_" + kind)
    reviewed = annotated_sources(_native_knowledge(artifacts), recordset("review_roots", PROOF))
    return retrieval_sources(reviewed, artifacts) if retrieval else reviewed


@lru_cache(maxsize=1)
def _review_keys():
    review = KnowledgeAnswerReview
    refs = func.jsonb_array_elements(review.source_proof).table_valued(column("value", JSONB))
    return (
        select(refs.c.value["source_type"].astext, refs.c.value["source_id"].astext)
        .distinct()
        .select_from(review)
        .join(refs, literal(True))
        .where(
            review.tenant_id == bound_tenant(),
            review.subject_kind.in_(("category", "rule")),
        )
    )


@lru_cache(maxsize=32)
def _proof_query(kind):
    # The flat review proof may itself name a native knowledge version. Its
    # original dependencies must still match, without recursing into reviews.
    root = (
        retrieval_sources(_native_knowledge(_artifacts()), _artifacts())
        if kind == "knowledge"
        else family_catalog(kind)
    )
    facts = (
        select(*(root.c[key] for key in PROOF))
        .where(root.c.source_id == any_(bindparam("root_ids", type_=ARRAY(UUID))))
        .subquery()
    )
    return select(func.to_jsonb(facts.table_valued()))


def review_parameters(session, families):
    if "knowledge" not in families:
        return {}
    keys = {}
    for kind, identity in session.execute(_review_keys()):
        if kind in SOURCE_TYPES and identity:
            try:
                keys.setdefault(kind, set()).add(PyUUID(identity))
            except ValueError:
                pass  # An invalid proof has no matching authoritative root.
    roots = []
    for kind, identities in keys.items():
        roots.extend(session.scalars(_proof_query(kind), {"root_ids": list(identities)}))
    return {"review_roots": roots}


@lru_cache(maxsize=64)
def _page_query(kind, scope_fields, shared):
    source = family_catalog(kind, True, shared=shared)
    fields = {
        "body_chars": func.length(source.c.body),
        "knowledge_review": source.c.structured["knowledge_review"],
    }
    facts = select(
        *(fields.get(key, source.c.get(key)).label(key) for key in PAGE),
        source.c.owner_id,
        source.c.structured["source_refs"].label("source_refs"),
    )
    for key in scope_fields:
        facts = facts.where(source.c[key] == bindparam("keyword_" + key, type_=UUID))
    rows = facts.subquery()
    return select(func.to_jsonb(rows.table_valued()))


def page_authority(session, families, scope, parameters, edge_queries):
    scope_fields = tuple(sorted(key for key, value in scope.items() if value is not None))

    def read(connection, kind, _as_of):
        statement = (
            edge_queries[kind]
            if kind in edge_queries
            else _page_query(kind, scope_fields, "artifact_roots" in parameters)
        )
        return kind, list(connection.scalars(statement, parameters))

    rows = []
    edges = []
    for kind, facts in collect(session, [*edge_queries, *families], read):
        if kind in edge_queries:
            edges.extend(facts)
        else:
            rows.extend(facts)
    if edge_queries:
        parameters["keyword_edges"] = edges
    return rows


def remember_page(session, stamp, facts, result, as_of):
    if not stamp or not stamp.binding:
        return
    needed = {(item["source_type"], item["source_id"]) for item in result["items"]}
    rows = {}
    for fact in facts:
        kind, identity = fact["source_type"], fact["source_id"]
        # The retrieval projector additionally reduces knowledge dependencies.
        # Its output is not the raw citation authority for historical knowledge.
        if kind == "knowledge" or (kind, identity) not in needed:
            continue
        row = {k: v for k, v in fact.items() if k != "body_chars"}
        for field in (
            "source_id",
            "tenant_id",
            "category_id",
            "product_id",
            "project_id",
            "proposal_id",
            "owner_id",
            "original_id",
            "object_id",
        ):
            row[field] = PyUUID(row[field]) if row[field] is not None else None
        row["original_ids"] = [PyUUID(v) for v in row["original_ids"]]
        row["created_at"] = datetime.fromisoformat(row["created_at"])
        row["as_of"] = as_of
        rows[(kind, row["source_id"])] = row
    session.info["enterprise_issued_page"] = (stamp, rows)


def take_page(session, stamp, keys):
    previous = session.info.pop("enterprise_issued_page", None)
    if not previous or not stamp or not stamp.binding:
        return {}
    saved, rows = previous
    if saved.binding != stamp.binding or (
        saved.expires_at is not None and stamp.started_at >= saved.expires_at
    ):
        return {}
    return {key: row for key, row in rows.items() if key in keys}
