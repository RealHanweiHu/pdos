from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_serializer, model_validator

from pdos_next.core.schema_base import StrictModel


class Ref(StrictModel):
    id: UUID
    revision: int = Field(ge=1, strict=True)


class Payload(StrictModel):
    project_id: UUID
    expected_project_revision: int = Field(ge=1, strict=True)
    expected_governance_revision: int = Field(ge=0, strict=True)
    reason: str = Field(min_length=3, max_length=2000)


class AdoptPayload(Payload):
    template: Literal["standard@1", "derivative@1", "small-change@1", "framework"]
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)


class BaselinePayload(Payload):
    plan: Ref
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)


class MetricBinding(StrictModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    projections: tuple[Ref, ...] = Field(default=(), max_length=30)
    pilot_results: tuple[Ref, ...] = Field(default=(), max_length=30)

    @model_serializer(mode="wrap")
    def omit_unused_basis(self, handler):
        value = handler(self)
        for key in ("projections", "pilot_results"):
            if not getattr(self, key):
                value.pop(key, None)
        return value

    @model_validator(mode="after")
    def unique_results(self):
        if bool(self.projections) == bool(self.pilot_results):
            raise ValueError("每项指标须选择对应领域的一类固定结果")
        refs = self.projections or self.pilot_results
        if len({ref.id for ref in refs}) != len(refs):
            raise ValueError("同一指标不能重复绑定测试结果")
        return self


class ReviewPayload(Payload):
    stage_id: UUID
    release_package: Ref | None = None
    metric_bindings: tuple[MetricBinding, ...] = Field(default=(), max_length=30)
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)

    @model_serializer(mode="wrap")
    def preserve_existing_semantics(self, handler):
        value = handler(self)
        if not self.metric_bindings:
            value.pop("metric_bindings", None)
        return value

    @model_validator(mode="after")
    def unique_metrics(self):
        if len({item.key for item in self.metric_bindings}) != len(self.metric_bindings):
            raise ValueError("阶段指标绑定不能重复")
        return self


class MilestonePayload(Payload):
    stage_id: UUID
    task_key: str = Field(min_length=1, max_length=80)
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)


class FollowUp(StrictModel):
    task: Ref
    owner_id: UUID
    due_date: date


class OutcomeBindPayload(Payload):
    stage_id: UUID
    outcome_key: str = Field(min_length=1, max_length=80)
    evidence: Ref
    confirmation_token: str | None = Field(default=None, min_length=20, max_length=128)


class RiskCosignPayload(Payload):
    review: Ref
    check_keys: tuple[Annotated[str, Field(min_length=1, max_length=200)], ...] = Field(
        min_length=1, max_length=60
    )
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)

    @model_validator(mode="after")
    def unique_checks(self):
        if len(set(self.check_keys)) != len(self.check_keys):
            raise ValueError("同一评审检查项只能选择一次")
        return self


class Condition(StrictModel):
    """P251 第 4 项: one open exit check carried into the next stage."""

    check_key: str = Field(min_length=1, max_length=200)
    owner_id: UUID
    due_date: date

    risk_reason: str | None = Field(default=None, min_length=3, max_length=2000)

    @model_serializer(mode="wrap")
    def omit_unsigned_reason(self, handler):
        result = handler(self)
        if self.risk_reason is None:
            result.pop("risk_reason", None)
        return result


class DecidePayload(Payload):
    review: Ref
    outcome: Literal["approved", "returned"]
    follow_ups: tuple[FollowUp, ...] = Field(default=(), max_length=30)
    # P251 第 4–6 项 (D820): pass with conditions, decide on the current basis after it
    # changed, and approve the plan baseline in the planning stage's decision.
    conditions: tuple[Condition, ...] = Field(default=(), max_length=60)
    basis_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    plan: Ref | None = None
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)

    @model_serializer(mode="wrap")
    def omit_unused(self, handler):
        value = handler(self)
        for key in ("conditions", "basis_digest", "plan"):
            if not getattr(self, key):
                value.pop(key, None)
        return value

    @model_validator(mode="after")
    def approved_follow_ups(self):
        if (self.follow_ups or self.conditions or self.plan) and self.outcome != "approved":
            raise ValueError("Follow-up work belongs to an approved stage decision")
        if len({item.task.id for item in self.follow_ups}) != len(self.follow_ups):
            raise ValueError("A stage follow-up task may occur only once")
        if len({item.check_key for item in self.conditions}) != len(self.conditions):
            raise ValueError("A stage condition may occur only once")
        return self


class WaivePayload(Payload):
    framework: Ref
    definition: Ref
    outcome_key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)


class ConditionResolvePayload(Payload):
    """P277 D954: project owner closes or waives a single carried stage condition by name."""

    condition_key: str = Field(min_length=1, max_length=200)
    action: Literal["close", "waive"]
    approval_token: str | None = Field(default=None, min_length=20, max_length=128)


OPERATIONS = {
    "work.stage.milestone.bind": (MilestonePayload, "T1", "stage.milestone_bound"),
    "work.stage.adopt": (AdoptPayload, "T1", "stage.adopted"),
    "work.baseline.approve": (BaselinePayload, "T2", "baseline.approved"),
    "work.stage.review.submit": (ReviewPayload, "T1", "stage.review_submitted"),
    "work.stage.decide": (DecidePayload, "T2", "stage.decided"),
    "work.outcome.bind": (OutcomeBindPayload, "T1", "stage.outcome_bound"),
    "work.stage.risk.cosign": (RiskCosignPayload, "T2", "stage.risk_cosigned"),
    "work.stage.condition.resolve": (ConditionResolvePayload, "T2", "stage.condition_resolved"),
    "work.outcome.waive": (WaivePayload, "T2", "project.outcome_waived"),
}
