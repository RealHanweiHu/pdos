"""Deterministic NPI rules. A plan proposes work; the framework defines required outcomes."""

from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StrictBool, model_serializer, model_validator

from pdos_next.core.schema_base import StrictModel

Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
ProjectType = Literal["new_product", "derivative"]
ActivationMode = Literal["all", "stage_gated"]

BUILTIN_ATTRIBUTES: tuple[tuple[str, str, bool], ...] = (
    ("has_battery", "含电池", True),
    ("needs_new_mold", "需开新模/改模", True),
    ("needs_new_certification", "需新增法规认证", True),
    ("first_use_key_component", "首用关键元器件/新工艺", True),
    ("has_lithium_battery", "含锂电池", False),
    ("has_pressurized_chamber", "含承压/高温腔体", False),
    ("has_firmware_or_app", "含固件/App软件", False),
    ("has_id_enclosure_change", "含外观/壳体变更", False),
    ("has_pcba_change", "含主板/PCBA变更", False),
    ("is_line_transfer", "产线转移/新工厂导入", False),
    ("has_rf_wireless", "含无线射频/天线", False),
    ("has_water_or_food_contact", "含涉水/食品接触材料", False),
    ("has_motor_acoustics", "含电机传动/声学指标", False),
)

PATH_FIELDS = tuple(key for key, _label, full in BUILTIN_ATTRIBUTES if full)
RISK_FIELDS = tuple(key for key, _label, _full in BUILTIN_ATTRIBUTES)
# Backward-compatible type alias; custom category attributes are validated on Framework.
Risk = Key
PERMANENT = {"eol_test_capability": "pvt", "first_production_release": "mp"}
MINUTES_PER_WORKDAY = 480


class CategoryAttribute(StrictModel):
    key: Key
    name: str = Field(min_length=1, max_length=80)
    affects_full_path: StrictBool = False


class Stage(StrictModel):
    key: Key
    name: str = Field(min_length=1, max_length=100)
    node: str = Field(min_length=1, max_length=100)


class Outcome(StrictModel):
    key: Key
    stage: Key
    name: str = Field(min_length=1, max_length=200)
    role: Key
    when_any: tuple[Key, ...] = ()
    redline: StrictBool = False

    @property
    def waivable(self):
        return bool(self.when_any) and not self.redline


class Metric(StrictModel):
    key: Key
    stage: Key
    name: str = Field(min_length=1, max_length=100)
    minimum_percent: int = Field(ge=0, le=100, strict=True)


class FreezePoint(StrictModel):
    key: Key
    stage: Key
    name: str = Field(min_length=1, max_length=120)
    scope: str = Field(min_length=1, max_length=300)
    when_any: tuple[Key, ...] = ()

    @model_serializer(mode="wrap")
    def omit_unconditional(self, handler):
        # An unconditional freeze point is stored without `when_any`, so a stored
        # framework document reads back unchanged.
        data = handler(self)
        if not self.when_any:
            data.pop("when_any", None)
        return data


class TaskBlueprint(StrictModel):
    key: Key
    stage: Key
    title: str = Field(min_length=1, max_length=200)
    deliverable: str = Field(min_length=1, max_length=500)
    role: Key
    discipline: Literal["engineering", "npi"] = "npi"
    outcome_keys: tuple[Key, ...] = ()
    depends_on: tuple[Key, ...] = ()
    when_any: tuple[Key, ...] = ()
    min_days: int = Field(default=3, ge=1, le=365, strict=True)
    max_days: int = Field(default=5, ge=1, le=365, strict=True)

    @model_validator(mode="after")
    def valid_bounds(self) -> Self:
        if self.min_days > self.max_days:
            raise ValueError("任务蓝图最短天数不能大于最长天数")
        if len(set(self.outcome_keys)) != len(self.outcome_keys):
            raise ValueError("任务蓝图关联成果键不能重复")
        if len(set(self.depends_on)) != len(self.depends_on) or self.key in self.depends_on:
            raise ValueError("任务蓝图前置依赖不能重复或自引用")
        return self


