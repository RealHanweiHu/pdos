"""Frozen historical dependencies, checked in batches without replaying READs.

Only persisted server READ results supply identities. The manifest is a list of
dependencies, never an ACL copy: every send checks ordinary current RLS again.
Content/version movement annotates the next history view, not the frozen view."""

from copy import deepcopy
from uuid import UUID

from sqlalchemy import cast, func, literal, select
from sqlalchemy.dialects.postgresql import JSONPATH

from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .conversation_permissions import (
    _available as _available,
)
from .conversation_permissions import (
    _classify as _classify,
)
from .conversation_permissions import (
    _columns as _columns,
)
from .conversation_permissions import (
    _expand as _expand,
)
from .conversation_permissions import (
    classify as classify,
)
from .conversation_permissions import (
    definition_edges as definition_edges,
)
from .conversation_permissions import (
    mcp_access as mcp_access,
)
from .conversation_permissions import (
    metadata as metadata,
)
from .conversation_permissions import (
    owner_snapshot as owner_snapshot,
)
from .conversation_permissions import (
    scope_note_states as scope_note_states,
)

VERSION = "conversation-access/v1"

ASSISTANT = frozenset({
    "assistant.search", "assistant.materials.read", "assistant.extract",
    "assistant.citations.read", "assistant.compare", "assistant.passage.read",
    "assistant.comparison.read",
})

CATEGORY = frozenset({"category.read", "category.list", "category.knowledge.list",
                      "category.competitors.list", "category.parameters.list"})

OBJECTS = frozenset({"proposal.read", "proposal.items.read", "product.baseline.read",
                     "platform.read", "calc.spec_compare", "calc.derivation_diff"})

PROJECT = {
    "build.read": "build",
    "build.lot.read": "lot",
    "build.sample.read": "sample",
    "quality.issue.read": "issue_version",
    "test.run.read": "test_version",
    "work.task.read": "work_task",
    "work.external_wait.read": "external_wait",
}

PROJECT_VIEWS = frozenset({"work.plan.read"})

EVIDENCE = frozenset({
    "evidence.search", "evidence.extract", "evidence.artifact.read",
    "analysis.bom.compare", "analysis.readings.stats",
    "analysis.cpk.compute", "analysis.tolerance.stackup", "analysis.what_if.simulate",
    "category.market_table.preview",
})

RESEARCH = frozenset({"research.search", "research.read", "research.fanout"})

MCP = frozenset({"mcp.tools.list", "mcp.read", "mcp.result.read"})

PURE = frozenset({"calc.cost_subtotal", "calc.market_size", "calc.opportunity_score",
                  "calc.price_band"})

OTHER = frozenset({"conversation.history", "result.read", "skill.load", "memory.search"})

CURRENT_ONLY = frozenset({
    "work.specification.read", "work.reference.checklist.read", "project.team.read",
    # P226: stage, health, slip and open issues move daily; a later turn reads them again.
    "project.status.read",
    # D806: trials, tasks and mold-maker waits change often; a later turn reads them again.
    "project.tooling_progress.read",
    # D814: a change moves through approval, implementation and closure; read it again.
    "project.changes.read",
    # D814: a new estimate or a changed price makes the last one stale; read it again.
    "project.cost.read",
    # P149: supplier commitments change often; a later turn reads them again.
    "supply.commitment.read",
    # D675: personal cross-project attention changes continuously; a later turn reads live state.
    "my_work.read",
    # P220: live external DingTalk personal workspace reads; never frozen as internal ACL copy.
    "dingtalk.todos.read", "dingtalk.calendar.read", "dingtalk.directory.read",
})

FACADES = frozenset({"workspace.inspect", "workspace.search"})

READ_TOOLS = (ASSISTANT | CATEGORY | OBJECTS | PROJECT.keys() | PROJECT_VIEWS | EVIDENCE
              | RESEARCH | MCP | PURE | OTHER | CURRENT_ONLY | FACADES)

