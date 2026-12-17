"""Conversation permissions."""

from collections import defaultdict
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import String, cast, func, literal, select, union_all

from pdos_next.core.service import digest
from pdos_next.errors import DomainError


def scope_note_states(session, deps):
    """P32 for team notes: 停用、撤回或对本人不可读 hide; 修订、替代或过期 only annotate."""
    if not deps:
        return {}
    from datetime import UTC, datetime

    from pdos_next.domain.knowledge.scope_notes import reads

    now = datetime.now(UTC)
    heads = {str(row.note_id): row for row in reads.latest(
        session, list({UUID(item["id"]) for item in deps})).values()}
    result = {}
    for item in deps:
        head = heads.get(item["id"])
        if (head is None or head.lifecycle in {"retired", "withdrawn"}
                or reads.anchor_view(session, head)[1] is None
                or reads.flags(session, head, now=now) is None):
            result[digest(item)] = "hidden"
        elif (head.revision != item.get("version")
              or reads.state(head, now=now) != "active"):
            result[digest(item)] = "updated"
        else:
            result[digest(item)] = "current"
    return result

def _columns(kind, table):
    names = {"id", "tenant_id", "category_id", "product_id", "project_id", "owner_id",
             "revision", "version", "current_version", "status", "action", "reverted_at",
             "original_id", "scan_status", "active", "expires_at", "parameter_id"}
    # Actual persisted source edges are metadata, not business body projections.
    if kind in {"knowledge", "claim"}:
        names |= {"source_refs", "source_kind", "artifact_id", "snapshot_id", "source_revision"}
    if kind == "knowledge":
        names |= {"lineage_id"}
    if kind == "artifact":
        names |= {"content_hash"}
    if kind in {"configuration", "bom", "bom_line", "part"}:
        names |= {"sources", "required_source_read_set", "external_design_refs"}
    return [column for column in table.c if column.key in names]

def metadata(session, dependencies):
    """One UNION statement over a finite set of current ordinary RLS tables."""
    from pdos_next.core.models import Base

    from .conversation_acl import COMPUTED, TABLES

    grouped = defaultdict(set)
    for item in dependencies:
        if item["kind"] in COMPUTED:
            continue  # Checked by its own domain reader in _classify.
        if item["kind"] not in TABLES:
            continue  # A retired kind (D853 work_commitment): no row, so it reads hidden.
        grouped[item["kind"]].add(UUID(item["id"]))
    queries = []
    for kind, identities in sorted(grouped.items()):
        table = Base.metadata.tables[TABLES[kind]]
        identity = table.c.parameter_id if kind == "parameter" else table.c.id
        # A column key can be a ``quoted_name`` (builds.status), which ``literal`` leaves
        # untyped; PostgreSQL then cannot type that parameter inside jsonb_build_object.
        pairs = [part for col in _columns(kind, table)
                 for part in (literal(str(col.key), String), col)]
        pointers = {
            "knowledge": ("category_knowledge_current", "lineage_id", "lineage_id",
                          "current_version", "status"),
            "parameter": ("parameter_current", "parameter_id", "parameter_id",
                          "current_version", None),
            "proposal_item": ("proposal_items", "id", "id", "current_version", None),
            "work_task": ("work_task_currents", "task_id", "task_id", "revision", None),
            "external_wait": ("external_wait_currents", "wait_id", "wait_id", "revision", None),
        }
        if kind in pointers:
            target, own, other, revision, status = pointers[kind]
            pointer = Base.metadata.tables[target].alias("history_" + kind + "_pointer")
            condition = (pointer.c.tenant_id == table.c.tenant_id) & (
                pointer.c[other] == table.c[own])
            pairs.extend((literal("current_revision", String), select(pointer.c[revision])
                          .where(condition).correlate(table).scalar_subquery()))
            if status:
                pairs.extend((literal("current_status", String), select(pointer.c[status])
                              .where(condition).correlate(table).scalar_subquery()))
        queries.append(select(literal(kind).label("kind"), cast(identity, String).label("id"),
                              func.jsonb_build_object(*pairs).label("metadata")).where(
                                  identity.in_(identities)))
    if not queries:
        return {}
    queries[0] = queries[0].prefix_with("/* conversation_history_metadata */")
    rows = session.execute(union_all(*queries)).mappings().all()
    result = defaultdict(list)
    for row in rows:
        result[(row["kind"], row["id"])].append(dict(row["metadata"]))
    return result