class Framework(StrictModel):
    stages: tuple[Stage, ...] = Field(min_length=1, max_length=16)
    outcomes: tuple[Outcome, ...] = Field(min_length=1, max_length=200)
    metrics: tuple[Metric, ...] = Field(default=(), max_length=30)
    definition_review_roles: tuple[Key, ...] | None = Field(
        default=None, min_length=1, max_length=30
    )
    activation_mode: ActivationMode = "all"
    custom_attributes: tuple[CategoryAttribute, ...] = Field(default=(), max_length=40)
    freeze_points: tuple[FreezePoint, ...] = Field(default=(), max_length=30)
    task_blueprints: tuple[TaskBlueprint, ...] = Field(default=(), max_length=300)

    @property
    def known_attribute_keys(self) -> frozenset[str]:
        return frozenset(RISK_FIELDS) | {attr.key for attr in self.custom_attributes}

    @property
    def extra_path_fields(self) -> tuple[str, ...]:
        return tuple(attr.key for attr in self.custom_attributes if attr.affects_full_path)

    @model_serializer(mode="wrap")
    def omit_legacy_defaults(self, handler):
        data = handler(self)
        if self.definition_review_roles is None:
            data.pop("definition_review_roles", None)
        if self.activation_mode == "all":
            data.pop("activation_mode", None)
        if not self.custom_attributes:
            data.pop("custom_attributes", None)
        if not self.freeze_points:
            data.pop("freeze_points", None)
        if not self.task_blueprints:
            data.pop("task_blueprints", None)
        return data

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.definition_review_roles and len(set(self.definition_review_roles)) != len(
            self.definition_review_roles
        ):
            raise ValueError("规格协审专业不能重复")
        custom_keys = [attr.key for attr in self.custom_attributes]
        if len(custom_keys) != len(set(custom_keys)):
            raise ValueError("品类条件特征键不能重复")
        allowed_attrs = self.known_attribute_keys
        stages = [stage.key for stage in self.stages]
        if len(stages) != len(set(stages)) or stages[0] != "planning" or "pvt" not in stages:
            raise ValueError("框架须以规划开始，保留独立 PVT 评审，阶段键不能重复")
        if "prototype_validation" in stages or ("evt" in stages) != ("dvt" in stages):
            raise ValueError("完整路径的 EVT 与 DVT 须成对，轻量路径的样机验证由系统生成")
        if "evt" in stages and stages.index("dvt") != stages.index("evt") + 1:
            raise ValueError("EVT 与 DVT 须相邻且依次排列")
        for items in (self.outcomes, self.metrics, self.freeze_points):
            keys = [item.key for item in items]
            if len(keys) != len(set(keys)) or any(item.stage not in stages for item in items):
                raise ValueError("成果、指标和冻结点各自须有唯一键，并引用框架内的阶段")
        for outcome in self.outcomes:
            if any(cond not in allowed_attrs for cond in outcome.when_any):
                raise ValueError(f"成果条件引用了未声明的特征键：{outcome.key}")
        for fp in self.freeze_points:
            if any(cond not in allowed_attrs for cond in fp.when_any):
                raise ValueError(f"冻结点条件引用了未声明的特征键：{fp.key}")
        by_key = {outcome.key: outcome for outcome in self.outcomes}
        for key, stage in PERMANENT.items():
            entry = by_key.get(key)
            if entry is None or entry.stage != stage or not entry.redline or entry.when_any:
                raise ValueError(f"永久红线须保留且无条件适用：{key}")
        freeze = by_key.get("specification_freeze")
        if freeze is None or freeze.stage != "planning" or freeze.when_any:
            raise ValueError("规划阶段须包含规格冻结")
        if self.task_blueprints:
            bp_keys = [bp.key for bp in self.task_blueprints]
            if len(bp_keys) != len(set(bp_keys)) or any(
                bp.key in stages for bp in self.task_blueprints
            ):
                raise ValueError("任务蓝图键须唯一且不能与阶段键同名")
            bp_map = {bp.key: bp for bp in self.task_blueprints}
            stage_idx = {s: idx for idx, s in enumerate(stages)}
            graph = {}
            for bp in self.task_blueprints:
                if bp.stage not in stage_idx:
                    raise ValueError(f"任务蓝图引用未知阶段：{bp.key}")
                if any(ok not in by_key for ok in bp.outcome_keys):
                    raise ValueError(f"任务蓝图引用未知成果：{bp.key}")
                if any(by_key[ok].stage != bp.stage for ok in bp.outcome_keys):
                    raise ValueError(f"任务蓝图关联成果须属于同一阶段：{bp.key}")
                if any(cond not in allowed_attrs for cond in bp.when_any):
                    raise ValueError(f"任务蓝图条件引用未声明的特征键：{bp.key}")
                for dep in bp.depends_on:
                    if dep not in bp_map:
                        raise ValueError(f"任务蓝图前置任务不存在：{bp.key} -> {dep}")
                    if stage_idx[bp_map[dep].stage] > stage_idx[bp.stage]:
                        raise ValueError(f"任务蓝图不能依赖后续阶段任务：{bp.key} -> {dep}")
                graph[bp.key] = set(bp.depends_on)
            try:
                list(TopologicalSorter(graph).static_order())
            except CycleError as exc:
                raise ValueError("任务蓝图存在循环依赖") from exc
        return self


