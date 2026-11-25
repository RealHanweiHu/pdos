import type { Discipline } from "@/lib/project-plan-view";

export type ActivationMode = "all" | "stage_gated";
export type StageDef = { key: string; name: string; node: string };
export type OutcomeDef = {
  key: string;
  name: string;
  stage: string;
  role: string;
  redline: boolean;
  waivable: boolean;
  collaborator_roles: string[];
  when_any: string[];
};
export type MetricDef = { key: string; name: string; stage: string; minimum_percent: number };
export type FreezePointDef = {
  key: string;
  name: string;
  stage: string;
  scope: string;
  when_any: string[];
};
export type CategoryAttributeDef = { key: string; name: string; affects_full_path: boolean };
export type TaskBlueprintDef = {
  key: string;
  title: string;
  stage: string;
  discipline: Discipline;
  role: string;
  deliverable: string;
  outcome_keys: string[];
  depends_on: string[];
  min_days: number;
  max_days: number;
  when_any: string[];
};

export type FrameworkDoc = {
  activation_mode: ActivationMode;
  definition_review_roles: string[];
  custom_attributes: CategoryAttributeDef[];
  stages: StageDef[];
  outcomes: OutcomeDef[];
  metrics: MetricDef[];
  freeze_points: FreezePointDef[];
  task_blueprints: TaskBlueprintDef[];
};

export type RoleOption = { key: string; name: string; active?: boolean };
export type AttributeOption = { key: string; name: string; affects_full_path: boolean; custom?: boolean };
export type FrameworkPreset = {
  key: string;
  name: string;
  description: string;
  framework: Partial<FrameworkDoc>;
};

export const FALLBACK_ROLES: RoleOption[] = [
  { key: "product_manager", name: "产品经理" },
  { key: "project_manager", name: "项目经理" },
  { key: "industrial_design", name: "ID" },
  { key: "mechanical", name: "结构" },
  { key: "electronics", name: "电子" },
  { key: "software", name: "软件" },
  { key: "quality", name: "品质" },
  { key: "certification", name: "认证" },
  { key: "test_engineering", name: "测试工程" },
  { key: "process_factory", name: "工艺/工厂" },
  { key: "procurement_supply", name: "采购/供应链" },
  { key: "battery_safety", name: "电池安全" },
];

export const FALLBACK_BUILTIN_ATTRIBUTES: AttributeOption[] = [
  { key: "has_battery", name: "含电池", affects_full_path: true },
  { key: "needs_new_mold", name: "需开新模/改模", affects_full_path: true },
  { key: "needs_new_certification", name: "需新增法规认证", affects_full_path: true },
  { key: "first_use_key_component", name: "首用关键元器件/新工艺", affects_full_path: true },
  { key: "has_lithium_battery", name: "含锂电池", affects_full_path: false },
  { key: "has_pressurized_chamber", name: "含承压/高温腔体", affects_full_path: false },
  { key: "has_firmware_or_app", name: "含固件/App软件", affects_full_path: false },
  { key: "has_id_enclosure_change", name: "含外观/壳体变更", affects_full_path: false },
  { key: "has_pcba_change", name: "含主板/PCBA变更", affects_full_path: false },
  { key: "is_line_transfer", name: "产线转移/新工厂导入", affects_full_path: false },
  { key: "has_rf_wireless", name: "含无线射频/天线", affects_full_path: false },
  { key: "has_water_or_food_contact", name: "含涉水/食品接触材料", affects_full_path: false },
  { key: "has_motor_acoustics", name: "含电机传动/声学指标", affects_full_path: false },
];

export function normalizeFramework(raw: Partial<FrameworkDoc> | null | undefined): FrameworkDoc {
  const source = raw ?? {};
  return {
    activation_mode: source.activation_mode === "stage_gated" ? "stage_gated" : "all",
    definition_review_roles: [...(source.definition_review_roles ?? [])],
    custom_attributes: (source.custom_attributes ?? []).map(attr => ({
      key: attr.key,
      name: attr.name,
      affects_full_path: Boolean(attr.affects_full_path),
    })),
    stages: (source.stages ?? []).map(stage => ({
      key: stage.key,
      name: stage.name,
      node: stage.node,
    })),
    outcomes: (source.outcomes ?? []).map(outcome => ({
      key: outcome.key,
      name: outcome.name,
      stage: outcome.stage,
      role: outcome.role,
      redline: Boolean(outcome.redline),
      waivable: Boolean(outcome.waivable),
      collaborator_roles: [...(outcome.collaborator_roles ?? [])],
      when_any: [...(outcome.when_any ?? [])],
    })),
    metrics: (source.metrics ?? []).map(metric => ({
      key: metric.key,
      name: metric.name,
      stage: metric.stage,
      minimum_percent: Number(metric.minimum_percent ?? 90),
    })),
    freeze_points: (source.freeze_points ?? []).map(fp => ({
      key: fp.key,
      name: fp.name,
      stage: fp.stage,
      scope: fp.scope,
      when_any: [...(fp.when_any ?? [])],
    })),
    task_blueprints: (source.task_blueprints ?? []).map(bp => ({
      key: bp.key,
      title: bp.title,
      stage: bp.stage,
      discipline: bp.discipline === "engineering" ? "engineering" : "npi",
      role: bp.role,
      deliverable: bp.deliverable,
      outcome_keys: [...(bp.outcome_keys ?? [])],
      depends_on: [...(bp.depends_on ?? [])],
      min_days: Number(bp.min_days ?? 2),
      max_days: Number(bp.max_days ?? 4),
      when_any: [...(bp.when_any ?? [])],
    })),
  };
}