def _available(kind, row):
    if row.get("status") in {"withdrawn", "quarantined", "deleted"}:
        return False
    if kind in {"connector", "mcp_grant"}:
        if row.get("active") is not True:
            return False
        if kind == "mcp_grant":
            from datetime import UTC, datetime
            expiry = row.get("expires_at")
            if not expiry or datetime.fromisoformat(expiry) <= datetime.now(UTC):
                return False
    if kind == "run" and row.get("reverted_at"):
        return False
    if kind == "original":
        return row.get("status") == "parsed" and row.get("scan_status") == "clean"
    if kind in {"artifact", "claim"}:
        return row.get("status") == "active"
    if kind == "snapshot":
        return row.get("status") in {"ok", "partial"}
    if kind == "knowledge" and (row.get("action") == "withdraw"
                                or row.get("current_status") == "withdrawn"):
        return False
    return True

def _expand(deps, rows):
    from .conversation_acl import _references, dependency

    extra = []
    for item in deps:
        for row in rows.get((item["kind"], item["id"]), []):
            if row.get("original_id"):
                extra.append(dependency("original", row["original_id"]))
            if item["kind"] == "knowledge":
                extra.extend(_references(row.get("source_refs", [])))
            if item["kind"] in {"configuration", "bom", "bom_line", "part"}:
                for field in ("sources", "required_source_read_set", "external_design_refs"):
                    extra.extend(_references(row.get(field, [])))
            if item["kind"] == "claim":
                if row.get("source_kind") == "artifact" and row.get("artifact_id"):
                    extra.append(dependency("artifact", row["artifact_id"],
                                            row.get("source_revision")))
                if row.get("source_kind") == "snapshot" and row.get("snapshot_id"):
                    extra.append(dependency("snapshot", row["snapshot_id"], 1))
    known = {digest(item) for item in deps}
    return [item for item in extra if digest(item) not in known]

def definition_edges(session, deps):
    """Fixed definition source edges; never quote/spec/BOM body reconstruction."""
    from pdos_next.domain.categories.products.models import DefinitionSource

    from .conversation_acl import dependency

    ids = {UUID(item["id"]) for item in deps if item["kind"] == "definition"}
    if not ids:
        return {}
    rows = session.execute(select(
        DefinitionSource.definition_id, DefinitionSource.artifact_id,
        DefinitionSource.source_revision,
    ).where(DefinitionSource.definition_id.in_(ids))).all()
    result = defaultdict(list)
    for row in rows:
        result[str(row.definition_id)].append(
            dependency("artifact", row.artifact_id, row.source_revision))
    return result

def mcp_access(session, targets):
    """Current grants and registered connector contract, with no transport/raw read.

    The credential *reference* is read only inside connector_binding; neither it,
    endpoints nor tool schema leave this function or enter the manifest/log.
    """
    from datetime import UTC, datetime

    from sqlalchemy import tuple_
    from sqlalchemy.orm import load_only

    from pdos_next.agent.subtasks.mcp_binding import connector_binding

    from .models import McpConnector, McpToolGrant

    if not targets:
        return {}
    rows = session.execute(select(McpConnector, McpToolGrant).join(
        McpToolGrant, (McpToolGrant.tenant_id == McpConnector.tenant_id)
        & (McpToolGrant.connector_id == McpConnector.id),
    ).where(tuple_(McpToolGrant.connector_id, McpToolGrant.tool).in_(
        {(UUID(item["connector_id"]), item["tool"]) for item in targets}
    )).options(
        load_only(McpConnector.id, McpConnector.key, McpConnector.endpoint,
                  McpConnector.secret_ref, McpConnector.tools, McpConnector.active),
        load_only(McpToolGrant.id, McpToolGrant.connector_id, McpToolGrant.tool,
                  McpToolGrant.active, McpToolGrant.expires_at, McpToolGrant.skill_key,
                  McpToolGrant.connector_binding_digest),
    )).all()
    valid = defaultdict(set)
    for connector, grant in rows:
        if (connector.active and grant.active and grant.expires_at > datetime.now(UTC)
                and grant.connector_binding_digest == connector_binding(connector, grant.tool)):
            valid[(str(connector.id), grant.tool)].add((str(grant.id), grant.skill_key))
    result = {}
    for item in targets:
        current = valid[(item["connector_id"], item["tool"])]
        expected = set(item.get("grant_ids", []))
        result[digest(item)] = bool(
            expected <= {identity for identity, _key in current} if expected else
            any(key in item.get("skill_keys", []) for _identity, key in current)
        )
    return result

