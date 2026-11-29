"""Versioned code configuration; loading appends content, never rewrites the prefix."""

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field

from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

from .prompts import PromptCatalog, capabilities
from .types import NativeAnswer, WireAgentOutput, reply_channels

OUTPUT_PROFILES = frozenset({"native_wire"})
SkillChangeKind = Literal["unchanged", "overlay_only", "guidance_only", "contract_changed"]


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
    references: tuple[tuple[str, str], ...] = ()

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

    def reference(self, name: str) -> str | None:
        """Read one on-demand reference slice bundled with this skill, or None."""
        for ref_name, text in self.references:
            if ref_name == name:
                return text
        return None

    @property
    def contract_digest(self) -> str:
        """D781 (P219): digest of the executable/policy contract layer only."""
        from pdos_next.core.service import digest

        meta = self.metadata
        return digest(
            {
                "key": self.key,
                "version": self.version,
                "operations": sorted(self.operations),
                "group_by_tool": sorted(self.group_by_tool.items()),
                "input_schema": meta.get("input_schema"),
                "output_schema": meta.get("output_schema"),
                "context_schema": meta.get("context_schema"),
                "row_schemas": meta.get("row_schemas") or [],
                "preload_when": meta.get("preload_when") or [],
                "finish_policy": meta.get("finish_policy"),
                "verifier_ids": list(meta.get("verifier_ids") or ()),
                "ref_projections": meta.get("ref_projections") or [],
                "tier_policy": meta.get("tier_policy"),
            }
        )

    @property
    def guidance_digest(self) -> str:
        """D781 (P219): digest of prose instructions and on-demand reference slices."""
        from pdos_next.core.service import digest

        meta = self.metadata
        return digest(
            {
                "purpose": self.purpose,
                "content": self.content,
                "references": list(self.references),
                "evidence_policy": meta.get("evidence_policy"),
                "failure_policy": meta.get("failure_policy"),
            }
        )

    @property
    def digest(self):
        from pdos_next.core.service import digest

        payload = {
            "key": self.key,
            "version": self.version,
            "purpose": self.purpose,
            "operations": sorted(self.operations),
            "metadata": self.metadata,
            "content": self.content,
        }
        if self.references:
            payload["references"] = list(self.references)
        return digest(payload)

    @property
    def row_schemas(self):
        """Extraction row contracts this skill declares; declaration alone grants no scope."""

        declared = self.metadata.get("row_schemas") or ()
        if not isinstance(declared, (list, tuple)):
            raise ValueError("Skill row_schemas must be a list of kind/version declarations")
        return tuple(
            RowSchemaDeclaration.model_validate(item) for item in declared
        )


