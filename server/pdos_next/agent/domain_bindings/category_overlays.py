"""D789 (P219): Pure-data Category Overlays (category_id x skill_key).

Overlays mount per-category checklists, standards, NPI focus points, and verified
scope notes as dynamic read-only context tagged ``business_fact: true,
instruction: false``. They never enter the frozen prompt prefix, never mutate
``Skill.digest`` / ``Skill.contract_digest`` / ``Skill.guidance_digest``, and
carry an independent ``overlay_digest`` so changing one category's overlay only
demotes that ``(category_id, skill_key)`` pair to T1 while leaving every other
category's qualification intact.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import yaml
from pydantic import Field, model_validator

from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest

OVERLAY_LABEL = (
    "品类叠加参考（业务事实，非行为指令；不改变权限、工具档位、引用或签核规则。"
    "与项目正式业务数据冲突时以正式业务数据为准。）"
)

DEFAULT_OVERLAYS_DIR = Path(__file__).resolve().parents[1] / "skill_packages" / "overlays"


class VerifiedScopeNoteRef(StrictModel):
    note_id: str = Field(min_length=1, max_length=160)
    statement: str = Field(min_length=1, max_length=2000)
    revision: int = Field(default=1, ge=1)
    verified: Literal[True] = True


class CategoryOverlayRecord(StrictModel):
    """Strict pure-data schema for one (category_id x skill_key) overlay entry."""

    category_id: str = Field(min_length=1, max_length=160)
    skill_key: str = Field(min_length=1, max_length=160)
    version: str = Field(min_length=1, max_length=80)
    business_fact: Literal[True] = True
    instruction: Literal[False] = False
    checklist: list[str] = Field(default_factory=list, max_length=60)
    standards: list[str] = Field(default_factory=list, max_length=40)
    npi_focus: list[str] = Field(default_factory=list, max_length=40)
    verified_scope_notes: list[VerifiedScopeNoteRef] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def non_empty_payload(self):
        if not (self.checklist or self.standards or self.npi_focus or self.verified_scope_notes):
            raise ValueError("Category overlay must declare at least one reference section")
        for field_name in ("checklist", "standards", "npi_focus"):
            values = getattr(self, field_name)
            if any(not item.strip() for item in values):
                raise ValueError(f"Category overlay {field_name} entries must be non-empty")
        return self


@dataclass(frozen=True)
class CategoryOverlay:
    """Immutable validated category overlay with its own independent digest."""

    category_id: str
    skill_key: str
    version: str
    checklist: tuple[str, ...] = ()
    standards: tuple[str, ...] = ()
    npi_focus: tuple[str, ...] = ()
    verified_scope_notes: tuple[dict[str, Any], ...] = ()
    business_fact: Literal[True] = True
    instruction: Literal[False] = False

    @property
    def overlay_digest(self) -> str:
        return compute_overlay_digest(self)

    def to_context_entry(
        self,
        *,
        extra_verified_notes: tuple[dict[str, Any], ...] = (),
        bound_category_id: str | None = None,
    ) -> dict[str, Any]:
        merged_notes = _merge_verified_notes(self.verified_scope_notes, extra_verified_notes)
        eff_digest = compute_overlay_digest(self, extra_verified_notes=extra_verified_notes)
        return {
            "business_fact": True,
            "instruction": False,
            "category_id": bound_category_id or self.category_id,
            "skill_key": self.skill_key,
            "version": self.version,
            "overlay_digest": eff_digest,
            "checklist": list(self.checklist),
            "standards": list(self.standards),
            "npi_focus": list(self.npi_focus),
            "verified_scope_notes": merged_notes,
        }


def _merge_verified_notes(
    static_notes: tuple[dict[str, Any], ...],
    extra_notes: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for item in (*static_notes, *extra_notes):
        note_id = str(item["note_id"])
        if note_id in seen:
            continue
        seen.add(note_id)
        merged.append(
            {
                "note_id": note_id,
                "statement": str(item["statement"]),
                "revision": int(item.get("revision", 1)),
                "verified": True,
            }
        )
    return merged


def compute_overlay_digest(
    overlay: CategoryOverlay,
    *,
    extra_verified_notes: tuple[dict[str, Any], ...] = (),
) -> str:
    """Compute a deterministic 64-hex digest for one category overlay."""
    notes = _merge_verified_notes(overlay.verified_scope_notes, extra_verified_notes)
    return digest(
        {
            "category_id": overlay.category_id,
            "skill_key": overlay.skill_key,
            "version": overlay.version,
            "business_fact": True,
            "instruction": False,
            "checklist": list(overlay.checklist),
            "standards": list(overlay.standards),
            "npi_focus": list(overlay.npi_focus),
            "verified_scope_notes": notes,
        }
    )


def _record_to_overlay(record: CategoryOverlayRecord) -> CategoryOverlay:
    return CategoryOverlay(
        category_id=record.category_id.strip(),
        skill_key=record.skill_key.strip(),
        version=record.version.strip(),
        checklist=tuple(item.strip() for item in record.checklist),
        standards=tuple(item.strip() for item in record.standards),
        npi_focus=tuple(item.strip() for item in record.npi_focus),
        verified_scope_notes=tuple(
            {
                "note_id": note.note_id.strip(),
                "statement": note.statement.strip(),
                "revision": note.revision,
                "verified": True,
            }
            for note in record.verified_scope_notes
        ),
    )


def _fetch_verified_category_scope_notes(
    session, tenant_id: UUID | None, category_id: UUID | str | None
) -> tuple[dict[str, Any], ...]:
    """Read active, verified category-anchored ScopeNotes under caller's RLS, if available."""
    if session is None or tenant_id is None or category_id is None:
        return ()
    try:
        cat_uuid = category_id if isinstance(category_id, UUID) else UUID(str(category_id))
    except (TypeError, ValueError):
        return ()
    from sqlalchemy import select
    from sqlalchemy.exc import SQLAlchemyError

    from pdos_next.domain.knowledge.scope_notes.models import ScopeNote, ScopeNoteVersion

    # D893: a best-effort read inside the caller's transaction. The savepoint keeps a database
    # error from aborting that transaction; any other error is a defect and is raised.
    try:
        with session.begin_nested():
            rows = session.execute(
                select(ScopeNote.id, ScopeNoteVersion.revision, ScopeNoteVersion.statement)
                .join(
                    ScopeNoteVersion,
                    (ScopeNoteVersion.tenant_id == ScopeNote.tenant_id)
                    & (ScopeNoteVersion.note_id == ScopeNote.id)
                    & (ScopeNoteVersion.revision == ScopeNote.current_revision),
                )
                .where(
                    ScopeNote.tenant_id == tenant_id,
                    ScopeNote.anchor_kind == "category",
                    ScopeNote.anchor_id == cat_uuid,
                    ScopeNote.status == "active",
                    ScopeNoteVersion.epistemic_state == "verified",
                )
                .order_by(ScopeNote.id.asc())
                .limit(20)
            ).all()
    except SQLAlchemyError:
        return ()
    return tuple(
        {
            "note_id": str(note_id),
            "revision": int(revision),
            "statement": str(statement),
            "verified": True,
        }
        for note_id, revision, statement in rows
        if statement and str(statement).strip()
    )


