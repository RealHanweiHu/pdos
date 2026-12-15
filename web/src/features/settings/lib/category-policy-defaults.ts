// D984 / walkthrough N5: pure parts of the category default policy panel.
// The category default policy feeds build readiness, change control and quality
// policy. A category opened without one used to be stuck with no way to register it here.
export type PolicySettings = {
  risk: "low" | "medium" | "high" | "critical";
  independent_verification: boolean;
  change_quality_signature: boolean;
  release_publication_required: boolean;
  capa_minimum_records: number;
};
export type PolicyReading = {
  revision: number;
  template: string;
  template_name?: string;
  settings: PolicySettings;
  can_edit: boolean;
  category_revision: number;
};
export type PolicyRequest = {
  settings: PolicySettings;
  expected_revision: number;
  reason: string;
  idempotency_key: string;
};

export const riskNames: Record<PolicySettings["risk"], string> = {
  low: "低", medium: "中", high: "高", critical: "极高",
};

export function policyRequest(reading: PolicyReading, settings: PolicySettings, reason: string): PolicyRequest {
  return {
    settings,
    expected_revision: reading.revision,
    reason: reason.trim(),
    idempotency_key: crypto.randomUUID(),
  };
}

// Walkthrough N5: a policy change is confirmed once (T1) against an explicit list of what
// changes, like other governance settings, instead of taking effect on the first click.
const show = (key: keyof PolicySettings, value: PolicySettings[keyof PolicySettings]): string =>
  key === "risk" ? riskNames[value as PolicySettings["risk"]] : typeof value === "boolean" ? value ? "是" : "否" : String(value);
const settingNames: Record<keyof PolicySettings, string> = {
  risk: "风险等级", capa_minimum_records: "纠正措施最少记录数",
  independent_verification: "需要独立验证", change_quality_signature: "变更须质量会签", release_publication_required: "放行须正式发布",
};
export function policyChanges(before: PolicySettings, after: PolicySettings, first: boolean): { label: string; before: string | null; after: string }[] {
  return (Object.keys(settingNames) as (keyof PolicySettings)[])
    .filter(key => first || before[key] !== after[key])
    .map(key => ({ label: settingNames[key], before: first ? null : show(key, before[key]), after: show(key, after[key]) }));
}