class Source(StrictModel):
    kind: Literal[
        "framework_outcome",
        "definition",
        "category_knowledge",
        "design_rule",
        "field_quality_issue",
        "parameter",
        "test_template",
        "g0_open_item",
        "artifact",
    ]
    id: UUID
    revision: int = Field(ge=1, strict=True)
    key: Key | None = None

    @property
    def ref(self):
        return self.kind, str(self.id), self.revision, self.key


class TaskBasis(StrictModel):
    role: Key
    deliverable: str = Field(min_length=1, max_length=500)
    stage: Key | None = None
    outcome_keys: tuple[Key, ...] = Field(default=(), max_length=40)
    sources: tuple[Source, ...] = Field(min_length=1, max_length=30)

    @model_serializer(mode="wrap")
    def omit_none_stage(self, handler):
        data = handler(self)
        if self.stage is None:
            data.pop("stage", None)
        return data


class PlanBasis(StrictModel):
    framework_id: UUID
    framework_revision: int = Field(ge=1, strict=True)
    tasks: dict[str, TaskBasis] = Field(min_length=1, max_length=500)
    milestones: dict[Key, str] = Field(max_length=16)


def attributes(definition, framework: Framework | None = None):
    """Only canonical, known definition fields count. Contradictory data stays unknown."""
    allowed = framework.known_attribute_keys if framework is not None else frozenset(RISK_FIELDS)
    observations = {}
    labels = {"是": True, "yes": True, "true": True, "否": False, "no": False, "false": False}
    for spec in definition["specs"]:
        key = spec["key"]
        if key not in allowed:
            continue
        value = labels.get(spec.get("text")) if spec["availability"] == "known" else None
        observations.setdefault(key, set()).add(value)
    return {
        key: next(iter(values))
        for key, values in observations.items()
        if len(values) == 1 and None not in values
    }


def path_for(facts, *, force_full=False, extra_path_fields: tuple[str, ...] = ()):
    required = PATH_FIELDS + tuple(extra_path_fields)
    return (
        "light" if not force_full and all(facts.get(key) is False for key in required) else "full"
    )


def _stage_key_for_path(key: str, path: str) -> str:
    return "prototype_validation" if path == "light" and key in {"evt", "dvt"} else key