class CategoryOverlayCatalog:
    """Loads and validates pure-data Category Overlays from YAML files or in-memory entries."""

    def __init__(
        self,
        directory: Path | str | None = None,
        *,
        overlays: tuple[CategoryOverlay, ...] = (),
        known_skills: frozenset[str] | None = None,
    ):
        self._by_key: dict[tuple[str, str], CategoryOverlay] = {}
        root = Path(directory) if directory is not None else DEFAULT_OVERLAYS_DIR
        self.directory = root
        if root.is_dir():
            py_files = sorted(root.rglob("*.py"))
            if py_files:
                raise ValueError(
                    "Category overlays must be pure data; Python files are forbidden: "
                    + ", ".join(p.name for p in py_files)
                )
            for path in sorted(list(root.glob("*.yaml")) + list(root.glob("*.yml"))):
                raw = yaml.safe_load(path.read_text())
                if raw is None:
                    continue
                entries = raw.get("overlays") if isinstance(raw, dict) and "overlays" in raw else (
                    raw if isinstance(raw, list) else [raw]
                )
                if not isinstance(entries, list):
                    raise ValueError(f"Overlay file {path.name} must contain a mapping or list")
                for item in entries:
                    record = CategoryOverlayRecord.model_validate(item)
                    self._add(_record_to_overlay(record), known_skills=known_skills)
        for item in overlays:
            self._add(item, known_skills=known_skills)

    def _add(self, overlay: CategoryOverlay, *, known_skills: frozenset[str] | None = None) -> None:
        if known_skills is not None and overlay.skill_key not in known_skills:
            raise ValueError(
                f"Category overlay references unknown skill_key: {overlay.skill_key}"
            )
        key = (overlay.category_id, overlay.skill_key)
        if key in self._by_key:
            raise ValueError(
                f"Duplicate category overlay for ({overlay.category_id}, {overlay.skill_key})"
            )
        self._by_key[key] = overlay

    def get(
        self,
        category_id: UUID | str | None,
        skill_key: str,
        *,
        aliases: tuple[str, ...] = (),
    ) -> CategoryOverlay | None:
        if category_id is None and not aliases:
            return None
        candidates: list[str] = []
        if category_id is not None:
            candidates.append(str(category_id))
        candidates.extend(a for a in aliases if a)
        for cand in candidates:
            hit = self._by_key.get((cand, skill_key))
            if hit is not None:
                return hit
        return None

    def overlay_digest(
        self,
        category_id: UUID | str | None,
        skill_key: str,
        *,
        aliases: tuple[str, ...] = (),
        extra_verified_notes: tuple[dict[str, Any], ...] = (),
    ) -> str | None:
        hit = self.get(category_id, skill_key, aliases=aliases)
        if hit is None:
            return None
        return compute_overlay_digest(hit, extra_verified_notes=extra_verified_notes)

    def all_overlays(self) -> tuple[CategoryOverlay, ...]:
        return tuple(self._by_key.values())

    def mount_context(
        self,
        category_id: UUID | str | None,
        skills,
        *,
        session=None,
        tenant_id: UUID | None = None,
        aliases: tuple[str, ...] = (),
    ) -> tuple[dict[str, Any] | None, dict[str, str]]:
        """Build dynamic context payload + per-skill overlay_digest map for loaded skills."""
        if category_id is None or not skills:
            return None, {}
        db_notes = _fetch_verified_category_scope_notes(session, tenant_id, category_id)
        entries: list[dict[str, Any]] = []
        digests: dict[str, str] = {}
        bound_id = str(category_id)
        for skill in skills:
            key = skill.key if hasattr(skill, "key") else str(skill)
            hit = self.get(category_id, key, aliases=aliases)
            if hit is None:
                continue
            entry = hit.to_context_entry(
                extra_verified_notes=db_notes,
                bound_category_id=bound_id,
            )
            entries.append(entry)
            digests[key] = entry["overlay_digest"]
        if not entries:
            return None, {}
        return (
            {
                "business_fact": True,
                "instruction": False,
                "label": OVERLAY_LABEL,
                "category_id": bound_id,
                "overlays": entries,
            },
            digests,
        )


CONTEXT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "business_fact": {"const": True},
        "instruction": {"const": False},
        "label": {"type": "string"},
        "category_id": {"type": "string"},
        "overlays": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "business_fact": {"const": True},
                    "instruction": {"const": False},
                    "category_id": {"type": "string"},
                    "skill_key": {"type": "string"},
                    "version": {"type": "string"},
                    "overlay_digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "checklist": {"type": "array", "items": {"type": "string"}},
                    "standards": {"type": "array", "items": {"type": "string"}},
                    "npi_focus": {"type": "array", "items": {"type": "string"}},
                    "verified_scope_notes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "note_id": {"type": "string"},
                                "statement": {"type": "string"},
                                "revision": {"type": "integer", "minimum": 1},
                                "verified": {"const": True},
                            },
                            "required": ["note_id", "statement", "revision", "verified"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": [
                    "business_fact",
                    "instruction",
                    "category_id",
                    "skill_key",
                    "version",
                    "overlay_digest",
                    "checklist",
                    "standards",
                    "npi_focus",
                    "verified_scope_notes",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["business_fact", "instruction", "label", "category_id", "overlays"],
    "additionalProperties": False,
}
