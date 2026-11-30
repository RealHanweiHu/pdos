"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { ConnectedModelSettings } from "./model-configuration/connected-settings";
import { ConnectedEmbeddingSettings } from "./model-configuration/embedding-settings";
import { ConnectedAgentSkills } from "./model-configuration/agent-skills";
import { useQualityHolds } from "./model-configuration/skill-quality";
import { ConnectedAgentBudgets, MemberAgentBudgets } from "./model-configuration/agent-budgets";
import { ConnectedMcpManagement } from "./model-configuration/mcp-management";
import { ConnectedProviderAgreements } from "./model-configuration/provider-agreements";
import { ConnectedAutomationRules } from "./automation-rules";
import { DingTalkSettings } from "./dingtalk-settings";
import { PersonalPreferences } from "./personal-preferences";
import { GettingStartedRestore, OnboardingHint } from "@/features/my-work/getting-started";
import { PersonalMemory } from "./personal-memory";
import { MemoryPolicySettings } from "./memory-policy-settings";
import { SkillRevisions } from "./skill-revisions";
import { AccountManagement } from "./accounts";
import { WorkCalendarSettings } from "./work-calendar";
import { RoleCatalogSettings } from "./role-catalog";
import { NpiFrameworkSettings } from "./npi-frameworks";
import { Button } from "@/components/ui/button";
import { readProjectIndex } from "@/lib/portfolio-reads";
import { memberRows, readTeams, responsibilityText, type MemberRow, type Participant, type ProjectRef } from "./lib/member-responsibilities";
import { chooseSettingsSection, settingsSections, useSettingsSection } from "./lib/settings-sections";
import styles from "./platform-settings.module.css";

// Tenant-wide pages: no category scope selector (D214 accounts, D221 working calendar).
const tenantTabs = new Set(["preferences", "accounts", "calendar", "roles"]);
function Retained({ active, children }: { active: boolean; children: ReactNode }) {
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  return active || visited ? <div hidden={!active} className={styles.retained}>{children}</div> : null;
}
function Members({ categoryId }: { categoryId: string }) {
  const [attempt, setAttempt] = useState(0);
  const [reading, setReading] = useState<{ rows: MemberRow[]; projects: number; elsewhere: number; unavailable: number; error: string } | null>(null);
  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        // Grant holders are the category scope; responsibilities come from the
        // project teams (D33) of the projects this person can currently read.
        const [participants, portfolio] = await Promise.all([
          browserApi<{ items: Participant[] }>(`v1/categories/${categoryId}/participants`),
          readProjectIndex(browserApi).catch(() => null),
        ]);
        const projects: ProjectRef[] = (portfolio?.projects ?? []).filter(entry => entry.category.id === categoryId)
          .map(entry => ({ id: entry.project.id, name: entry.project.name, categoryId, productId: entry.product.id }));
        const { teams, unavailable } = await readTeams(browserApi, projects);
        if (active) setReading({ rows: memberRows(participants.items, teams), projects: projects.length, elsewhere: (portfolio?.projects.length ?? 0) - projects.length, unavailable: unavailable + (portfolio ? portfolio.readErrors.length : 1), error: "" });
      } catch (error) {
        if (active) setReading({ rows: [], projects: 0, elsewhere: 0, unavailable: 0, error: error instanceof Error ? error.message : "成员暂不可读。" });
      }
    })();
    return () => { active = false; };
  }, [categoryId, attempt]);
  if (!reading) return <p role="status">正在读取当前品类成员与项目责任…</p>;
  if (reading.error) return <div role="alert"><p>{reading.error}</p><Button size="sm" variant="outline" onClick={() => setAttempt(n => n + 1)}>重新读取成员</Button></div>;
  return <>
    <div className={styles.tableScroll}><table className={styles.table}><thead><tr><th>成员</th><th>责任</th><th>范围</th></tr></thead><tbody>{reading.rows.map(row => <tr key={row.id}>
      <td>{row.name}</td>
      <td>{row.assignments.length ? <ul className={styles.assignments}>{row.assignments.map(assignment => <li key={assignment.projectId}>{responsibilityText(assignment)}<small>{assignment.projectName}</small></li>)}</ul> : <span className={styles.muted}>暂无项目责任</span>}</td>
      <td>{row.categoryMember ? "当前品类" : "仅项目成员 · 需要品类授权"}{row.assignments.length > 0 && <small className={styles.cellNote}>参与 {row.assignments.length} 个项目</small>}</td>
    </tr>)}</tbody></table></div>
    {!reading.rows.length && <p className={styles.note}>当前没有可展示的成员。</p>}
    {reading.unavailable > 0 && <p className={styles.note} role="status">有 {reading.unavailable} 处项目团队暂不可读，以上责任可能不完整。<Button size="xs" variant="ghost" onClick={() => setAttempt(n => n + 1)}>重新读取</Button></p>}
    {/* U18: say whose list this is, and where the projects are when this category has none. */}
    <p className={styles.note}>这里只列上方所选品类的成员，不是工作区的全部账户。责任取自这个品类下你能看到的 {reading.projects} 个项目的团队{reading.projects === 0 && reading.elsewhere > 0 ? `；你能看到的 ${reading.elsewhere} 个项目都在别的品类，请在上方切换品类查看` : ""}。角色名称不授予权限，成员与角色在项目“更多 → 团队”里调整。</p>
  </>;
}