def applicable(framework: Framework, facts, path):
    stages = [
        (
            Stage(key="prototype_validation", name="样机验证", node="样机验证评审")
            if stage.key == "evt" and path == "light"
            else stage
        )
        for stage in framework.stages
        if stage.key != "dvt" or path != "light"
    ]
    outcomes = [
        outcome.model_copy(update={"stage": _stage_key_for_path(outcome.stage, path)})
        for outcome in framework.outcomes
        if not outcome.when_any or any(facts.get(key) is not False for key in outcome.when_any)
    ]
    metrics = [
        metric.model_copy(update={"stage": _stage_key_for_path(metric.stage, path)})
        for metric in framework.metrics
    ]
    return stages, outcomes, metrics


def applicable_freeze_points(framework: Framework, facts: dict, path: str) -> list[FreezePoint]:
    return [
        fp.model_copy(update={"stage": _stage_key_for_path(fp.stage, path)})
        for fp in framework.freeze_points
        if not fp.when_any or any(facts.get(key) is not False for key in fp.when_any)
    ]


def applicable_blueprints(
    framework: Framework,
    facts: dict,
    path: str,
    waived_keys: set[str] | frozenset[str] = frozenset(),
) -> list[TaskBlueprint]:
    """Filter blueprints by conditions/waivers and bridge dependencies across pruned tasks."""
    if not framework.task_blueprints:
        return []
    raw_parents = {bp.key: list(bp.depends_on) for bp in framework.task_blueprints}
    kept: dict[str, TaskBlueprint] = {}
    for bp in framework.task_blueprints:
        if bp.when_any and all(facts.get(cond) is False for cond in bp.when_any):
            continue
        active_outcomes = tuple(k for k in bp.outcome_keys if k not in waived_keys)
        if bp.outcome_keys and not active_outcomes:
            continue
        kept[bp.key] = bp.model_copy(
            update={
                "stage": _stage_key_for_path(bp.stage, path),
                "outcome_keys": active_outcomes,
            }
        )

    memo: dict[str, tuple[str, ...]] = {}

    def resolved_deps(key: str) -> tuple[str, ...]:
        if key in memo:
            return memo[key]
        acc: list[str] = []
        for parent in raw_parents.get(key, ()):
            targets = (parent,) if parent in kept else resolved_deps(parent)
            for item in targets:
                if item != key and item not in acc:
                    acc.append(item)
        memo[key] = tuple(acc)
        return memo[key]

    return [bp.model_copy(update={"depends_on": resolved_deps(bp.key)}) for bp in kept.values()]


def blueprint_estimates(
    framework: Framework, facts: dict, path: str
) -> dict[tuple[str, str], tuple[int, int]]:
    return {
        ("framework_blueprint", bp.key): (
            bp.min_days * MINUTES_PER_WORKDAY,
            bp.max_days * MINUTES_PER_WORKDAY,
        )
        for bp in applicable_blueprints(framework, facts, path)
    }


def metric_result(metric, value):
    if value is None:
        return "unknown"
    return "met" if value >= metric.minimum_percent else "unmet"


