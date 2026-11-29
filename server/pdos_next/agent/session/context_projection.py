"""Skill-scoped context contracts and metadata-only snapshots, before model egress."""

import json
import os
from copy import deepcopy
from uuid import uuid4

from jsonschema import Draft202012Validator
from sqlalchemy import func, select

from pdos_next.agent.kernel.prompts import PromptCatalog
from pdos_next.agent.kernel.skills import declared_contract, load_context_schemas
from pdos_next.core.service import digest
from pdos_next.errors import DomainError


def load_contracts(directory, *, prompt_version=None):
    version = prompt_version if prompt_version is not None else PromptCatalog().active.version
    data = load_context_schemas(directory, prompt_version=version)
    for schema in data["profiles"].values():
        if "x-memory" in schema:
            from pdos_next.agent.memory.scope_assemble import validate_recipe

            validate_recipe(schema["x-memory"])
    return data


def combine_contracts(catalog, skills):
    from pdos_next.domain.my_work.preferences import CONTEXT_SCHEMA
    skills = tuple(skills)
    schemas = [skill.metadata["context_schema"] for skill in skills] or [
        declared_contract({"$ref": "context-schemas.json#/profiles/navigation"}, catalog.contexts)
    ]
    properties, required = {}, set()
    for schema in schemas:
        if schema["$defs"] != schemas[0]["$defs"]:
            raise DomainError("VERSION_CONFLICT", "已加载方法使用了不同的资料合同定义。")
        for key, value in schema["properties"].items():
            if key in properties and properties[key] != value:
                raise DomainError("VERSION_CONFLICT", "已加载方法的资料字段合同冲突。")
            properties[key] = value
        required.update(schema.get("required", ()))
    from pdos_next.agent.enterprise_search.verification_actions import (
        CONTEXT_SCHEMA as ACTION_SCHEMA,
    )

    properties["personal_preferences"] = deepcopy(CONTEXT_SCHEMA)
    properties["verification_action"] = deepcopy(ACTION_SCHEMA)
    from pdos_next.agent.enterprise_search.work_followup_actions import (
        CONTEXT_SCHEMA as WORK_SCHEMA,
    )

    properties["work_followup_action"] = deepcopy(WORK_SCHEMA)
    from pdos_next.agent.enterprise_search.assistant_depth import CONTEXT_SCHEMA as DEPTH_SCHEMA

    properties["assistant_depth"] = deepcopy(DEPTH_SCHEMA)
    from pdos_next.agent.memory.recall import CONTEXT_SCHEMA as MEMORY_SCHEMA

    properties["memory"] = deepcopy(MEMORY_SCHEMA)
    from pdos_next.agent.memory.assemble import CONTEXT_SCHEMA as NOTES_SCHEMA

    properties["personal_memory"] = deepcopy(NOTES_SCHEMA)
    from pdos_next.agent.memory.scope_assemble import CONTEXT_SCHEMA as TEAM_SCHEMA
    from pdos_next.agent.memory.scope_assemble import RECENT_SCHEMA

    properties["team_memory"] = deepcopy(TEAM_SCHEMA)
    properties["scope_recent"] = deepcopy(RECENT_SCHEMA)
    from pdos_next.domain.projects.discussions.agent import CONTEXT_SCHEMA as THREAD_SCHEMA

    properties["discussion_thread"] = deepcopy(THREAD_SCHEMA)
    from pdos_next.agent.domain_bindings.category_overlays import (
        CONTEXT_SCHEMA as OVERLAY_SCHEMA,
    )

    properties["category_overlay"] = deepcopy(OVERLAY_SCHEMA)
    definitions = schemas[0]["$defs"]
    for skill in skills:
        if skill.key == "work_management" and "npi_history_schema" in skill.metadata:
            # Only this skill binds the G0 planning aggregate (and its qualification digest).
            project_schema = deepcopy(definitions["project"])
            planning = project_schema["properties"]["npi_planning"]["properties"]
            planning["historical_durations"] = skill.metadata["npi_history_schema"]
            planning["activation_mode"] = {"enum": ["all", "stage_gated"]}
            key_str = {"type": "string", "pattern": "^[a-z][a-z0-9_]{1,63}$"}
            extra_fw_props = {
                "activation_mode": {"enum": ["all", "stage_gated"]},
                "custom_attributes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": key_str,
                            "name": {"type": "string"},
                            "affects_full_path": {"type": "boolean"},
                        },
                        "required": ["key", "name", "affects_full_path"],
                        "additionalProperties": False,
                    },
                },
                "freeze_points": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": key_str,
                            "stage": key_str,
                            "name": {"type": "string"},
                            "scope": {"type": "string"},
                            "when_any": {"type": "array", "items": key_str},
                        },
                        "required": ["key", "stage", "name", "scope"],
                        "additionalProperties": False,
                    },
                },
                "task_blueprints": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": key_str,
                            "title": {"type": "string"},
                            "stage": key_str,
                            "role": key_str,
                            "deliverable": {"type": "string"},
                            "discipline": {"enum": ["engineering", "npi"]},
                            "outcome_keys": {"type": "array", "items": key_str},
                            "depends_on": {"type": "array", "items": key_str},
                            "when_any": {"type": "array", "items": key_str},
                            "min_days": {"type": "integer", "minimum": 1, "maximum": 365},
                            "max_days": {"type": "integer", "minimum": 1, "maximum": 365},
                        },
                        "required": [
                            "key",
                            "title",
                            "stage",
                            "role",
                            "deliverable",
                            "discipline",
                            "min_days",
                            "max_days",
                        ],
                        "additionalProperties": False,
                    },
                },
            }
            for fw_field in ("framework", "new_framework"):
                fw_obj = planning[fw_field]["anyOf"][0]["properties"]["framework"]["properties"]
                fw_obj.update(deepcopy(extra_fw_props))
            outcome_schema = deepcopy(definitions["npi_Outcome"])
            outcome_schema["properties"]["when_any"] = {"type": "array", "items": key_str}
            outcome_schema["properties"]["waivable"] = {"type": "boolean"}
            outcome_schema["properties"]["collaborator_roles"] = {
                "type": "array",
                "items": key_str,
            }
            definitions = {
                **definitions,
                "project": project_schema,
                "npi_Outcome": outcome_schema,
            }
    return {"type": "object", "properties": properties, "required": sorted(required),
            "additionalProperties": False, "$defs": definitions}