function ScopedSettings({ categoryId, principalId, tab, onOpenRun, modelView, administrator }: { categoryId: string; principalId: string; tab: string; onOpenRun: (runId: string, categoryId: string) => void; modelView: string; administrator: boolean }) {
  const api = useMemo(() => categoryTransport(categoryId, browserApi), [categoryId]);
  const [integration, setIntegration] = useState("connections");
  const integrationTabs = [["connections", "外部连接"], ["agreements", "服务商协议"]];
  return <>
    <Retained active={tab === "members"}><Members categoryId={categoryId}/></Retained>
    <Retained active={tab === "frameworks"}><NpiFrameworkSettings api={api} categoryId={categoryId} principalId={principalId}/></Retained>
    <Retained active={tab === "pai"}>
      <Retained active={tab === "pai" && modelView === "embedding"}><ConnectedEmbeddingSettings api={api} categoryId={categoryId} principalId={principalId}/></Retained>
      <Retained active={tab === "pai" && modelView === "skills"}><ConnectedAgentSkills api={api} principalId={principalId} categoryId={categoryId}/></Retained>
      <Retained active={tab === "pai" && modelView === "budgets"}><div className="space-y-4"><ConnectedAgentBudgets api={api} principalId={principalId} categoryId={categoryId}/>{administrator && <MemberAgentBudgets api={api} principalId={principalId} categoryId={categoryId}/>}</div></Retained>
      <Retained active={tab === "pai" && modelView === "rules"}><ConnectedAutomationRules api={browserApi} principalId={principalId} categoryId={categoryId} onOpenRun={onOpenRun}/></Retained>
      {administrator && <Retained active={tab === "pai" && modelView === "memory"}><div className="space-y-4"><MemoryPolicySettings key={`memory-policy:${principalId}`}/><SkillRevisions key={`skill-revisions:${principalId}`}/></div></Retained>}
    </Retained>
    <Retained active={tab === "integrations"}>
      <nav className={styles.subnav} aria-label="集成与治理设置">{integrationTabs.map(([id, label]) => <button type="button" key={id} aria-pressed={integration === id} onClick={() => setIntegration(id)}>{label}</button>)}</nav>
      <Retained active={tab === "integrations" && integration === "connections"}><ConnectedMcpManagement api={api} principalId={principalId} categoryId={categoryId}/></Retained>
      <Retained active={tab === "integrations" && integration === "agreements"}><ConnectedProviderAgreements api={api} principalId={principalId} categoryId={categoryId}/></Retained>
    </Retained>
  </>;
}

