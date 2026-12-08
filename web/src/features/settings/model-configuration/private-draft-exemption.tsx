"use client";

/* D725②：私有草稿免资格直写（P165）的状态与自动降级阈值。
   The server computes everything (skill_quality.exempt_view): which operations the exemption
   covers, whether it applies right now, and the withdrawal / modification thresholds over the
   exempt writes of this skill and model version. This only lays it out; it decides nothing. */
import { formatMoment } from "@/lib/format-time";
import { candidateLabels } from "@/lib/domain-candidate";
import { breachLabels, ruleSummary, type QualityRule } from "@/features/settings/lib/skill-quality";

export type PrivateDraftExemption = {
  operations: string[]; skill_version: string; model_version: string | null; since: string | null;
  active: boolean; breach: string | null; rules: QualityRule[];
};

const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === "string" && !!value.trim();
const ruleShape = (value: unknown) => record(value) && text(value.key) && text(value.label) && Number.isSafeInteger(value.window) && typeof value.limit === "number" && text(value.state);

/** The server's value, or null when the skill has no exempt operation or the value is not complete. */
export function privateDraftExemption(value: unknown): PrivateDraftExemption | null {
  if (!record(value) || !Array.isArray(value.operations) || !value.operations.length || !value.operations.every(text)
    || !text(value.skill_version) || !(value.model_version === null || text(value.model_version)) || !(value.since === null || text(value.since))
    || typeof value.active !== "boolean" || !(value.breach === null || text(value.breach)) || !Array.isArray(value.rules) || !value.rules.every(ruleShape)) return null;
  return value as PrivateDraftExemption;
}

export function exemptionState(value: PrivateDraftExemption) {
  if (value.active) return "生效中：只写本人私有草稿时不需要资格，直接保存并署小Pai 名。";
  if (value.breach) return `已降回一次确认：${breachLabels[value.breach] ?? value.breach}。`;
  if (!value.model_version) return "未生效：当前没有可用的工作区模型。";
  return "未生效：技能未启用、资格已撤销或质量暂停，私有草稿也走一次确认。";
}

export function PrivateDraftExemptionStatus({ value, compact = false }: { value: unknown; compact?: boolean }) {
  const exemption = privateDraftExemption(value);
  if (!exemption) return null;
  const operations = exemption.operations.map(operation => candidateLabels[operation] ?? operation).join("、");
  return <section aria-label="私有草稿免资格直写" className="space-y-2 rounded-lg border border-border p-3 text-sm">
    <h4 className="font-medium">私有草稿免资格直写 · {operations}</h4>
    <p role={exemption.breach ? "alert" : undefined} className={exemption.breach ? "font-medium text-destructive" : undefined}>{exemptionState(exemption)}</p>
    {!compact && <>
      <p className="break-all text-muted-foreground">技能 {exemption.skill_version} · 模型 {exemption.model_version ?? "未登记"}{exemption.since ? ` · 自 ${formatMoment(exemption.since)} 起计` : " · 自最早一次免资格写入起计"}</p>
      <ul className="space-y-1">{exemption.rules.map(rule => <li key={rule.key} className="break-words">{ruleSummary(rule)}{rule.reason && <span className="block text-muted-foreground">{rule.reason}</span>}</li>)}</ul>
      <p className="text-muted-foreground">只适用于发起人本人负责、别人看不到、从未提交评审的草稿。越过任一阈值或有未关闭的质量暂停时自动降回一次确认；重新审阅并由负责人批准后按新窗口重新计。</p>
    </>}
  </section>;
}