def production():
    value = os.environ.get("PDOS_ENVIRONMENT", "development")
    if value not in {"development", "test", "production"}:
        raise DomainError("VALIDATION_FAILED", "运行环境须明确为开发、测试或生产。")
    return value == "production"


def project(value, schema):
    omitted = []

    def walk(current, node, path):
        if "$ref" in node:
            prefix = "#/$defs/"
            reference = node["$ref"]
            if not reference.startswith(prefix) or reference[len(prefix):] not in schema["$defs"]:
                raise ValueError("Only local context schema references are supported")
            node = schema["$defs"][reference[len(prefix):]]
        if isinstance(current, dict) and "properties" in node:
            result = {}
            for key, child in current.items():
                pointer = path + "/" + str(key).replace("~", "~0").replace("/", "~1")
                if key not in node["properties"] and node.get("additionalProperties") is False:
                    omitted.append({"field": pointer, "reason": "outside_skill_context_schema"})
                else:
                    result[key] = walk(child, node["properties"].get(key, {}), pointer)
            return result
        if isinstance(current, list) and "items" in node:
            return [walk(child, node["items"], path + f"/{index}")
                    for index, child in enumerate(current)]
        return deepcopy(current)

    projected = walk(value, schema, "")
    errors = sorted(Draft202012Validator(schema).iter_errors(projected),
                    key=lambda error: str(list(error.absolute_path)))
    issues = [{"field": "/" + "/".join(map(str, error.absolute_path)),
               "reason": "context_" + error.validator} for error in errors]
    return projected, omitted, issues


