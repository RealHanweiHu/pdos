"""Named human changes beside a sealed category candidate."""

from typing import Literal

from pydantic import Field, ValidationError, model_serializer, model_validator

from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

EDITABLE = {
    "boundary": {"definition", "includes", "excludes", "criteria_note", "classification_rule"},
    "segment": {"segment", "jtbd", "channels", "regions"},
    "competitor": {"brand", "model"},
    "voice": {"label", "source_platform"},
    "regulation": {"instrument", "region", "applicability"},
    "research_question": {"question"},
    "verified_answer": {"question", "answer", "title"},
    "parameters": {
        "name",
        "unit",
        "standard_condition",
        "method",
        "acceptance_criterion",
        "change_note",
    },
}
LIST_FIELDS = {"includes", "excludes", "jtbd", "channels", "regions"}


class DraftFieldChange(StrictModel):
    group: Literal["knowledge", "parameters"]
    index: int = Field(ge=0, strict=True)
    field: str
    value: str | list[str] | None


class CategoryHumanEdits(StrictModel):
    name: str = Field(min_length=1, max_length=160)
    purpose: str = Field(min_length=1, max_length=4000)
    changes: list[DraftFieldChange] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_fields(self):
        keys = {(c.group, c.index, c.field) for c in self.changes}
        if len(keys) != len(self.changes):
            raise ValueError("同一字段只能修订一次")
        return self

    @model_serializer(mode="wrap")
    def preserve_original_contract(self, handler):
        result = handler(self)
        if not self.changes:
            result.pop("changes", None)
        return result


def revised_groups(groups, edits):
    if not edits or not edits.changes:
        return groups
    values = groups.model_dump(mode="json")
    for change in edits.changes:
        rows = values[change.group]
        if change.index >= len(rows):
            raise DomainError("VALIDATION_FAILED", "修订条目不在本次选择的草案中。", 422)
        row = rows[change.index]
        kind = row.get("kind", change.group)
        if change.field not in EDITABLE.get(kind, ()) or (
            (change.field in LIST_FIELDS) != isinstance(change.value, list)
        ):
            raise DomainError("VALIDATION_FAILED", "该字段不能作为草案正文修改。", 422)
        body = row["content"] if change.group == "knowledge" else row
        body[change.field] = change.value
    try:
        return type(groups).model_validate(values)
    except ValidationError as exc:
        raise DomainError(
            "VALIDATION_FAILED", "修改后的草案不完整，请核对必填内容与参数单位。", 422
        ) from exc