export function serializeFramework(doc: FrameworkDoc): Record<string, unknown> {
  return {
    ...(doc.activation_mode !== "all" ? { activation_mode: doc.activation_mode } : {}),
    ...(doc.definition_review_roles.length ? { definition_review_roles: doc.definition_review_roles } : {}),
    ...(doc.custom_attributes.length ? { custom_attributes: doc.custom_attributes } : {}),
    stages: doc.stages,
    outcomes: doc.outcomes.map(outcome => ({
      key: outcome.key,
      name: outcome.name,
      stage: outcome.stage,
      role: outcome.role,
      redline: outcome.redline,
      when_any: outcome.when_any,
      ...(outcome.waivable ? { waivable: true } : {}),
      ...(outcome.collaborator_roles.length ? { collaborator_roles: outcome.collaborator_roles } : {}),
    })),
    metrics: doc.metrics,
    ...(doc.freeze_points.length
      ? {
          freeze_points: doc.freeze_points.map(fp => ({
            key: fp.key,
            name: fp.name,
            stage: fp.stage,
            scope: fp.scope,
            ...(fp.when_any.length ? { when_any: fp.when_any } : {}),
          })),
        }
      : {}),
    ...(doc.task_blueprints.length
      ? {
          task_blueprints: doc.task_blueprints.map(bp => ({
            key: bp.key,
            title: bp.title,
            stage: bp.stage,
            discipline: bp.discipline,
            role: bp.role,
            deliverable: bp.deliverable,
            outcome_keys: bp.outcome_keys,
            depends_on: bp.depends_on,
            min_days: bp.min_days,
            max_days: bp.max_days,
            ...(bp.when_any.length ? { when_any: bp.when_any } : {}),
          })),
        }
      : {}),
  };
}

export function nextUniqueKey(prefix: string, used: Iterable<string>): string {
  const existing = new Set(used);
  let index = 1;
  while (existing.has(`${prefix}_${index}`)) index += 1;
  return `${prefix}_${index}`;
}

export function allConditionAttributes(
  builtins: AttributeOption[] | undefined,
  customs: CategoryAttributeDef[],
): AttributeOption[] {
  const base = builtins?.length ? builtins : FALLBACK_BUILTIN_ATTRIBUTES;
  const builtinKeys = new Set(base.map(item => item.key));
  return [
    ...base,
    ...customs
      .filter(item => !builtinKeys.has(item.key))
      .map(item => ({ ...item, custom: true })),
  ];
}

export function removeStageCascade(doc: FrameworkDoc, stageKey: string): FrameworkDoc {
  const removedOutcomes = new Set(doc.outcomes.filter(o => o.stage === stageKey).map(o => o.key));
  const removedBlueprints = new Set(doc.task_blueprints.filter(bp => bp.stage === stageKey).map(bp => bp.key));
  return {
    ...doc,
    stages: doc.stages.filter(s => s.key !== stageKey),
    outcomes: doc.outcomes.filter(o => o.stage !== stageKey),
    metrics: doc.metrics.filter(m => m.stage !== stageKey),
    freeze_points: doc.freeze_points.filter(fp => fp.stage !== stageKey),
    task_blueprints: doc.task_blueprints
      .filter(bp => bp.stage !== stageKey)
      .map(bp => ({
        ...bp,
        outcome_keys: bp.outcome_keys.filter(ok => !removedOutcomes.has(ok)),
        depends_on: bp.depends_on.filter(dep => !removedBlueprints.has(dep)),
      })),
  };
}

export function removeOutcomeCascade(doc: FrameworkDoc, outcomeKey: string): FrameworkDoc {
  return {
    ...doc,
    outcomes: doc.outcomes.filter(o => o.key !== outcomeKey),
    task_blueprints: doc.task_blueprints.map(bp => ({
      ...bp,
      outcome_keys: bp.outcome_keys.filter(ok => ok !== outcomeKey),
    })),
  };
}

export function removeBlueprintCascade(doc: FrameworkDoc, bpKey: string): FrameworkDoc {
  return {
    ...doc,
    task_blueprints: doc.task_blueprints
      .filter(bp => bp.key !== bpKey)
      .map(bp => ({
        ...bp,
        depends_on: bp.depends_on.filter(dep => dep !== bpKey),
      })),
  };
}
