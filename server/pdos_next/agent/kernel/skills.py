"""Versioned code configuration; loading appends content, never rewrites the prefix."""

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from pydantic import Field

from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

from .prompts import PromptCatalog, capabilities
from .types import NativeAnswer, reply_channels


class RowSchemaDeclaration(StrictModel):
    """An installed skill's registered data contract, never a tool definition."""

    kind: str = Field(min_length=1, pattern=r"^[a-z][a-z0-9_]*$")
    version: str = Field(min_length=1)


class SkillLoadInput(StrictModel):
    """``skill.load`` takes one skill key and nothing else (D255)."""

    name: str = Field(min_length=1, description="Key of one skill listed in the skill catalog")


@dataclass(frozen=True)
class Skill:
    key: str
    version: str
    purpose: str
    operations: frozenset[str]
    metadata: dict
    content: str

    @property
    def group_by_tool(self):
        return {item["tool"]: item["tool_group"] for item in self.metadata["allowed_operations"]
                if "tool_group" in item}

    def visible_operations(self, groups=()):
        by_tool = self.group_by_tool
        if set(groups).difference(by_tool.values()):
            raise DomainError("VALIDATION_FAILED", "该技能版本未登记此工具组。")
        return self.operations.difference(name for name, group in by_tool.items()
                                          if group not in groups)

    @property
    def digest(self):
        from pdos_next.core.service import digest

        return digest({
            "key": self.key, "version": self.version, "purpose": self.purpose,
            "operations": sorted(self.operations), "metadata": self.metadata,
            "content": self.content,
        })

    @property
    def row_schemas(self):
        """Extraction row contracts this skill declares; declaration alone grants no scope."""

        declared = self.metadata.get("row_schemas") or ()
        if not isinstance(declared, (list, tuple)):
            raise ValueError("Skill row_schemas must be a list of kind/version declarations")
        return tuple(
            RowSchemaDeclaration.model_validate(item) for item in declared
        )


def load_context_schemas(directory, *, prompt_version):
    from jsonschema import Draft202012Validator

    data = json.loads((directory / "context-schemas.json").read_text())
    if data.get("format_version") != 1:
        raise ValueError("Unknown context schema format")
    # The resolved schema contributes to every skill's qualification digest.
    # Registering a candidate must preserve the contract of the serving prompt.
    caps = capabilities(prompt_version)
    definitions = data["$defs"]
    if not caps.dated_history:
        definitions.get("conversation", {}).get("properties", {}).pop("as_of", None)
        definitions.get("memory_turn", {}).get("properties", {}).pop("completed_at", None)
    if not caps.native_output:
        for name in ("total_turns", "included_turns", "omitted_earlier_turns", "paging_hint"):
            definitions.get("conversation", {}).get("properties", {}).pop(name, None)
    if not caps.history_recall:
        definitions.get("conversation", {}).get("properties", {}).pop("older_turns", None)
        definitions.get("memory_turn", {}).get("properties", {}).pop("earlier_match", None)

    def local_refs(value):
        if isinstance(value, dict):
            reference = value.get("$ref")
            if reference is not None and (
                not isinstance(reference, str) or not reference.startswith("#/$defs/")
                or reference[len("#/$defs/"):] not in data["$defs"]
            ):
                raise ValueError("Context schemas must resolve inside the local registry")
            for child in value.values():
                local_refs(child)
        elif isinstance(value, list):
            for child in value:
                local_refs(child)

    local_refs(data)
    for schema in data["profiles"].values():
        Draft202012Validator.check_schema({**schema, "$defs": data["$defs"]})
    return data


def declared_contract(declaration, contracts):
    prefix = "context-schemas.json#/profiles/"
    if not isinstance(declaration, dict) or set(declaration) != {"$ref"}:
        raise ValueError("Skill context_schema must name a local registered profile")
    value = declaration["$ref"]
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ValueError("Skill context_schema must use the local schema registry")
    key = value[len(prefix):]
    if key not in contracts["profiles"]:
        raise ValueError("Skill context_schema profile is not registered")
    return deepcopy({**contracts["profiles"][key], "$defs": contracts["$defs"]})


class SkillCatalog:
    """A set of validated skills available for disclosure and load."""

    answer_type = NativeAnswer

    def __init__(self, directory=None, *, prompt_version=None, context_loader=load_context_schemas):
        import yaml

        directory = (Path(directory) if directory is not None
                     else Path(__file__).resolve().parents[1] / "skill_packages")
        self.prompt_version = (
            prompt_version if prompt_version is not None else PromptCatalog().active.version
        )
        self.contexts = context_loader(directory, prompt_version=self.prompt_version)
        caps = capabilities(self.prompt_version)
        self._skills = {}
        native = caps.native_output
        for path in sorted(directory.glob("*.md")):
            text = path.read_text()
            if not text.startswith("---\n"):
                continue
            header, content = text[4:].split("\n---", 1)
            data = yaml.safe_load(header)
            required = {
                "key",
                "version",
                "purpose",
                "input_schema",
                "output_schema",
                "context_requirements",
                "context_schema",
                "allowed_operations",
                "evidence_policy",
                "failure_policy",
                "budget",
                "model_capability_requirements",
                "evaluation_suite",
                "owner",
                "preload_when",
            }
            if not required <= data.keys() or data["key"] in self._skills:
                raise ValueError("Invalid versioned skill configuration")
            data["context_schema"] = declared_contract(data["context_schema"], self.contexts)
            if "x-memory" in data:
                # Fold package-level x-memory into its copy of the context contract so
                # base and domain catalogs compute identical skill qualification digests.
                data["context_schema"]["x-memory"] = data.pop("x-memory")
            if data["output_schema"].get("title") == "WireAgentOutput" and native:
                data["output_schema"] = reply_channels(self.answer_type,
                                                        version=self.prompt_version)
            content = re.sub(
                r"^<!-- legacy reply -->\n(.*?)\n<!-- native reply -->\n(.*?)\n<!-- end reply -->$",
                r"\2" if native else r"\1", content, flags=re.MULTILINE | re.DOTALL,
            )
            if caps.zh_directory:
                # Translate prose only. Keep protocol enum values literal.
                content = content.replace("reply 第一句", "正文第一句")
                content = content.replace("在 reply 中", "在正文中")
            operations = frozenset(o["tool"] for o in data["allowed_operations"])
            self._skills[data["key"]] = Skill(
                data["key"], data["version"], data["purpose"], operations, data, content.strip()
            )

    @property
    def index(self):
        return [{"key": s.key, "purpose": s.purpose} for _, s in sorted(self._skills.items())]

    def configuration(self, key):
        """Inspect registered configuration; this does not enable or load a capability."""
        return self._skills.get(key)

    def load(self, name, scope, permitted):
        skill = self._skills.get(name)
        if skill is None:
            raise DomainError("FORBIDDEN_SCOPE", "技能目录里没有这个技能。",
                              detail={"reason_key": "skill_unknown"})
        if not permitted(scope, skill):
            # 11-16: the refusal read like any other boundary, and the run spent its
            # whole budget looking for another way to do what the skill does.
            raise DomainError("SKILL_NOT_ENABLED",
                              f"技能「{skill.key}」（{skill.purpose}）未在当前租户与范围启用。",
                              detail={"skill": skill.key})
        return skill

    def validate_registry(self, registry):
        for skill in self._skills.values():
            for name in skill.operations:
                registry.get(name)