TABLES = {
    "category": "categories", "product": "products", "proposal": "proposals",
    "proposal_item": "proposal_items", "definition": "definition_revisions",
    "variant": "product_variants", "knowledge": "category_knowledge_entries",
    "parameter": "parameter_versions", "artifact": "artifact_versions", "claim": "claims",
    "snapshot": "public_web_snapshots", "original": "uploaded_originals",
    "platform": "platforms", "platform_link": "platform_product_links",
    "configuration": "engineering_configurations", "bom": "bom_revisions",
    "bom_line": "bom_lines", "part": "parts", "build": "builds",
    "lot": "build_lots", "sample": "sample_units", "issue_version": "quality_issue_versions",
    "test_version": "verification_run_versions", "project": "projects",
    "receipt": "action_receipts", "run": "agent_runs", "connector": "mcp_connectors",
    "mcp_grant": "mcp_tool_grants",
    "plan": "plan_revisions", "plan_task": "project_tasks",
    "work_task": "work_task_versions",
    "external_wait": "external_wait_versions",
    "project_status_update": "project_status_updates", "project_open_item": "project_open_items",
    "project_governance": "project_governance_events", "release_package": "release_packages",
    "release_decision": "release_decisions", "release_exception": "release_exception_decisions",
}

# `work_commitment` stays accepted in retained project contexts written before D853: it has no
# table any more, so `conversation_permissions.metadata` finds nothing and the answer reads hidden.
PROJECT_REFERENCES = frozenset({
    "project", "plan", "plan_task", "work_task", "work_commitment", "project_status_update",
    "project_open_item", "project_governance", "release_package", "release_decision",
    "release_exception", "definition",
})

REFERENCE_KINDS = {"artifact": "artifact", "original": "artifact", "claim": "claim",
                   "knowledge": "knowledge", "parameter": "parameter",
                   "definition": "definition", "snapshot": "snapshot"}

COMPUTED = frozenset({"scope_note"})

def scope_note_dependencies(items):
    """Team notes a Run carried or got back (IDs and revisions only; D481, D514)."""
    return [dependency("scope_note", item["note_id"], item.get("revision"))
            for item in items or [] if isinstance(item, dict) and item.get("note_id")]

def _id(value):
    return str(UUID(str(value)))

def dependency(kind, identity, version=None):
    value = {"kind": kind, "id": _id(identity)}
    if type(version) is int:
        value["version"] = version
    return value

def _references(value):
    """Registered internal domain projections only; never external MCP JSON."""
    if isinstance(value, list):
        for child in value:
            yield from _references(child)
    elif isinstance(value, dict):
        if {"type", "id", "version"} <= value.keys() and value["type"] in REFERENCE_KINDS:
            yield dependency(REFERENCE_KINDS[value["type"]], value["id"], value["version"])
        elif {"artifact_id", "expected_revision"} <= value.keys():
            yield dependency("artifact", value["artifact_id"], value["expected_revision"])
        if value.get("parameter_id") and value.get("parameter_version"):
            yield dependency("parameter", value["parameter_id"], value["parameter_version"])
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from _references(child)

def project_context(binding, run):
    """Only a carried server-owned project projection can add these dependencies."""
    if not isinstance(binding, dict) or binding.get("kind") not in {
        "project-current-facts/v1", "project-current-facts/v2",
    }:
        raise ValueError("Unknown retained project context")
    for key in ("tenant_id", "category_id", "product_id", "project_id", "requester_id"):
        if binding.get(key) != str(getattr(run, key)):
            raise ValueError("Project context does not belong to the retained Run")
    deps = [dependency("project", binding["project_id"]),
            dependency("product", binding["product_id"])]
    for ref in binding.get("source_proof", []):
        source = dependency("artifact", ref["artifact_id"], ref["expected_revision"])
        if ref.get("content_hash"):
            source["content_hash"] = ref["content_hash"]
        deps.append(source)
    for ref in binding.get("references", []):
        if ref.get("kind") not in PROJECT_REFERENCES:
            raise ValueError("Unregistered project reference")
        # PlanTask itself has no revision column; its fixed PlanRevision is
        # independently referenced. Do not invent a task revision from its plan.
        deps.append(dependency(ref["kind"], ref["id"],
                               None if ref["kind"] == "plan_task" else ref.get("revision")))
        if ref.get("receipt_id"):
            deps.append(dependency("receipt", ref["receipt_id"]))
    snapshot = binding.get("metadata_snapshot")
    context = None
    if binding["kind"] == "project-current-facts/v2" and not isinstance(snapshot, dict):
        raise ValueError("Missing retained project pointer snapshot")
    if snapshot is not None:
        if snapshot.get("version") != "project-current-metadata/v1":
            raise ValueError("Unknown retained project pointer snapshot")
        # D853: snapshots stopped carrying "task_commitments"; older ones keep theirs.
        for key in ("tasks", "task_commitments"):
            if key == "task_commitments" and key not in snapshot:
                continue
            if (not isinstance(snapshot.get(key), dict)
                    or not isinstance(snapshot[key].get("items"), list)
                    or type(snapshot[key].get("has_more")) is not bool):
                raise ValueError("Incomplete retained project pointer snapshot")
        if not {"project_revision", "current_plan_id"} <= snapshot.keys():
            raise ValueError("Missing retained project pointer")
        context = {"project_id": binding["project_id"], "metadata_snapshot": deepcopy(snapshot)}
    return deps, context

