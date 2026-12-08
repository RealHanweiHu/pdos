"""Finite explicit settings. No authority, tool or learning controls."""

from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from pdos_next.core.schema_base import StrictModel

AnswerLanguage = Literal["auto", "zh-CN", "zh-TW", "en", "ja"]
ResponseDetail = Literal["brief", "balanced", "detailed"]
Role = Literal[
    "product", "engineering", "quality", "manufacturing", "supply", "management", "other"
]
# Where the app opens when no page is named (D40). Navigation only; never authority.
DefaultHome = Literal["work", "inbox", "projects", "cockpit"]


class CockpitFilters(StrictModel):
    """One saved cockpit filter (D405): ids or names the cockpit itself offers; never scope."""

    set: str = Field(default="", max_length=64)
    category: str = Field(default="", max_length=64)
    owner: str = Field(default="", max_length=64)
    customer: str = Field(default="", max_length=200)
    focus: str = Field(default="", max_length=64)

    @field_validator("set", "category", "owner", "customer", "focus")
    @classmethod
    def single_line(cls, value):
        if any(ord(char) < 32 for char in value):
            raise ValueError("A saved filter is a single display value")
        return value


class CockpitSavedView(StrictModel):
    name: str = Field(min_length=1, max_length=40)
    view: CockpitFilters

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("A view name is a single display label")
        return value


class Preferences(StrictModel):
    answer_language: AnswerLanguage = "auto"
    response_detail: ResponseDetail = "balanced"
    role: Role | None = None
    department: str | None = Field(default=None, max_length=80)
    favorite_category_ids: list[UUID] = Field(default_factory=list, max_length=10)
    favorite_project_ids: list[UUID] = Field(default_factory=list, max_length=10)
    # Interface settings (D40): the default home and whether the navigation shows how
    # many items need me. Stored with the rest; never part of a Run's context.
    default_home: DefaultHome = "work"
    pending_reminders: bool = Field(default=True, strict=True)
    # D811 F7: 立项书 this person archived from their own list. Hides them for this person
    # only; nobody else's list, access or the proposal itself changes.
    archived_proposal_ids: list[UUID] = Field(default_factory=list, max_length=500)
    # D405: the project cockpit's saved views, so they follow the person across devices.
    # Filters only: the cockpit still reads under the person's current access.
    cockpit_views: list[CockpitSavedView] = Field(default_factory=list, max_length=20)

    @field_validator("department")
    @classmethod
    def clean_department(cls, value):
        if value and any(ord(char) < 32 for char in value):
            raise ValueError("Department must be a single display label")
        return value or None

    @field_validator("cockpit_views")
    @classmethod
    def unique_views(cls, value):
        if len({view.name for view in value}) != len(value):
            raise ValueError("Saved view names must be unique")
        return value

    @field_validator("favorite_category_ids", "favorite_project_ids", "archived_proposal_ids")
    @classmethod
    def unique_ids(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("Navigation candidates must be unique")
        return value


class PreferenceSave(StrictModel):
    expected_revision: int = Field(ge=0, le=2147483646, strict=True)
    preferences: Preferences


class NavigationOptions(StrictModel):
    kind: Literal["category", "project"]
    query: str = Field(default="", max_length=100)
    cursor: UUID | None = None
    page_size: int = Field(default=30, ge=1, le=100)
