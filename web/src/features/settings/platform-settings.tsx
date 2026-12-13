"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import dynamic from "next/dynamic";
import { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { holdsSuffix, useQualityHolds } from "./lib/quality-holds";
import { PersonalPreferences } from "./personal-preferences";
import { OnboardingHint } from "@/features/my-work/getting-started";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { readProjectIndex } from "@/lib/portfolio-reads";
import { memberRows, readTeams, responsibilityText, type MemberRow, type Participant, type ProjectRef } from "./lib/member-responsibilities";
import { chooseSettingsSection, settingsSections, useSettingsSection } from "./lib/settings-sections";
import styles from "./platform-settings.module.css";

const sectionLoading = () => <ListSkeleton label="正在载入设置…" rows={4} />;

// Split non-default settings sections and collapsible details into on-demand chunks.
const ConnectedModelSettings = dynamic(() => import("./model-configuration/connected-settings").then(m => m.ConnectedModelSettings), { loading: sectionLoading });
const ConnectedEmbeddingSettings = dynamic(() => import("./model-configuration/embedding-settings").then(m => m.ConnectedEmbeddingSettings), { loading: sectionLoading });
const ConnectedAgentSkills = dynamic(() => import("./model-configuration/agent-skills").then(m => m.ConnectedAgentSkills), { loading: sectionLoading });
const ConnectedAgentBudgets = dynamic(() => import("./model-configuration/agent-budgets").then(m => m.ConnectedAgentBudgets), { loading: sectionLoading });
const MemberAgentBudgets = dynamic(() => import("./model-configuration/agent-budgets").then(m => m.MemberAgentBudgets), { loading: sectionLoading });
const ConnectedMcpManagement = dynamic(() => import("./model-configuration/mcp-management").then(m => m.ConnectedMcpManagement), { loading: sectionLoading });
const ConnectedProviderAgreements = dynamic(() => import("./model-configuration/provider-agreements").then(m => m.ConnectedProviderAgreements), { loading: sectionLoading });
const ConnectedAutomationRules = dynamic(() => import("./automation-rules").then(m => m.ConnectedAutomationRules), { loading: sectionLoading });
const DingTalkSettings = dynamic(() => import("./dingtalk-settings").then(m => m.DingTalkSettings), { loading: sectionLoading });
const GettingStartedRestore = dynamic(() => import("@/features/my-work/getting-started").then(m => m.GettingStartedRestore), { loading: sectionLoading });
const PersonalMemory = dynamic(() => import("./personal-memory").then(m => m.PersonalMemory), { loading: sectionLoading });
const MemoryPolicySettings = dynamic(() => import("./memory-policy-settings").then(m => m.MemoryPolicySettings), { loading: sectionLoading });
const SkillRevisions = dynamic(() => import("./skill-revisions").then(m => m.SkillRevisions), { loading: sectionLoading });
const AccountManagement = dynamic(() => import("./accounts").then(m => m.AccountManagement), { loading: sectionLoading });
const WorkCalendarSettings = dynamic(() => import("./work-calendar").then(m => m.WorkCalendarSettings), { loading: sectionLoading });
const RoleCatalogSettings = dynamic(() => import("./role-catalog").then(m => m.RoleCatalogSettings), { loading: sectionLoading });
const NpiFrameworkSettings = dynamic(() => import("./npi-frameworks").then(m => m.NpiFrameworkSettings), { loading: sectionLoading });
const ProfessionalGrantsSettings = dynamic(() => import("./professional-grants").then(m => m.ProfessionalGrantsSettings), { loading: sectionLoading });
const CategoryPolicyDefaults = dynamic(() => import("./category-policy-defaults").then(m => m.CategoryPolicyDefaults), { loading: sectionLoading });

// Only these views are actually scoped per category; tenant-wide tabs (skills, budgets,
// embedding, memory, integrations) reuse the active category transport silently without
// confusing admins with an unrelated category dropdown.
const categoryScopedTabs = new Set(["members", "professional-grants", "frameworks"]);
function Retained({ active, children }: { active: boolean; children: ReactNode }) {
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  return active || visited ? <div hidden={!active} className={styles.retained}>{children}</div> : null;
}
function LazyDetails({ summary, children }: { summary: string; children: ReactNode }) {
  const [opened, setOpened] = useState(false);
  return <details className="rounded-lg border border-border p-3" onToggle={event => { if (event.currentTarget.open && !opened) setOpened(true); }}>
    <summary className="cursor-pointer text-sm font-medium">{summary}</summary>
    {opened && <div className="mt-3">{children}</div>}
  </details>;
}
function Members({ categoryId, administrator = false }: { categoryId: string; administrator?: boolean }) {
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
    <p className={styles.note}>当前显示所选品类的成员及 {reading.projects} 个可见项目的团队责任{reading.projects === 0 && reading.elsewhere > 0 ? `（另有 ${reading.elsewhere} 个项目在其他品类，可在上方切换查看）` : ""}。{administrator && <Button size="sm" variant="ghost" onClick={() => chooseSettingsSection("accounts")}>去账户与邀请管理全部成员</Button>}</p>
  </>;
}

function ScopedSettings({ categoryId, principalId, tab, onOpenRun, modelView, administrator }: { categoryId: string; principalId: string; tab: string; onOpenRun: (runId: string, categoryId: string) => void; modelView: string; administrator: boolean }) {
  const api = useMemo(() => categoryTransport(categoryId, browserApi), [categoryId]);
  const [integration, setIntegration] = useState("connections");
  const integrationTabs = [["connections", "外部连接"], ["agreements", "服务商协议"]];
  return <>
    <Retained active={tab === "members"}><Members categoryId={categoryId} administrator={administrator}/></Retained>
    <Retained active={tab === "professional-grants"}><ProfessionalGrantsSettings api={api} categoryId={categoryId} principalId={principalId} administrator={administrator}/></Retained>
    <Retained active={tab === "frameworks"}><div className="space-y-6"><CategoryPolicyDefaults key={`policy:${categoryId}`} api={api} categoryId={categoryId}/><NpiFrameworkSettings api={api} categoryId={categoryId} principalId={principalId}/></div></Retained>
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
  const preferredCategory = categories.find(item => item.name !== "默认试点品类") ?? categories[0];
  const categoryId = categories.find(item => item.id === selected)?.id ?? preferredCategory?.id ?? "";
  const validModelViews = useMemo(() => new Set(["model", "skills", "budgets", "rules", "embedding", ...(administrator ? ["memory"] : [])]), [administrator]);
  const readModelView = () => {
    if (typeof window === "undefined") return "model";
    const requestedSub = new URLSearchParams(window.location.search).get("sub") ?? "";
    return validModelViews.has(requestedSub) ? requestedSub : "model";
  };
  const [modelView, setModelView] = useState(readModelView);
  useEffect(() => {
    const sync = () => {
      const requestedSub = new URLSearchParams(window.location.search).get("sub") ?? "";
      if (validModelViews.has(requestedSub)) setModelView(requestedSub);
    };
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [validModelViews]);
  const chooseModelView = (id: string) => {
    setModelView(id);
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (id === "model") params.delete("sub"); else params.set("sub", id);
      window.history.replaceState(null, "", `?${params}`);
    }
  };
  const api = useMemo(() => categoryTransport(categoryId, browserApi), [categoryId]);
  // D416: the count shows on the top tab too, so it is read on every settings view.
  const holds = useQualityHolds(api, Boolean(categoryId) && administrator);
  const modelTabs = [
    ["model", "默认模型"],
    ["skills", `技能${holdsSuffix(holds)}`],
    ["budgets", "预算与用量"],
    ["rules", "自动化"],
    ["embedding", "语义索引"],
    ...(administrator ? [["memory", "记忆策略"]] : []),
  ];
  const needsCategoryScope = categoryScopedTabs.has(tab) || (tab === "pai" && modelView === "rules");
  const needsTransportCategory = !new Set(["preferences", "accounts", "calendar", "roles"]).has(tab) && !(tab === "pai" && modelView === "model");
  const returnTo = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("returnTo") : null;
  const safeReturnTo = returnTo && returnTo.startsWith("/") && !returnTo.startsWith("//") ? returnTo : null;
  return <section className={styles.page} aria-label="设置">
    <div className="workspace-page-heading"><div><h1>{settingsSections(administrator).flatMap(section => section.items).find(([id]) => id === tab)?.[1] ?? "设置"}</h1></div>{safeReturnTo && <Button size="sm" variant="outline" asChild><a href={safeReturnTo}>返回原立项书</a></Button>}</div>
    <nav className={styles.tabs} aria-label="设置视图">{settingsSections(administrator).flatMap(section => section.items).map(([id, label]) => <button type="button" key={id} aria-pressed={tab === id} onClick={() => chooseSettingsSection(id)}>{label}{id === "pai" && holdsSuffix(holds)}</button>)}</nav>
    {administrator && ["accounts", "frameworks", "pai"].includes(tab) && <OnboardingHint hintKey="settings_admin"/>}
    <Retained active={tab === "preferences"}>
      {preferences}
      <PersonalPreferences key={principalId}/>
      <LazyDetails summary="钉钉绑定与推送"><DingTalkSettings key={`dingtalk:${principalId}`} principalId={principalId}/></LazyDetails>
      <LazyDetails summary="个人长期记忆管理"><PersonalMemory key={`memory:${principalId}`}/></LazyDetails>
      <LazyDetails summary="新手起步指引与操作指南"><GettingStartedRestore key={`guide:${principalId}`} api={browserApi}/></LazyDetails>
    </Retained>
    {administrator && <Retained active={tab === "accounts"}><AccountManagement key={`accounts:${principalId}`}/></Retained>}
    <Retained active={tab === "calendar"}><WorkCalendarSettings key={`calendar:${principalId}`}/></Retained>
    <Retained active={tab === "roles"}><RoleCatalogSettings key={`roles:${principalId}`}/></Retained>
    {tab === "pai" && <nav className={styles.subnav} aria-label="小Pai设置">{modelTabs.map(([id, label]) => <button type="button" key={id} aria-pressed={modelView === id} onClick={() => chooseModelView(id)}>{label}</button>)}</nav>}
    <Retained active={tab === "pai" && modelView === "model"}>{administrator ? <ConnectedModelSettings key={principalId} api={browserApi} tenantWide/> : <p className={styles.note}>小Pai 使用当前租户的模型。请联系租户管理员切换模型。</p>}</Retained>
    {needsCategoryScope && <div className={styles.scope}><label>品类范围<select value={categoryId} onChange={event => setSelected(event.target.value)}>{!categoryId && <option value="">暂无可用范围</option>}{categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label></div>}
    {categoryId ? <ScopedSettings key={`${principalId}:${categoryId}`} principalId={principalId} categoryId={categoryId} tab={tab} onOpenRun={onOpenRun} modelView={modelView} administrator={administrator}/> : needsTransportCategory && <p className={styles.note}>当前没有可用的品类范围。</p>}
  </section>;
}