def _object_dependencies(name, args, value):
    for field, kind in (("product_id", "product"), ("proposal_id", "proposal"),
                        ("variant_id", "variant"), ("definition_id", "definition")):
        if args.get(field):
            yield dependency(kind, args[field], args.get("definition_revision")
                             if kind == "definition" else None)
    if name == "calc.spec_compare":
        for subject in value.get("subjects", []):
            if subject.get("type") in {"product", "proposal", "competitor"}:
                kind = "knowledge" if subject["type"] == "competitor" else subject["type"]
                yield dependency(kind, subject["id"],
                                 subject.get("revision", subject.get("version")))
            if subject.get("definition_id"):
                yield dependency("definition", subject["definition_id"],
                                 subject.get("definition_revision"))
            if subject.get("baseline_definition_id"):
                yield dependency("definition", subject["baseline_definition_id"],
                                 subject.get("baseline_definition_revision"))
    # Typed comparison selectors contain several independently readable objects.
    for field in ("subjects", "baseline", "proposed", "three_way"):
        nested = args.get(field)
        stack = nested if isinstance(nested, list) else [nested]
        for node in stack:
            if not isinstance(node, dict):
                continue
            if field == "three_way":
                stack.extend(child for child in node.values() if isinstance(child, dict))
            for key, kind in (("product_id", "product"), ("proposal_id", "proposal"),
                              ("variant_id", "variant"), ("definition_id", "definition")):
                if node.get(key):
                    yield dependency(kind, node[key], node.get("definition_revision"))
            if node.get("type") in {"product", "proposal", "competitor"} and node.get("id"):
                yield dependency("knowledge" if node["type"] == "competitor" else node["type"],
                                 node["id"], node.get("revision"))
    if name == "proposal.read":
        yield dependency("proposal", value.get("id", args["proposal_id"]), value.get("revision"))
    if name.startswith("proposal."):
        for item in value.get("items", []):
            if item.get("item_id"):
                yield dependency("proposal_item", item["item_id"], item.get("version"))
    if name == "platform.read":
        for item in value.get("items", []):
            yield dependency("platform", item["id"])
            for link in item.get("links", []):
                yield dependency("platform_link", link["id"], link.get("version"))
                yield dependency("product", link["product_id"])
                if link.get("variant_id"):
                    yield dependency("variant", link["variant_id"])
    if name == "product.baseline.read":
        definition = value.get("definition")
        if definition:
            yield dependency("definition", definition["id"], definition.get("revision"))
        # Native block DTOs have fixed configuration/BOM/part identity fields.
        def blocks(node):
            if isinstance(node, list):
                for child in node:
                    yield from blocks(child)
            elif isinstance(node, dict):
                if isinstance(node.get("configuration"), dict):
                    config = node["configuration"]
                    yield dependency("configuration", config["id"], config.get("revision"))
                for field, kind in (("configuration_id", "configuration"), ("bom_id", "bom"),
                                    ("part_id", "part"), ("bom_line_id", "bom_line")):
                    if node.get(field):
                        yield dependency(kind, node[field])
                for child in node.values():
                    if isinstance(child, (dict, list)):
                        yield from blocks(child)
        yield from blocks(value.get("blocks", {}))
    yield from _references(value)

