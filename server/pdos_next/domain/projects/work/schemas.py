"""Closed public declarations and server-bound work snapshots."""

from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from pdos_next.schemas.verification.contracts import SourceRef

from .constants import ACCEPT, ASSIGN, CREATE, REVIEW, REVISE, START, STATUS, SUBMIT

Text = Annotated[str, Field(min_length=1, max_length=4000)]
Key = Annotated[str, Field(min_length=1, max_length=120)]
# P253: a task's own due date, stored in UTC; absent means none was set.
DueAt = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]
State = Literal[
    "proposed", "assigned", "accepted", "in_progress", "submitted", "completed", "cancelled"
]


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class VersionRef(DTO):
    id: UUID
    revision: int = Field(ge=1, strict=True)


class G0OpenItemRef(DTO):
    id: UUID
    decision_id: UUID


class Outcome(DTO):
    key: Key
    text: Text
    required: bool = Field(strict=True)


def unique_keys(values):
    return len({value.key for value in values}) == len(values)


DEFAULT_REASON = "页面办理"


class Payload(DTO):
    project_id: UUID
    sources: tuple[SourceRef, ...] = ()
    reason: Text = DEFAULT_REASON

    @field_validator("reason", mode="before")
    @classmethod
    def default_reason(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_REASON
        return value

    @field_validator("sources")
    @classmethod
    def original_artifacts(cls, values):
        if any(value.kind != "artifact" for value in values):
            raise ValueError("Work commands require exact original artifact references")
        return values


class ConfirmedPayload(Payload):
    confirmation_token: Annotated[str, Field(min_length=20, max_length=128)] | None = None


class NpiTemplateRef(DTO):
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    project_type: Key
    phase_id: Key
    task_id: Key
    phase_code: Key
    phase_name: Key


class WorkSchedule(DTO):
    """P258 / D858: a task's own place in the plan (the engine's PlanTask, keyed by task id).

    A discipline label is not an appointment or qualification; dates are computed by the
    deterministic engine from these inputs, never typed as facts."""

    discipline: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    depends_on: tuple[UUID, ...] = Field(default=(), max_length=200)
    duration_min_minutes: int | None = Field(default=None, ge=0, le=525600, strict=True)
    duration_max_minutes: int | None = Field(default=None, ge=0, le=525600, strict=True)
    estimate_source: Annotated[str, Field(min_length=1, max_length=2000)] | None = None
    not_before: DueAt | None = None
    stage_key: Key | None = None
    role: Key | None = None

    @model_serializer(mode="wrap")
    def omit_absent(self, handler):
        return {key: value for key, value in handler(self).items() if value not in (None, [], ())}

    @model_validator(mode="after")
    def coherent(self):
        low, high = self.duration_min_minutes, self.duration_max_minutes
        if low is not None and high is not None and low > high:
            raise ValueError("最短工期不能大于最长工期")
        if (low is not None or high is not None) and not self.estimate_source:
            raise ValueError("已知工期须注明估计依据，未知工期保留空值")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError("前置任务不能重复")
        return self


class TaskCreatePayload(Payload):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    goal: Text
    outcomes: tuple[Outcome, ...] = Field(min_length=1)
    plan_task: VersionRef | None = None
    npi_template: NpiTemplateRef | None = None
    g0_open_item: G0OpenItemRef | None = None
    due_at: DueAt | None = None
    schedule: WorkSchedule | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        value = handler(self)
        if self.npi_template is None:
            value.pop("npi_template", None)
        if self.due_at is None:
            value.pop("due_at", None)
        if self.schedule is None:
            value.pop("schedule", None)
        return value

    @field_validator("outcomes")
    @classmethod
    def distinct(cls, values):
        if not unique_keys(values):
            raise ValueError("Task outcomes cannot repeat a key")
        return values


class TaskAssignPayload(ConfirmedPayload):
    task: VersionRef
    assignee_id: UUID
    recipient_id: UUID
    change_request: VersionRef | None = None
    due_at: DueAt | None = None

    @model_serializer(mode="wrap")
    def omit_change_request(self, handler):
        value = handler(self)
        if self.change_request is None:
            value.pop("change_request", None)
        if self.due_at is None:
            value.pop("due_at", None)
        return value


class MergeOutcomeLink(DTO):
    task: VersionRef
    source_key: Key
    target_key: Key


class TaskRevisePayload(ConfirmedPayload):
    task: VersionRef
    action: Literal["edit", "cancel", "merge", "split", "step_back", "replace_sources"]
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    goal: Text | None = None
    outcomes: tuple[Outcome, ...] | None = Field(default=None, min_length=1)
    merge_from: tuple[VersionRef, ...] = Field(default=(), max_length=20)
    split_into: tuple[VersionRef, ...] = Field(default=(), max_length=20)
    superseded_by: VersionRef | None = None
    change_request: VersionRef | None = None
    outcome_links: tuple[MergeOutcomeLink, ...] = ()
    due_at: DueAt | None = None
    schedule: WorkSchedule | None = None

    @model_serializer(mode="wrap")
    def omit_absent_links(self, handler):
        value = handler(self)
        if self.due_at is None:
            value.pop("due_at", None)
        if self.schedule is None:
            value.pop("schedule", None)
        if not self.merge_from:
            value.pop("merge_from", None)
        if not self.split_into:
            value.pop("split_into", None)
        if self.superseded_by is None:
            value.pop("superseded_by", None)
        if self.change_request is None:
            value.pop("change_request", None)
        if not self.outcome_links:
            value.pop("outcome_links", None)
        return value

    @model_validator(mode="after")
    def valid_revision(self):
        if self.action == "replace_sources" and (
            not self.sources
            or any(
                value is not None
                for value in (
                    self.title,
                    self.goal,
                    self.outcomes,
                    self.due_at,
                    self.schedule,
                )
            )
        ):
            raise ValueError("更换来源须提供当前原件，并保留任务内容")
        if self.action == "split":
            ids = [ref.id for ref in self.split_into]
            if len(ids) < 2 or self.task.id in ids or len(ids) != len(set(ids)):
                raise ValueError("拆分须引用至少两个不同的实际接续任务")
        elif self.split_into:
            raise ValueError("只有拆分可以指定接续任务")
        if self.action == "merge":
            if not self.merge_from or self.outcomes is None:
                raise ValueError("A merge needs exact source tasks and combined outcomes")
            ids = [ref.id for ref in self.merge_from]
            if self.task.id in ids or len(ids) != len(set(ids)):
                raise ValueError("A merge cannot contain itself or repeated tasks")
            refs = {(ref.id, ref.revision) for ref in self.merge_from}
            keys = [(link.task.id, link.source_key) for link in self.outcome_links]
            if len(keys) != len(set(keys)) or any(
                (link.task.id, link.task.revision) not in refs for link in self.outcome_links
            ):
                raise ValueError("成果映射须固定合并来源的准确任务版本与原成果键")
        elif self.merge_from:
            raise ValueError("Only a merge may carry source task identities")
        elif self.outcome_links:
            raise ValueError("只有合并可声明来源成果映射")
        if self.superseded_by is not None and (
            self.action != "cancel" or self.superseded_by.id == self.task.id
        ):
            raise ValueError("Only a cancelled source may link to a distinct retained task")
        if self.action == "step_back" and any(
            value is not None
            for value in (self.title, self.goal, self.outcomes, self.due_at, self.schedule)
        ):
            raise ValueError("撤回上一步只恢复本人上一步之前的状态，不改任务内容")
        if self.action in {"cancel", "split"} and any(
            value is not None
            for value in (self.title, self.goal, self.outcomes, self.due_at, self.schedule)
        ):
            raise ValueError("Cancellation preserves the original task scope")
        if self.action == "merge" and (self.due_at is not None or self.schedule is not None):
            raise ValueError("合并不改截止日期和排期；合并后再修改任务")
        if self.action == "edit" and all(
            value is None
            for value in (self.title, self.goal, self.outcomes, self.due_at, self.schedule)
        ):
            raise ValueError("A revision needs an explicit change")
        if self.outcomes is not None and not unique_keys(self.outcomes):
            raise ValueError("Revised outcomes cannot repeat a key")
        return self


class ClockFields(DTO):
    original_timezone: Key
    calendar_id: UUID | None = None

    @field_validator("original_timezone")
    @classmethod
    def timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Use an actual IANA timezone") from exc
        return value

    @field_validator("*", mode="after")
    @classmethod
    def utc(cls, value):
        if hasattr(value, "astimezone"):
            return value.astimezone(UTC)
        return value


class TaskAcceptPayload(ConfirmedPayload):
    task: VersionRef


class TaskStartPayload(ConfirmedPayload, ClockFields):
    task: VersionRef
    actual_at: AwareDatetime


class Result(DTO):
    key: Key
    text: Text
    status: Literal["present", "partial", "missing"]
    sources: tuple[SourceRef, ...] = ()

    @field_validator("sources")
    @classmethod
    def original_artifacts(cls, values):
        return Payload.original_artifacts(values)


class TaskSubmitPayload(TaskStartPayload):
    results: tuple[Result, ...] = Field(min_length=1)

    @field_validator("results")
    @classmethod
    def distinct(cls, values):
        if not unique_keys(values):
            raise ValueError("Submitted outcome identities cannot repeat")
        return values


class ReviewCheck(DTO):
    key: Key
    decision: Literal["accepted", "rejected", "unknown"]
    reason: Text = DEFAULT_REASON

    @field_validator("reason", mode="before")
    @classmethod
    def default_check_reason(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_REASON
        return value


class TaskReviewPayload(TaskStartPayload):
    decision: Literal["accepted", "returned"]
    checks: tuple[ReviewCheck, ...] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def return_requires_reason(cls, data):
        if isinstance(data, dict) and data.get("decision") == "returned":
            raw = data.get("reason")
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError("退回成果时须写明原因")
        return data

    @field_validator("checks")
    @classmethod
    def distinct(cls, values):
        if not unique_keys(values):
            raise ValueError("Reviewed outcome identities cannot repeat")
        return values


class StatusUpdatePayload(ConfirmedPayload):
    sources: tuple[SourceRef, ...] = ()
    fact_summary: Text
    next_steps: Text
    task_refs: tuple[VersionRef, ...] = ()

    @field_validator("task_refs")
    @classmethod
    def distinct(cls, values):
        if len({value.id for value in values}) != len(values):
            raise ValueError("Status updates cannot repeat a task identity")
        return values


class StatusWithdrawPayload(DTO):
    """P290: the publisher or the project owner withdraws one published weekly report."""

    project_id: UUID
    status_update_id: UUID
    reason: str = Field(min_length=1, max_length=1000)
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)


PAYLOADS = {
    CREATE: TaskCreatePayload,
    ASSIGN: TaskAssignPayload,
    ACCEPT: TaskAcceptPayload,
    START: TaskStartPayload,
    SUBMIT: TaskSubmitPayload,
    REVIEW: TaskReviewPayload,
    REVISE: TaskRevisePayload,
    STATUS: StatusUpdatePayload,
}


class TimeFact(ClockFields):
    actual_at: AwareDatetime
    actor_id: UUID
    recorded_at: AwareDatetime


class Submission(DTO):
    time: TimeFact
    results: tuple[Result, ...]


class Review(DTO):
    time: TimeFact
    decision: Literal["accepted", "returned"]
    checks: tuple[ReviewCheck, ...]
    # P251 item 9 (D821): the project owner reviewed for a recipient who can no longer act;
    # absent on the recipient's own review, so stored bodies are unchanged.
    on_behalf_of: UUID | None = None

    @model_serializer(mode="wrap")
    def omit_own_review(self, handler):
        value = handler(self)
        if self.on_behalf_of is None:
            value.pop("on_behalf_of", None)
        return value


class Cancellation(DTO):
    actor_id: UUID
    recorded_at: AwareDatetime
    reason: Text
    superseded_by: VersionRef | None = None
    split_into: tuple[VersionRef, ...] = ()

    @model_serializer(mode="wrap")
    def omit_absent_replacement(self, handler):
        value = handler(self)
        if self.superseded_by is None:
            value.pop("superseded_by", None)
        if not self.split_into:
            value.pop("split_into", None)
        return value


class TaskSnapshot(DTO):
    task_id: UUID
    revision: int = Field(ge=1)
    state: State
    title: Text
    goal: Text
    outcomes: tuple[Outcome, ...]
    plan_task: VersionRef | None = None
    npi_template: NpiTemplateRef | None = None
    g0_open_item: G0OpenItemRef | None = None
    cancellation: Cancellation | None = None
    merged_from: tuple[VersionRef, ...] = ()
    merged_outcome_links: tuple[MergeOutcomeLink, ...] = ()
    # P253: absent on tasks that never had one, so their stored bodies are unchanged.
    due_at: DueAt | None = None
    # P258 / D858: the task's place in the plan; absent on tasks that have none.
    schedule: WorkSchedule | None = None

    @model_serializer(mode="wrap")
    def omit_absent_cancellation(self, handler):
        result = handler(self)
        if self.due_at is None:
            result.pop("due_at", None)
        if self.schedule is None:
            result.pop("schedule", None)
        if self.cancellation is None:
            result.pop("cancellation", None)
        if not self.merged_from:
            result.pop("merged_from", None)
        if not self.merged_outcome_links:
            result.pop("merged_outcome_links", None)
        return result

    assignee_id: UUID | None = None
    recipient_id: UUID | None = None
    actual_start: TimeFact | None = None
    submission: Submission | None = None
    review: Review | None = None

    @model_validator(mode="after")
    def shape(self):
        if not self.outcomes or not unique_keys(self.outcomes):
            raise ValueError("The actual task needs distinct outcomes")
        if self.state not in {"proposed", "cancelled"} and (
            self.assignee_id is None or self.recipient_id is None
        ):
            raise ValueError("Assigned work must retain the actual assignee and recipient")
        if (self.state == "cancelled") != (self.cancellation is not None):
            raise ValueError("Cancelled work requires its named cancellation fact")
        return self


class StatusPlan(DTO):
    fact_summary: Text
    next_steps: Text
    task_refs: tuple[VersionRef, ...]
    actor_id: UUID
    recorded_at: AwareDatetime