def classify_skill_change(
    previous_contract: str,
    previous_guidance: str,
    current: Skill,
    *,
    overlay_changed: bool = False,
) -> SkillChangeKind:
    """Classify which qualification layer moved under P219 §3.2.

    Contract changes require full named re-review; guidance-only changes drop to T1
    and recover via deterministic replay + original reviewer confirmation; overlay-only
    changes drop to T1 solely within the affected category.
    """
    if current.contract_digest != previous_contract:
        return "contract_changed"
    if current.guidance_digest != previous_guidance:
        return "guidance_only"
    if overlay_changed:
        return "overlay_only"
    return "unchanged"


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

    def __init__(
        self,
        directory=None,
        *,
        prompt_version=None,
        context_loader=load_context_schemas,
        require_rubrics: bool | None = None,
    ):
        import yaml

        default_dir = directory is None
        directory = (Path(directory) if directory is not None
                     else Path(__file__).resolve().parents[1] / "skill_packages")
        # D781 (P219): skill packages are pure data; executable Python modules are forbidden.
        python_files = sorted(directory.rglob("*.py"))
        if python_files:
            raise ValueError(
                "Skill packages must be pure data; Python files are forbidden: "
                + ", ".join(p.name for p in python_files)
            )
        self.directory = directory
        self.prompt_version = (
            prompt_version if prompt_version is not None else PromptCatalog().active.version
        )
        self.contexts = context_loader(directory, prompt_version=self.prompt_version)
        caps = capabilities(self.prompt_version)
        self._skills = {}
        self._bundle_dirs: dict[str, Path] = {}
        native = caps.native_output
        sources: list[tuple[dict, str, tuple[tuple[str, str], ...], Path | None]] = []
        for path in sorted(directory.glob("*.md")):
            text = path.read_text()
            if not text.startswith("---\n"):
                continue
            header, content = text[4:].split("\n---", 1)
            sources.append((yaml.safe_load(header), content, (), None))
        for subdir in sorted(directory.iterdir()):
            if not subdir.is_dir() or subdir.name == "drafts" or subdir.name.startswith("."):
                continue
            manifest_path = subdir / "manifest.yaml"
            body_path = subdir / "SKILL.md"
            if not manifest_path.is_file():
                continue
            if not body_path.is_file():
                raise ValueError(f"Skill bundle {subdir.name} is missing SKILL.md")
            data = yaml.safe_load(manifest_path.read_text())
            if not isinstance(data, dict) or data.get("key") != subdir.name:
                raise ValueError(f"Skill bundle {subdir.name} manifest key mismatch")
            refs_dir = subdir / "references"
            refs: tuple[tuple[str, str], ...] = ()
            if refs_dir.is_dir():
                refs = tuple(
                    (ref.name, ref.read_text().strip())
                    for ref in sorted(refs_dir.glob("*.md"))
                )
            sources.append((data, body_path.read_text(), refs, subdir))

        required = {
            "key",
            "version",
            "purpose",
            "input_schema",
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
        for data, content, refs, bundle_dir in sources:
            if (
                not isinstance(data, dict)
                or not required <= data.keys()
                or data["key"] in self._skills
            ):
                raise ValueError("Invalid versioned skill configuration")
            has_schema = "output_schema" in data
            has_profile = "output_profile" in data
            if has_schema == has_profile:
                raise ValueError(
                    f"Skill {data['key']} must declare exactly one of "
                    "output_schema or output_profile"
                )
            if has_profile:
                profile = data["output_profile"]
                if profile not in OUTPUT_PROFILES:
                    raise ValueError(
                        f"Skill {data['key']} declares unknown output_profile: {profile}"
                    )
                data["output_schema"] = (
                    reply_channels(self.answer_type, version=self.prompt_version)
                    if native
                    else WireAgentOutput.model_json_schema()
                )
            elif data["output_schema"].get("title") == "WireAgentOutput" and native:
                data["output_schema"] = reply_channels(
                    self.answer_type, version=self.prompt_version
                )
            data["context_schema"] = declared_contract(data["context_schema"], self.contexts)
            if "x-memory" in data:
                # Fold package-level x-memory into its copy of the context contract so
                # base and domain catalogs compute identical skill qualification digests.
                data["context_schema"]["x-memory"] = data.pop("x-memory")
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
                data["key"],
                data["version"],
                data["purpose"],
                operations,
                data,
                content.strip(),
                references=refs,
            )
            if bundle_dir is not None:
                self._bundle_dirs[data["key"]] = bundle_dir
        if require_rubrics if require_rubrics is not None else default_dir:
            self.validate_rubrics()

    def validate_rubrics(self):
        """D783/D781: every installed skill must resolve to a valid rubric."""
        import yaml

        root = self.directory.resolve()
        for skill in self._skills.values():
            suite = skill.metadata.get("evaluation_suite")
            raw_ref = suite.get("rubric") if isinstance(suite, dict) else None
            if not isinstance(raw_ref, str) or not raw_ref.strip():
                raise ValueError(f"Skill {skill.key} is missing evaluation_suite.rubric")
            ref = raw_ref.strip()
            file_part, _, anchor = ref.partition("#")
            base_dir = self._bundle_dirs.get(skill.key, self.directory)
            rubric_path = (base_dir / file_part).resolve()
            if not rubric_path.is_file():
                rubric_path = (self.directory / file_part).resolve()
            if not rubric_path.is_relative_to(root) or not rubric_path.is_file():
                raise ValueError(f"Skill {skill.key} rubric file not found: {ref}")
            if rubric_path.suffix in {".yaml", ".yml"}:
                loaded = yaml.safe_load(rubric_path.read_text())
                if (
                    not isinstance(loaded, dict)
                    or not loaded.get("dimensions")
                    or not loaded.get("severe_errors")
                ):
                    raise ValueError(f"Skill {skill.key} rubric yaml incomplete: {ref}")
            elif anchor:
                heading = f"### {anchor}"
                lines = rubric_path.read_text().splitlines()
                if not any(line.strip() == heading for line in lines):
                    raise ValueError(f"Skill {skill.key} rubric section missing: {ref}")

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
                spec = registry.get(name)
                if spec.exposure == "human_only":
                    raise ValueError(
                        f"Skill {skill.key} cannot reference human_only command {name}"
                    )