def collect_call(name, args, value, run):
    """Return exact known dependencies; unknown tools are explicitly unverified."""
    if name in FACADES:
        from pdos_next.agent.domain_bindings.primitive_facades import unwrap_facade_request

        if not isinstance(args, dict):
            return [], [], True
        try:
            target, inner_args = unwrap_facade_request(name, args)
        except DomainError:
            return [], [], True
        return collect_call(target, inner_args, value, run)
    deps, citations, unverified = [], [], name not in READ_TOOLS or name in CURRENT_ONLY
    if not isinstance(value, dict):
        return deps, citations, True
    if name in ASSISTANT:
        # Search/materials issue complete fixed metadata rows. Other assistant
        # results refer to those CIDs; all root calls are collected together.
        for item in value.get("items", []):
            if (isinstance(item, dict)
                    and {"source_type", "source_id", "citation_id"} <= item.keys()):
                citations.append(deepcopy(item))
    elif name in CATEGORY:
        if name in {"category.read", "category.list"}:
            for item in value.get("items", [value]):
                deps.append(dependency("category", item["id"], item.get("revision")))
        elif name == "category.parameters.list":
            deps.extend(dependency("parameter", item["parameter_id"], item["version"])
                        for item in value.get("items", []))
        else:
            deps.extend(dependency("knowledge", item["id"], item.get("version"))
                        for item in value.get("items", []))
            deps.extend(_references(value))
    elif name in OBJECTS:
        deps.extend(_object_dependencies(name, args, value))
    elif name in PROJECT:
        if value.get("project_id"):
            deps.append(dependency("project", value["project_id"]))
        for item in value.get("items", []):
            deps.append(dependency(PROJECT[name], item.get("version_id", item["id"]),
                                   item.get("revision")))
            for field, kind in (("project_id", "project"), ("build_id", "build"),
                                ("lot_id", "lot")):
                if item.get(field):
                    deps.append(dependency(kind, item[field]))
    elif name in PROJECT_VIEWS:
        if value.get("project_id"):
            deps.append(dependency("project", value["project_id"], value.get("project_revision")))
        if value.get("product_id"):
            deps.append(dependency("product", value["product_id"]))
        if value.get("plan_id"):
            deps.append(dependency("plan", value["plan_id"], value.get("plan_revision")))
        for item in value.get("items", []):
            if item.get("id"):
                deps.append(dependency("plan_task", item["id"]))
    elif name in {
        "project.team.read", "project.status.read", "project.tooling_progress.read",
        "project.changes.read", "project.cost.read",
    }:
        if value.get("project_id"):
            deps.append(dependency("project", value["project_id"]))
        if value.get("product_id"):
            deps.append(dependency("product", value["product_id"]))
    elif name in EVIDENCE:
        deps.extend(_references(run.read_sources))
        if name == "evidence.search":
            deps.extend(dependency("artifact", item["artifact_id"], item.get("revision"))
                        for item in value.get("items", []))
        elif name.startswith("analysis."):
            for item in value.get("sources", []):
                if isinstance(item, dict) and item.get("artifact_id"):
                    dep = dependency("artifact", item["artifact_id"], item.get("revision"))
                    if item.get("sha256"):
                        dep["content_hash"] = item["sha256"]
                    deps.append(dep)
        elif name == "category.market_table.preview" and value.get("artifact_id"):
            deps.append(
                dependency("artifact", value["artifact_id"], value.get("artifact_revision"))
            )
    elif name in MCP:
        if name == "mcp.read" and args.get("connector_id"):
            deps.append(dependency("connector", args["connector_id"]))
        items = value.get("tools", []) if name == "mcp.tools.list" else [value]
        for item in items:
            if item.get("connector_id"):
                deps.append(dependency("connector", item["connector_id"],
                                       item.get("connector_revision")))
            for identity in item.get("grant_ids", []):
                deps.append(dependency("mcp_grant", identity,
                                       item.get("grant_versions", {}).get(identity)))
            if item.get("grant_id"):
                deps.append(dependency("mcp_grant", item["grant_id"], item.get("grant_revision")))
    elif name in RESEARCH:
        # Private snapshots live under this exact originating Run; published
        # snapshots are separately captured from registered child read bindings.
        deps.append(dependency("run", run.id))
    elif name == "memory.search":
        # Recalled cards come from the owner's earlier Runs; each origin stays a root.
        deps.extend(dependency("run", item["run_id"]) for item in value.get("items", [])
                    if isinstance(item, dict) and item.get("run_id"))
        # D514: a returned team note card is a dependency of this answer (P32).
        deps.extend(scope_note_dependencies(value.get("scope_notes")))
    elif name in PURE:
        # References in pure arithmetic are model inputs, not issued provenance.
        # Their actual READs are collected independently; do not mint new roots.
        pass
    return deps, citations, unverified

