/**
 * 本周一页（D812，确认稿 P240）· the read, and the same page as a printable document.
 *
 * The server lays the manager cockpit's own rows out as one page and adds the week's changes;
 * nothing here computes a figure. The printable document is plain HTML with its own few styles,
 * so printing does not drag the application's layout along.
 */
import { formatDay, formatMoment } from "@/lib/format-time";

export type WeeklyApi = <T>(path: string) => Promise<T>;
export type WeeklyLine = {
  id: string; name: string; category: string | null; owner: string | null; new: boolean;
  stage: string | null; stage_adopted: boolean; health: { state: string; label: string; reason: string | null };
  next_node: string | null; baseline: string | null; forecast: string | null; delay_days: number | null;
  cost_delta: string | null; currency: string | null; cost_note?: string | null; open_issues: number; opened: number; closed: number;
  gates_passed: { stage: string | null; at: string }[];
  update: { first_sentence: string; at: string; this_week: boolean } | null; update_missing: boolean;
};
export type WeeklyBrief = {
  version: "weekly-brief/v1"; as_of: string; since: string; basis: string; text: string;
  headline: {
    projects: number; health: { state: string; label: string; count: number }[]; delayed: number; over_cost: number;
    issues_opened: number; issues_closed: number; issues_open: number; gates_passed: number; new_projects: number;
    updates_published: number; updates_missing: number; unavailable: number;
  };
  delayed: WeeklyLine[]; over_cost: WeeklyLine[]; at_risk: WeeklyLine[]; issue_changes: WeeklyLine[]; projects: WeeklyLine[];
};

export function weeklyBriefPath(): string {
  // The dates are written in the reader's own zone, like the rest of their pages (D799).
  let zone = ""; try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone ?? ""; } catch { zone = ""; }
  return `v1/personal/project-cockpit/weekly${zone ? `?timezone=${encodeURIComponent(zone)}` : ""}`;
}
export async function readWeeklyBrief(api: WeeklyApi): Promise<WeeklyBrief> {
  const value = await api<WeeklyBrief>(weeklyBriefPath());
  if (!value || value.version !== "weekly-brief/v1" || typeof value.text !== "string" || !value.headline || !Array.isArray(value.projects)
    || !["delayed", "over_cost", "at_risk", "issue_changes"].every(key => Array.isArray((value as Record<string, unknown>)[key]))) throw new Error("本周一页的返回内容无法识别，请刷新后重试。");
  return value;
}

export const costText = (line: Pick<WeeklyLine, "cost_delta" | "currency"> & { cost_note?: string | null }) => {
  // D848: no gap when target and estimate are on different bases; the reason is shown instead.
  if (line.cost_delta === null) return line.cost_note ?? "未估算";
  const delta = Number(line.cost_delta), unit = line.currency ? ` ${line.currency}` : "";
  const note = line.cost_note ? `（${line.cost_note}）` : "";
  return (delta === 0 ? "单件与目标持平" : delta > 0 ? `单件高出 ${line.cost_delta}${unit}` : `单件低于目标 ${line.cost_delta.replace(/^-/, "")}${unit}`) + note;
};
export const nodeText = (line: WeeklyLine, now?: Date) => !line.next_node ? "—"
  : `${line.next_node}${line.forecast ? ` · ${formatDay(line.forecast, { now })}` : ""}${line.delay_days ? ` · 晚 ${line.delay_days} 天` : ""}`;
export const updateText = (line: WeeklyLine, now?: Date) => line.update ? `${formatDay(line.update.at, { now })} · ${line.update.first_sentence}` : line.update_missing ? "周报逾期未发" : "还没有周报";
export const periodText = (brief: Pick<WeeklyBrief, "since" | "as_of">) => { const now = new Date(brief.as_of); return `${formatDay(brief.since, { now })} 至 ${formatDay(brief.as_of, { now })}`; };

const escape = (value: string) => value.replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]!);

/** One self-contained A4 page: the same figures and rows, no scripts, no application chrome. */
export function weeklyBriefDocument(brief: WeeklyBrief): string {
  const now = new Date(brief.as_of), h = brief.headline;
  const tiles: [string, string][] = [
    ["在办项目", String(h.projects)], ["延期", String(h.delayed)], ["成本超目标", String(h.over_cost)],
    ["本周新开问题", String(h.issues_opened)], ["本周关闭问题", String(h.issues_closed)], ["未关问题", String(h.issues_open)],
  ];
  const summary = brief.text.split("\n\n")[0].split("\n").slice(1);
  const rows = brief.projects.map(line => `<tr><td><b>${escape(line.name)}</b><br><small>${escape([line.category, line.owner].filter(Boolean).join(" · "))}</small></td><td>${escape(line.stage ?? "未采用阶段框架")}</td><td>${escape(line.health.label)}${line.health.reason ? `<br><small>${escape(line.health.reason)}</small>` : ""}</td><td>${escape(nodeText(line, now))}</td><td>${escape(costText(line))}</td><td>${line.open_issues}${line.opened || line.closed ? `<br><small>本周 +${line.opened} / −${line.closed}</small>` : ""}</td><td>${escape(updateText(line, now))}</td></tr>`).join("");
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>项目周报 ${escape(periodText(brief))}</title><style>
@page{size:A4;margin:14mm}body{font:12px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#111;margin:0}
h1{font-size:18px;margin:0 0 2px}p.meta{color:#555;margin:0 0 12px;font-size:11px}
.tiles{display:grid;grid-template-columns:repeat(6,1fr);gap:8px;margin:0 0 12px}.tiles div{border:1px solid #ccc;border-radius:6px;padding:6px 8px}.tiles small{display:block;color:#555;font-size:10.5px}.tiles b{font-size:18px}
ul{margin:0 0 12px;padding-left:18px}table{width:100%;border-collapse:collapse;font-size:11px}th,td{border-bottom:1px solid #ddd;padding:5px 6px;text-align:left;vertical-align:top}th{color:#555;font-weight:600}small{color:#555}
</style></head><body><h1>项目周报</h1><p class="meta">${escape(periodText(brief))} · 截至 ${escape(formatMoment(brief.as_of, { now }))} · ${escape(brief.basis)}</p>
<div class="tiles">${tiles.map(([label, value]) => `<div><small>${escape(label)}</small><b>${escape(value)}</b></div>`).join("")}</div>
<ul>${summary.map(line => `<li>${escape(line)}</li>`).join("")}</ul>
<table><thead><tr><th>项目</th><th>阶段</th><th>健康度</th><th>下一节点</th><th>成本</th><th>未关问题</th><th>最近进展</th></tr></thead><tbody>${rows || `<tr><td colspan="7">当前没有可见的在办项目。</td></tr>`}</tbody></table></body></html>`;
}