@contextmanager
def owner_snapshot(session, consumer):
    """Project only for the immutable Run's actual requester; never change caller GUCs."""
    if consumer is None:
        yield session
        return
    from pdos_next.agent.domain_bindings.execution import check_run_binding, scope_for_run
    from pdos_next.agent.enterprise_search.assistant_sources import human_snapshot
    from pdos_next.core.service import Context
    from pdos_next.domain.categories.preproject.access import human

    from .models import AgentRun

    actual = session.get(AgentRun, consumer.id)
    if actual is None:
        raise DomainError("FORBIDDEN_SCOPE", "历史上下文未绑定实际本人运行。", 403)
    bound = scope_for_run(actual)
    check_run_binding(consumer, bound, for_write=False)
    transaction_scope = session.info.get("scope")
    if not transaction_scope or transaction_scope[:3] not in {
        (actual.tenant_id, actual.writer_id, actual.requester_id),
        (actual.tenant_id, actual.requester_id, actual.requester_id),
    }:
        raise DomainError("FORBIDDEN_SCOPE", "历史上下文请求者与实际运行不一致。", 403)
    if transaction_scope[3] not in (None, actual.category_id):
        raise DomainError("FORBIDDEN_SCOPE", "历史上下文品类与实际运行不一致。", 403)
    owner = Context(actual.tenant_id, actual.requester_id, actual.requester_id,
                    category_id=actual.category_id)
    if transaction_scope[1] == actual.requester_id:
        human(session, owner)
        yield session
        return
    with human_snapshot(session.get_bind(), bound) as reading:
        retained = reading.get(AgentRun, actual.id)
        check_run_binding(retained, bound, for_write=False)
        human(reading, owner)
        yield reading

def classify(session, access, *, consumer=None):
    with owner_snapshot(session, consumer) as reading:
        return _classify(reading, access)

def _classify(session, access):
    """Return per-origin state. Read body, filename, quote and raw JSON never occur here."""
    from pdos_next.agent.domain_bindings.project_history_metadata import states as project_states
    from pdos_next.agent.enterprise_search.assistant_sources import current
    from pdos_next.agent.enterprise_search.safety import safe_originals

    from .conversation_acl import unique

    deps = unique(item for manifest in access.values() for item in manifest["dependencies"])
    rows = metadata(session, deps)
    projects = project_states(session, unique(item for manifest in access.values()
                                              for item in manifest.get("projects", [])))
    mcp = mcp_access(session, unique(item for manifest in access.values()
                                   for item in manifest.get("mcp", [])))
    originals = {UUID(item["id"]) for item in deps if item["kind"] == "original"}
    safe = safe_originals(session, originals) if originals else set()
    citations = {str(index): item for index, item in enumerate(
        item for manifest in access.values() for item in manifest["citations"])}
    valid, missing = current(session, citations, with_body=False,
                             allow_updated=frozenset(citations)) if citations else ({}, {})
    notes = scope_note_states(session, [item for item in deps if item["kind"] == "scope_note"])
    citation_states = {digest(item): ("hidden" if key in missing else
                       "updated" if valid[key].get("updated") else "current")
                       for key, item in citations.items()}
    result = {}
    for identity, manifest in access.items():
        if manifest.get("unavailable"):
            result[identity] = "hidden"
            continue
        state = "current"
        for project in manifest.get("projects", []):
            current_state = projects[digest(project)]
            if current_state == "hidden":
                state = "hidden"
                break
            if current_state == "updated":
                state = "updated"
        if state == "hidden":
            result[identity] = state
            continue
        if any(not mcp[digest(item)] for item in manifest.get("mcp", [])):
            result[identity] = "hidden"
            continue
        for item in manifest["dependencies"]:
            if item["kind"] == "scope_note":
                found = notes[digest(item)]
                if found == "hidden":
                    state = "hidden"
                    break
                if found == "updated":
                    state = "updated"
                continue
            candidates = rows.get((item["kind"], item["id"]), [])
            readable = [row for row in candidates if _available(item["kind"], row)]
            if item["kind"] == "original" and UUID(item["id"]) not in safe:
                readable = []
            if not readable:
                state = "hidden"
                break
            versions = {row.get("revision", row.get("version", row.get("current_version")))
                        for row in readable}
            if item.get("version") is not None and item["version"] not in versions:
                state = "updated"
            if item.get("content_hash") and item["content_hash"] not in {
                row.get("content_hash") for row in readable
            }:
                state = "updated"
            if any(row.get("current_revision") not in (None, item.get("version"))
                   for row in readable) and item.get("version") is not None:
                state = "updated"
        for ref in manifest["citations"]:
            status = citation_states[digest(ref)]
            if status == "hidden":
                state = "hidden"
                break
            if status == "updated" and state != "hidden":
                state = "updated"
        result[identity] = state
    return result