def unique(items):
    return list({digest(item): item for item in items}.values())

def manifests(session, runs, *, ancestors=None, consumer=None):
    with owner_snapshot(session, consumer) as reading:
        return _manifests(reading, runs, ancestors=ancestors)

def _manifests(session, runs, *, ancestors=None):
    """Build once from actual immutable ledgers, without any read adapter call."""
    from .models import AgentRun, AgentToolCall

    requested = {str(run.id) for run in runs}
    by_run = {str(run.id): run for run in (ancestors if ancestors is not None else runs)}
    result = {identity: {"version": VERSION, "run_id": identity, "dependencies": [],
                         "citations": [], "unverified": [], "prepared": False,
                         "research": [], "history_runs": [], "inherited": [], "mcp": [],
                         "projects": [], "project_dependencies": [], "project_unavailable": False}
              for identity in by_run}
    calls = session.execute(select(
        AgentToolCall.id, AgentToolCall.run_id, AgentToolCall.tool, AgentToolCall.state,
        AgentToolCall.receipt_id, AgentToolCall.execution_binding, AgentToolCall.result,
    ).where(AgentToolCall.run_id.in_([run.id for run in by_run.values()]))
    ).mappings().all() if by_run else []
    frozen = session.execute(select(
        AgentRun.id,
        AgentRun.versions["proposal_context"]["references"].label("proposal_refs"),
        AgentRun.versions["work_state"]["citations"].label("citations"),
        AgentRun.versions["work_state_access"].label("state_access"),
        AgentRun.versions["work_state_access_digest"].astext.label("state_access_digest"),
        AgentRun.versions["conversation_access"].label("history_access"),
        AgentRun.versions["project_current_context"].label("project_context"),
        AgentRun.versions["memory_usage"]["scope_notes"].label("scope_notes"),
        func.jsonb_path_exists(AgentRun.versions["context_snapshots"], cast(literal(
            '$.*.fields[*] ? (@ == "project")'), JSONPATH)).label("project_carried"),
        func.jsonb_path_query_array(AgentRun.versions["conversation_memory"], cast(literal(
            '$.turns[*] ? (@.outcome_state != "hidden").run_id'), JSONPATH)).label("history_runs"),
    ).where(AgentRun.id.in_([run.id for run in by_run.values()]))
    ).mappings().all() if by_run else []
    for row in frozen:
        value = result[str(row["id"])]
        value["dependencies"].extend(_references(row["proposal_refs"] or []))
        # D514: team notes this Run carried in its envelope or got back from memory.search.
        value["dependencies"].extend(scope_note_dependencies(row.get("scope_notes")))
        value["inherited"].extend(row["citations"] or [])
        state_access = row.get("state_access") or {}
        if state_access and digest(state_access) != row.get("state_access_digest"):
            value["unavailable"] = True
        elif state_access:
            for source, carried in state_access.items():
                value["dependencies"].append(dependency("run", source))
                for key in ("dependencies", "citations", "mcp", "projects",
                            "project_dependencies"):
                    value[key].extend(deepcopy(carried.get(key, [])))
                value["project_unavailable"] |= carried.get("project_unavailable", False)
                if carried.get("unavailable"):
                    value["unavailable"] = True
        historical = row.get("history_access")
        if historical is not None:
            for origin, carried in historical.items():
                value["dependencies"].append(dependency("run", origin))
                value["dependencies"].extend(deepcopy(carried["dependencies"]))
                value["citations"].extend(deepcopy(carried["citations"]))
                value["mcp"].extend(deepcopy(carried.get("mcp", [])))
                value["projects"].extend(deepcopy(carried.get("projects", [])))
                value["project_dependencies"].extend(
                    deepcopy(carried.get("project_dependencies", [])))
                value["project_unavailable"] |= carried.get("project_unavailable", False)
                if carried.get("unavailable"):
                    value["unavailable"] = True
        else:
            # Legacy runs freeze actual visible history IDs, even when the model
            # made no READ of its own. Do not substitute all ancestors.
            value["history_runs"].extend(row.get("history_runs") or [])
    frozen_by_id = {str(row["id"]): row for row in frozen}
    project_root_cache = {}

    def project_roots(identity, seen):
        # Older frozen conversation_access did not contain project facts. Repair
        # only from the exact originating Run's retained server projection;
        # never replace frozen source roots with a new adapter/READ result.
        row = frozen_by_id.get(identity)
        if identity in seen:
            return [], [], True
        if row is None:
            return [], [], False
        if identity in project_root_cache:
            return project_root_cache[identity]
        deps, projects, unavailable = [], [], False
        if row.get("project_carried") and row.get("project_context") is not None:
            try:
                deps, context = project_context(row["project_context"], by_run[identity])
                if context:
                    projects.append(context)
            except (KeyError, TypeError, ValueError, AttributeError):
                unavailable = True
        carried = row.get("history_access")
        origins = carried.keys() if carried is not None else row.get("history_runs") or []
        for origin in origins:
            inherited_deps, inherited_projects, missing = project_roots(
                origin, seen | {identity})
            deps.extend(inherited_deps)
            projects.extend(inherited_projects)
            unavailable |= missing
        result = unique(deps), unique(projects), unavailable
        project_root_cache[identity] = result
        return result

    for identity, value in result.items():
        deps, projects, unavailable = project_roots(identity, set())
        value["dependencies"].extend(deps)
        value["projects"].extend(projects)
        value["project_dependencies"].extend(deps)
        value["project_unavailable"] |= unavailable
        if unavailable:
            value["unavailable"] = True
    models = {row["id"]: row for row in calls if row["tool"] == "model"}
    for identity, run in by_run.items():
        manifest = result[identity]
        manifest["dependencies"].extend(_references(run.read_sources))
        manifest["dependencies"].append(dependency("run", run.id))
    for call in calls:
        if call["tool"] == "model":
            continue
        manifest = result[str(call["run_id"])]
        bound, name = call["execution_binding"] or {}, call["tool"]
        if (name == "model.count_tokens" and bound.get("kind") == "unbound"
                and bound.get("dispatch") == "anthropic-count-tokens/v1"
                and isinstance(call["result"], dict) and set(call["result"]) == {"input_tokens"}
                and type(call["result"]["input_tokens"]) is int):
            from pdos_next.agent.session.model_binding import ModelBinding

            try:
                ModelBinding.model_validate(bound["model_binding"])
                continue
            except (KeyError, ValueError, TypeError):
                pass
        if bound.get("kind") == "domain_t0":
            if call["receipt_id"]:
                manifest["dependencies"].append(dependency("receipt", call["receipt_id"]))
            else:
                manifest["unverified"].append(name)
            continue
        if bound.get("kind") == "unbound":
            if bound.get("dispatch") == "mcp-read/v1" and bound.get("parent_read_call_id"):
                # The server dispatch result carries the admitted connector and
                # exact grant set. It is never parsed from external raw JSON.
                value = call["result"] or {}
                parent = next((row for row in calls if str(row["id"]) ==
                               bound["parent_read_call_id"] and row["tool"] == "mcp.read"), None)
                if (parent is not None and value.get("call_id") == str(call["id"])
                        and value.get("connector_id") and value.get("tool")):
                    manifest["mcp"].append({"connector_id": value["connector_id"],
                        "tool": value["tool"], "grant_ids": value.get("grant_ids", [])})
                    manifest["dependencies"].append(dependency("connector", value["connector_id"]))
                    manifest["dependencies"].extend(dependency("mcp_grant", grant)
                                                    for grant in value.get("grant_ids", []))
                    continue
            from pdos_next.agent.domain_bindings.tools import default_registry
            try:
                manifest["prepared"] |= default_registry().get(name).kind == "write"
            except DomainError:
                manifest["unverified"].append(name)
            continue
        if bound.get("kind") != "read":
            continue
        try:
            from pdos_next.agent.domain_bindings.primitive_facades import unwrap_facade_request

            from .read_execution import ReadBinding

            binding = ReadBinding.model_validate(bound)
            model = models[binding.model_call_id]
            request = model["result"]["calls"][binding.response_index]
            origin = by_run[str(call["run_id"])]
            if (call["state"] != "completed" or model["state"] != "completed"
                    or str(binding.run_id) != str(call["run_id"])
                    or binding.tool != name
                    or model["run_id"] != call["run_id"] or request["name"] != name
                    or any(getattr(binding, field) != getattr(origin, field) for field in (
                        "tenant_id", "category_id", "requester_id", "writer_id", "session_id",
                        "product_id", "proposal_id"))):
                raise ValueError("Unproven history read")
            try:
                canon_name, _ = unwrap_facade_request(request["name"], request["arguments"])
            except DomainError as exc:
                raise ValueError("Unproven facade read") from exc
            deps, refs, unknown = collect_call(name, request["arguments"], call["result"],
                                             by_run[str(call["run_id"])])
            manifest["dependencies"].extend(deps)
            manifest["citations"].extend(refs)
            if unknown:
                manifest["unverified"].append(name)
            if name == "mcp.read":
                actual = call["result"]
                model_binding = model["execution_binding"]
                manifest["mcp"].append({"connector_id": request["arguments"]["connector_id"],
                    "tool": request["arguments"]["tool"],
                    "grant_ids": actual.get("grant_ids", []),
                    "skill_keys": [item["key"] for item in model_binding.get("loaded_skills", [])]})
            if name == "mcp.tools.list":
                manifest["mcp"].extend({"connector_id": item["connector_id"],
                    "tool": item["tool"], "grant_ids": [item["grant_id"]]}
                    for item in call["result"].get("tools", []))
            if name == "research.read" and binding.read_kind == "registered_snapshot/v1":
                manifest["dependencies"].append(
                    dependency("snapshot", call["result"]["snapshot_id"], 1))
            if canon_name == "conversation.history":
                manifest["history_runs"].extend(turn["run_id"] for turn in
                    call["result"].get("turns", []) if turn.get("outcome_state") != "hidden")
            if canon_name == "assistant.citations.read":
                manifest["inherited"].extend(call["result"].get("items", []))
            if name == "research.fanout":
                value = call["result"]
                manifest["research"].append({key: deepcopy(value[key]) for key in (
                    "job_id", "status", "snapshots", "ledger", "coverage", "failures")})
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            manifest["unverified"].append(name)
            # Legacy unproven readers remain unverified, but known result roots
            # may only add restrictions. Never discard an identifiable restricted
            # Artifact/subject merely because the old binding is incomplete.
            try:
                deps, refs, _ = collect_call(name, {}, call["result"],
                                             by_run[str(call["run_id"])])
                manifest["dependencies"].extend(deps)
                manifest["citations"].extend(refs)
            except (KeyError, TypeError, ValueError):
                pass
    issued = {(identity, item["citation_id"]): item
              for identity, manifest in result.items() for item in manifest["citations"]}
    # A budget restart carries only a proven state, not the old conversation
    # lineage. Resolve its exact saved roots before classifying inherited refs;
    # a missing root without this server proof remains unavailable below.
    from .context_restart import citation_roots

    for identity, manifest in result.items():
        if any(ref.get("origin_run_id")
               and (ref["origin_run_id"], ref.get("origin_citation_id")) not in issued
               for ref in manifest["inherited"]):
            actual_run = session.get(AgentRun, UUID(identity))
            if actual_run is not None:
                issued.update(((origin, cid), item) for cid, (origin, item)
                              in citation_roots(session, actual_run).items())
    for manifest in result.values():
        for ref in manifest.pop("inherited"):
            origin = ref.get("origin_run_id")
            if origin:
                manifest["dependencies"].append(dependency("run", origin))
                actual = issued.get((origin, ref.get("origin_citation_id")))
                if actual:
                    manifest["citations"].append(deepcopy(actual))
                elif not {"source_type", "source_id", "citation_id"} <= ref.keys():
                    manifest["unavailable"] = True
        # Relation endpoints were both delivered by the issuing root search.
        # Check them independently for ongoing access: their content/version may
        # move without changing permission to the dated historical answer.
        independent = []
        for ref in manifest["citations"]:
            relation = ref.get("relation")
            if relation:
                origins = [item for item in issued.values() if all(
                    item.get(key) == relation[key] for key in
                    ("source_type", "source_id", "source_revision", "content_hash"))]
                if origins:
                    independent.append({key: value for key, value in origins[0].items()
                                        if key != "relation"})
                else:
                    manifest["unavailable"] = True
            independent.append({key: value for key, value in ref.items() if key != "relation"})
        manifest["citations"] = unique(independent)
    closed = {}

    def close(identity, seen):
        if identity in closed:
            return closed[identity]
        value = deepcopy(result[identity])
        for parent in value.pop("history_runs"):
            if parent in seen:
                value["unavailable"] = True
                continue
            value["dependencies"].append(dependency("run", parent))
            if parent not in result:
                value["unavailable"] = True
                continue
            inherited = close(parent, seen | {parent})
            value["dependencies"].extend(inherited["dependencies"])
            value["citations"].extend(inherited["citations"])
            value["mcp"].extend(inherited["mcp"])
            value["projects"].extend(inherited["projects"])
            value["project_dependencies"].extend(inherited["project_dependencies"])
            value["project_unavailable"] |= inherited["project_unavailable"]
            if inherited.get("unavailable"):
                value["unavailable"] = True
        for key in ("dependencies", "citations", "mcp", "projects", "project_dependencies"):
            value[key] = unique(value[key])
        closed[identity] = value
        return value
    result = {identity: close(identity, {identity}) for identity in requested}
    edges = definition_edges(session, [item for value in result.values()
                                      for item in value["dependencies"]])
    for value in result.values():
        value["projects"] = unique(value["projects"])
        for key in ("dependencies", "project_dependencies"):
            value[key].extend(child for item in list(value[key])
                              if item["kind"] == "definition"
                              for child in edges.get(item["id"], []))
    # Follow only actual metadata edges until a fixed point. This occurs once
    # during history assembly, not on each provider attempt. Old root IDs remain.
    all_deps = unique(item for value in result.values() for item in value["dependencies"])
    rows = metadata(session, all_deps)
    for _ in range(8):
        added = unique(_expand(all_deps, rows))
        if not added:
            break
        all_deps.extend(added)
        rows.update(metadata(session, added))
    else:
        raise DomainError("SOURCE_UNAVAILABLE", "历史资料依赖未能完整核对。")
    for manifest in result.values():
        for key in ("dependencies", "project_dependencies"):
            deps = unique(manifest[key])
            for _ in range(8):
                added = unique(_expand(deps, rows))
                if not added:
                    break
                deps.extend(added)
            manifest[key] = deps
        manifest["unverified"] = sorted(set(manifest["unverified"]))
    return result

def has_project_roots(manifest):
    return {"projects", "project_dependencies", "project_unavailable"} <= manifest.keys()

def upgrade_project_roots(frozen, rebuilt):
    """Supplement old caches only with immutable project projections.

    Existing READ/citation roots remain frozen even if a new adapter projection
    would return replacement source identities today.
    """
    value = deepcopy(frozen)
    value["projects"] = unique([*value.get("projects", []), *rebuilt["projects"]])
    value["project_dependencies"] = unique([
        *value.get("project_dependencies", []), *rebuilt["project_dependencies"]])
    value["dependencies"] = unique([
        *value["dependencies"], *value["project_dependencies"]])
    value["project_unavailable"] = (value.get("project_unavailable", False)
                                    or rebuilt["project_unavailable"])
    if value["project_unavailable"]:
        value["unavailable"] = True
    return value