export function PlatformSettings({ categories, initialCategoryId, principalId, preferences, onOpenRun, administrator = false }: {
  categories: { id: string; name: string }[]; initialCategoryId: string; principalId: string; preferences: ReactNode; onOpenRun: (runId: string, categoryId: string) => void; administrator?: boolean;
}) {
  const requested = useSettingsSection();
  const tab = requested === "accounts" && !administrator ? "preferences" : requested;
  const [selected, setSelected] = useState(initialCategoryId);
  const categoryId = categories.find(item => item.id === selected)?.id ?? categories[0]?.id ?? "";
  const [modelView, setModelView] = useState("model");
  const api = useMemo(() => categoryTransport(categoryId, browserApi), [categoryId]);
  const holds = useQualityHolds(api, Boolean(categoryId) && administrator);
  const modelTabs = [["model", "模型选择"], ["embedding", "Embedding 索引"], ["skills", holds?.length ? `技能与资格 · ${holds.length} 待复审` : "技能与资格"], ["budgets", "预算与用量"], ["rules", "自动化规则"], ...(administrator ? [["memory", "记忆策略"]] : [])];
  const needsCategory = !tenantTabs.has(tab) && !(tab === "pai" && modelView === "model");
  return <section className={styles.page} aria-label="设置">
    <div className="workspace-page-heading"><div><h1>{settingsSections(administrator).flatMap(section => section.items).find(([id]) => id === tab)?.[1] ?? "设置"}</h1></div></div>
    <nav className={styles.tabs} aria-label="设置视图">{settingsSections(administrator).flatMap(section => section.items).map(([id, label]) => <button type="button" key={id} aria-pressed={tab === id} onClick={() => chooseSettingsSection(id)}>{label}</button>)}</nav>
    {administrator && ["accounts", "frameworks", "pai"].includes(tab) && <OnboardingHint hintKey="settings_admin"/>}
    <div hidden={tab !== "preferences"} className={styles.retained}>{preferences}<PersonalPreferences key={principalId}/><GettingStartedRestore key={`guide:${principalId}`} api={browserApi}/><PersonalMemory key={`memory:${principalId}`}/><DingTalkSettings key={`dingtalk:${principalId}`} principalId={principalId}/></div>
    {administrator && <Retained active={tab === "accounts"}><AccountManagement key={`accounts:${principalId}`}/></Retained>}
    <Retained active={tab === "calendar"}><WorkCalendarSettings key={`calendar:${principalId}`}/></Retained>
    <Retained active={tab === "roles"}><RoleCatalogSettings key={`roles:${principalId}`}/></Retained>
    {tab === "pai" && <nav className={styles.subnav} aria-label="小Pai设置">{modelTabs.map(([id, label]) => <button type="button" key={id} aria-pressed={modelView === id} onClick={() => setModelView(id)}>{label}</button>)}</nav>}
    <Retained active={tab === "pai" && modelView === "model"}>{administrator ? <ConnectedModelSettings key={principalId} api={browserApi} tenantWide/> : <p className={styles.note}>小Pai 使用当前租户的模型。请联系租户管理员切换模型。</p>}</Retained>
    {needsCategory && <div className={styles.scope}><label>品类范围<select value={categoryId} onChange={event => setSelected(event.target.value)}>{!categoryId && <option value="">暂无可用范围</option>}{categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label></div>}
    {categoryId ? <ScopedSettings key={`${principalId}:${categoryId}`} principalId={principalId} categoryId={categoryId} tab={tab} onOpenRun={onOpenRun} modelView={modelView} administrator={administrator}/> : needsCategory && <p className={styles.note}>当前没有可用的品类范围。</p>}
  </section>;
}