def snapshot(store, scope, *, value, schema, bindings, omitted, issues):
    from pdos_next.agent.domain_bindings.execution import validate_skill_load

    from .models import AgentEvent

    is_production = production()
    rejected = bool(issues) or bool(omitted and not is_production)
    metadata = {
        "schema_digest": digest(schema), "content_digest": digest(value),
        "skills": [binding.model_dump(mode="json") for binding in bindings],
        "fields": sorted(value) if isinstance(value, dict) else [],
        "omitted": omitted, "issues": issues,
    }
    identity = digest(metadata)
    with store.transaction(scope, lock=True) as (session, run):
        for binding in bindings:
            validate_skill_load(session, scope, binding)
        saved = run.versions.get("context_snapshots", {})
        existing = saved.get(identity)
        if existing is None:
            event_id = uuid4()
            sequence = session.scalar(select(func.coalesce(func.max(AgentEvent.sequence), 0))
                                      .where(AgentEvent.run_id == run.id)) + 1
            session.add(AgentEvent(id=event_id, tenant_id=scope.tenant_id, run_id=run.id,
                sequence=sequence, body={"type": "context_projected", **metadata,
                    "status": "rejected" if rejected else "projected"}))
            if not rejected:
                run.versions = {**run.versions, "context_snapshots": {**saved, identity: {
                    "event_id": str(event_id), **metadata,
                    "read_set": deepcopy(run.read_sources),
                    "scope": {"category_id": str(scope.category_id) if scope.category_id else None,
                        "product_id": str(scope.product_id) if scope.product_id else None,
                        **({"project_id": str(scope.project_id)}
                           if getattr(scope, "project_id", None) else {}),
                        "proposal_id": str(scope.proposal_id) if scope.proposal_id else None,
                        "requester_id": str(scope.requester_id),
                        "data_categories": sorted(run.data_categories)},
                    "source_digest": digest([run.read_sources,
                        run.versions.get("proposal_context"),
                        run.versions.get("conversation_memory_digest")]),
                }}}
        else:
            event_id = existing["event_id"]
    if rejected:
        raise DomainError("VALIDATION_FAILED", "当前方法的资料合同不匹配，已保留字段核对原因。",
                          detail={"reason": "context_schema_mismatch", "fields": omitted + issues})
    return str(event_id)


def check_messages(store, scope, messages, bindings):
    """Verify server context envelopes without interpreting model or raw tool text."""
    loaded = {binding.key: binding.model_dump(mode="json") for binding in bindings}
    envelopes, loading = [], set()
    for index, message in enumerate(messages):
        if message.get("role") == "assistant":
            loading.update(call["id"] for call in message.get("tool_calls", [])
                           if call.get("name") == "skill.load")
        if index == 0 or (message.get("role") == "tool"
                          and message.get("tool_call_id") in loading):
            try:
                envelope = json.loads(message["content"])
                envelopes.append((envelope["context_ref"], envelope["context"],
                                  envelope.get("omitted_fields", [])))
            except (ValueError, TypeError, KeyError):
                # A failed skill.load is an error result, never a new context envelope.
                if index == 0:
                    raise DomainError(
                        "VERSION_CONFLICT", "原上下文缺少当前字段合同快照。",
                    ) from None
    with store.transaction(scope) as (_, run):
        saved = {value["event_id"]: value
                 for value in run.versions.get("context_snapshots", {}).values()}
        for reference, value, omitted_fields in envelopes:
            entry = saved.get(reference)
            if (entry is None or entry["content_digest"] != digest(value)
                    or omitted_fields != [item["field"] for item in entry["omitted"]]) or any(
                any(loaded.get(skill["key"], {}).get(key) != skill[key]
                    for key in ("key", "version", "digest")) for skill in entry["skills"]
            ):
                raise DomainError("SOURCE_STALE", "原资料快照与当前已加载方法不一致。")