def check(
    *,
    stages,
    outcomes,
    tasks,
    basis,
    sources,
    role_keys,
    estimates=None,
    waived_keys=(),
    allow_human_estimate=False,
):
    """Return stable, addressable errors. estimates maps authorized references to minute bounds."""
    issues = []

    def issue(code, key):
        issues.append({"code": code, "key": key})

    estimates = estimates or {}
    stage_keys = {stage.key for stage in stages}
    outcome_keys = {outcome.key for outcome in outcomes}
    outcome_roles = {outcome.key: outcome.role for outcome in outcomes}
    keys = {task.key for task in tasks}
    if len(keys) != len(tasks):
        issue("DUPLICATE_TASK", None)
    for key in sorted(keys ^ basis.tasks.keys()):
        issue("TASK_BASIS_MISMATCH", key)
    graph = {}
    covered = set()
    owner_covered = set()
    for task in sorted(tasks, key=lambda entry: entry.key):
        graph[task.key] = set(task.depends_on)
        if any(key not in keys for key in task.depends_on):
            issue("MISSING_DEPENDENCY", task.key)
        entry = basis.tasks.get(task.key)
        if not entry:
            continue
        if task.key in stage_keys or task.duration_min_minutes == task.duration_max_minutes == 0:
            issue("STAGE_NODE_AS_TASK", task.key)
        if entry.stage is not None and entry.stage not in stage_keys:
            issue("STAGE_NODE_AS_TASK", task.key)
        if entry.role not in role_keys:
            issue("ROLE_UNAVAILABLE", task.key)
        refs = {source.ref for source in entry.sources}
        if not refs <= sources:
            issue("SOURCE_OUTSIDE_BASIS", task.key)
        if (
            len(set(entry.outcome_keys)) != len(entry.outcome_keys)
            or not set(entry.outcome_keys) <= outcome_keys
        ):
            issue("OUTCOME_UNAVAILABLE", task.key)
        for key in entry.outcome_keys:
            if outcome_roles.get(key) == entry.role:
                owner_covered.add(key)
        bounds = (task.duration_min_minutes, task.duration_max_minutes)
        blueprint_ok = (
            task.estimate_source == "framework_blueprint"
            and estimates.get(("framework_blueprint", task.key)) == bounds
        )
        human_ok = (
            allow_human_estimate
            and task.estimate_source == "human_estimate"
            and type(bounds[0]) is int
            and type(bounds[1]) is int
            and 0 < bounds[0] <= bounds[1] <= 525600
        )
        historical_ok = task.estimate_source == "category_historical" and (
            estimates.get(("category_historical", task.key)) == bounds
            or any(
                estimates.get(("category_historical_outcome", key)) == bounds
                for key in entry.outcome_keys
            )
            or estimates.get(("category_historical_role", entry.role)) == bounds
        )
        if (
            bounds != (None, None)
            and not blueprint_ok
            and not human_ok
            and not historical_ok
            and not any(
                estimates.get((source.ref, task.key)) == bounds
                and task.estimate_source == str(source.id)
                for source in entry.sources
            )
        ):
            issue("DURATION_UNSUPPORTED", task.key)
        covered.update(entry.outcome_keys)
    try:
        ordered = list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        issue("DEPENDENCY_CYCLE", " → ".join(error.args[1]))
        ordered = []
    for outcome in sorted(outcomes, key=lambda entry: entry.key):
        if outcome.key in waived_keys:
            continue
        if outcome.key not in covered:
            issue("REDLINE_UNCOVERED" if outcome.redline else "OUTCOME_UNCOVERED", outcome.key)
        elif outcome.key not in owner_covered:
            issue("OUTCOME_ROLE_MISMATCH", outcome.key)

    outputs = {}
    for key in ordered:
        entry = basis.tasks.get(key)
        outputs[key] = set(entry.outcome_keys if entry else ()).union(
            *(outputs[dependency] for dependency in graph.get(key, ()))
        )
    for key in sorted(stage_keys | basis.milestones.keys()):
        target = basis.milestones.get(key)
        if key not in stage_keys or target not in keys:
            issue("MILESTONE_BINDING_INVALID", key)
        elif ordered and any(
            outcome.stage == key
            and outcome.key not in waived_keys
            and outcome.key not in outputs[target]
            for outcome in outcomes
        ):
            issue("MILESTONE_EXIT_NOT_COVERED", key)
    bound = set(basis.milestones.values())
    reachable = set()
    for key in reversed(ordered):
        if key in bound or key in reachable:
            reachable.update(graph.get(key, ()))
            reachable.add(key)
    if ordered:
        for key in sorted(keys - reachable):
            issue("TASK_HAS_NO_STAGE_EXIT", key)
    return issues
