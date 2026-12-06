/* P254: a new category starts with the process template 小Pai recommends for it.
   Run right after the person's own confirmed category creation, which says so: for each project
   type without any version yet, the recommended preset is saved and published by that same
   person through the ordinary draft and publish commands (a named publish, P83). Someone who
   may not manage templates gets nothing published here; administrators are reminded instead. */
import { normalizeFramework, serializeFramework, type FrameworkPreset } from "@/features/settings/lib/npi-framework-model";

type Api = <T>(path: string, body?: unknown) => Promise<T>;
type Kind = "new_product" | "derivative";
type Settings = {
  category_revision: number;
  can_manage: boolean;
  items: unknown[];
  presets?: FrameworkPreset[];
  recommended?: { key: string; name: string; reason: string } | null;
};
type Receipt = { id: string; subject_id: string; subject_revision: number };

export const KINDS: Kind[] = ["new_product", "derivative"];
export type TemplateOutcome = { published: { kind: Kind; name: string; reason: string }[]; notManager: boolean };

export async function adoptRecommendedTemplates(api: Api, categoryId: string): Promise<TemplateOutcome> {
  const outcome: TemplateOutcome = { published: [], notManager: false };
  for (const kind of KINDS) {
    const settings = await api<Settings>(`v1/categories/${categoryId}/npi-frameworks/${kind}/settings`);
    if (!settings.can_manage) { outcome.notManager = true; return outcome; }
    if (settings.items.length) continue;
    const presets = settings.presets ?? [];
    const preset = presets.find(item => item.key === settings.recommended?.key) ?? presets[0];
    if (!preset) continue;
    const reason = `建品类时启用推荐的研发流程模板「${preset.name}」`;
    const command = (operation: string, payload: Record<string, unknown>) => ({
      command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation,
      category_id: categoryId, product_id: null, expected_revision: settings.category_revision,
      source_read_set: [], payload,
    });
    const draft = await api<Receipt>(`v1/categories/${categoryId}/commands`, command("work.framework.draft", {
      project_type: kind, expected_framework_revision: 0, reason,
      framework: serializeFramework(normalizeFramework(preset.framework)),
    }));
    await api<Receipt>(`v1/categories/${categoryId}/commands`, command("work.framework.publish", {
      project_type: kind, expected_framework_revision: draft.subject_revision, action: "publish",
      framework_id: draft.subject_id, reason,
    }));
    outcome.published.push({ kind, name: preset.name, reason: settings.recommended?.reason ?? "" });
  }
  return outcome;
}

export function templateNotice(outcome: TemplateOutcome): string {
  if (outcome.notManager) return "研发流程模板需要租户管理员确认，已提醒管理员。";
  if (!outcome.published.length) return "";
  const names = [...new Set(outcome.published.map(item => item.name))].join("、");
  return `已启用小Pai 推荐的研发流程模板「${names}」（新品与派生），可在设置 → 研发流程模板里更换或调整。`;
}
