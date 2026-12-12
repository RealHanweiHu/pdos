"use client";

import { avatarStyle } from "@/components/ui/list-rows";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useTheme } from "next-themes";
import { ArrowClockwise, ArrowLeft, BookOpen, CaretRight, Cube, FolderSimple, Stack, Tray, GearSix, Kanban, List, ListChecks, MagnifyingGlass, Moon, SidebarSimple, SignOut, Sparkle, Sun, X, type Icon } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { browserApi, clearBrowserReadCache } from "@/lib/browser-api";
import { categoryGuideHref, defaultGlobalLocation, globalAreas, globalHref, normalizeGlobalSearch, productManagementCategories, productManagementHref, projectWorkbenchHref, resolveGlobalLocation, type GlobalArea, type GlobalLocation } from "@/lib/global-navigation";
import { chooseSettingsSection, settingsSections, useSettingsSection } from "@/features/settings/lib/settings-sections";
import { holdsSuffix, useQualityHolds } from "@/features/settings/lib/quality-holds";
import type { QualityHold } from "@/features/settings/lib/skill-quality";
import { SimilarHistoryPaiContext, similarHistoryMaterial } from "@/features/xiaopai/similar-history/similar-history-pai";
import { projectView } from "@/lib/project-workspace-navigation";
import { CategoryArea, Inbox, KnowledgeIndex, MyWork, PaiRail, PlatformSettings, prefetchArea, ProjectCockpit, ProjectList, ProjectSets } from "@/features/shell/area-entries";
import { rememberPortfolioProject, rememberProjectProduct, replacePortfolioProjects, type PortfolioProject, type ProjectIndexEntry } from "@/lib/portfolio-reads";
import type { PaiContext } from "@/features/xiaopai/pai-rail";
import { ObjectSearch } from "@/features/shell/object-search";
import { bareEntry, countText, defaultHomeArea, homeWaitMs, preferenceRole, readPendingCount, shellPreferences, type ShellPreferences } from "@/features/shell/lib/shell-preferences";
import { preferencesSavedEvent, type PersonalPreferences } from "@/lib/personal-preferences";
import { boardsReadEvent, type PersonalBoards } from "@/features/my-work/lib/personal-boards";
import styles from "./app-shell.module.css";

type Session = { name: string; principal_id: string; login_name?: string | null; administrator?: boolean };
type Category = { id: string; name: string; purpose: string; capabilities?: { product_management?: boolean } };
type PaiEntry = {
  key: string;
  principalId: string;
  context?: PaiContext;
  run?: { runId: string; categoryId: string };
};
type NavigationProject = { category: { id: string; name?: string }; product?: { id: string; name?: string }; project: { id: string; name: string; status: string; owner_id?: string } };
type NavigationProjectPage = { items: NavigationProject[]; next_cursor: string | null };

/** The width below which the 小Pai rail is a full-screen layer (same breakpoint as the stylesheet). */
const phoneWidth = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(max-width: 767px)").matches;
const areaIcons: Record<GlobalArea, Icon> = {
  work: ListChecks, inbox: Tray, pai: Sparkle, cockpit: Kanban, projects: FolderSimple, programs: Stack,
  category: Cube, knowledge: BookOpen, settings: GearSix,
};

function ThemeOptions() {
  const { theme, setTheme: apply } = useTheme();
  return <div className="workspace-segmented" role="group" aria-label="主题">{([{ value: "light", label: "亮色", Icon: Sun }, { value: "dark", label: "暗色", Icon: Moon }, { value: "system", label: "跟随系统", Icon: SidebarSimple }] as const).map(({ value, label, Icon }) => <button type="button" key={value} aria-pressed={theme === value} onClick={() => apply(value)}><Icon size={14} aria-hidden="true"/>{label}</button>)}</div>;
}

export function AppShell({ children, documentPage, runPage, localPreview = false, localSession = false }: { children?: ReactNode; documentPage?: { categoryId: string }; runPage?: { runId: string; categoryId?: string }; localPreview?: boolean; localSession?: boolean } = {}) {
  const runPageId = runPage?.runId ?? "";
  const documentCategoryId = documentPage?.categoryId ?? "";
  const documentMode = Boolean(documentCategoryId);
  const pageHref = (href: string) => (documentMode || Boolean(runPageId)) && href.startsWith("?") ? `/${href}` : href;
  const [auth, setAuth] = useState<"loading" | "signed_out" | "ready">("loading");
  const [session, setSession] = useState<Session | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [categoryReader, setCategoryReader] = useState<string | null>(null);
  const [categoriesError, setCategoriesError] = useState("");
  const [navigationProjects, setNavigationProjects] = useState<NavigationProject[]>([]);
  const [projectsError, setProjectsError] = useState("");
  const [entryError, setEntryError] = useState("");
  const [location, setLocation] = useState<GlobalLocation>(runPageId ? { area: "pai", categoryId: runPage?.categoryId ?? "", projectId: "" } : defaultGlobalLocation);
  const [openedProduct, setOpenedProduct] = useState<{ projectId: string; productId: string } | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [shortcutKey, setShortcutKey] = useState("⌘K");
  const [paiOpen, setPaiOpen] = useState(false);
  const [paiEntry, setPaiEntry] = useState<PaiEntry | null>(null);
  const [guideVisit, setGuideVisit] = useState(0);
  const lastArea = useRef<GlobalArea | null>(null);
  const updateMaterialContext = useCallback((context: PaiContext | null) => {
    setPaiEntry(entry => {
      const selected = entry?.context;
      if (!entry || !selected?.material || !context || context.categoryId !== selected.categoryId) return entry;
      // Only the editor explicitly attached to this conversation may update its draft.
      const next = context.material;
      if (next && (next.kind !== selected.material.kind || next.id !== selected.material.id)) return entry;
      return { ...entry, context: { ...selected, material: next } };
    });
  }, []);
  const [interfacePreferences, setInterfacePreferences] = useState<ShellPreferences | null>(null);
  const [userRole, setUserRole] = useState<PersonalPreferences["role"]>(null);
  const [pendingCount, setPendingCount] = useState<number | null>(null);
  const homeApplied = useRef(false);
  // D341: a bare entry waits briefly for the saved home instead of flashing 我的工作 first.
  const [homeReady, setHomeReady] = useState(false);
  const mobileDialog = useRef<HTMLDialogElement>(null);
  const mobileTrigger = useRef<HTMLButtonElement>(null);
  const searchControl = useRef<HTMLDivElement>(null);
  const { resolvedTheme, setTheme } = useTheme();
  const loadGeneration = useRef(0);

  const load = useCallback(async () => {
    const generation = ++loadGeneration.current;
    const read = async () => {
      const initialSearch = typeof window === "undefined" ? "" : normalizeGlobalSearch(window.location.search).search;
      const initialLocation = runPageId
        ? { area: "pai" as const, categoryId: runPage?.categoryId ?? "", projectId: "" }
        : documentCategoryId
          ? { area: "category" as const, categoryId: documentCategoryId, projectId: "" }
          : resolveGlobalLocation(initialSearch);
      // D903: on 项目列表 (non-cockpit tab) and 项目集, request the full 100-item page once so
      // both the sidebar's 6 navigation shortcuts and the page's readPortfolio() reuse one request.
      const needsFullProjects = !documentMode && !runPageId && (
        (initialLocation.area === "projects" && new URLSearchParams(initialSearch).get("tab") !== "cockpit")
        || initialLocation.area === "programs"
      );
      // Fire session, categories, navigation projects, preferences and the active area's chunk +
      // primary read in parallel to eliminate the cold-open waterfall.
      const sessionReq = browserApi<Session>("v1/session");
      const categoriesReq = browserApi<Category[]>("v1/categories");
      const projectsReq = browserApi<NavigationProjectPage>(
        needsFullProjects ? "v1/personal/projects?page_size=100" : "v1/personal/projects?page_size=6&view=navigation",
      );
      // Warm preferences in the browser read cache concurrently; consumed by the preferences effect below.
      void browserApi<unknown>("v1/personal/preferences").catch(() => undefined);
      if (!documentMode && !runPageId && typeof prefetchArea === "function") {
        prefetchArea(initialLocation.area, {
          search: initialSearch,
          categoryId: initialLocation.categoryId,
          projectId: initialLocation.projectId,
          warmData: true,
        });
      }
      // Avoid unhandled rejections if session fails with 401 before the sibling reads settle.
      void categoriesReq.catch(() => undefined);
      void projectsReq.catch(() => undefined);
      const who = await sessionReq;
      if (generation !== loadGeneration.current) return;
      // Settle categories alongside session so the sidebar "产品" entry renders on frame 1 without layout shift.
      await categoriesReq.then(list => {
        if (generation !== loadGeneration.current) return;
        setCategoryReader(who.principal_id);
        setCategories(list);
        setCategoriesError("");
        if (!documentMode && !runPageId && initialLocation.area === "knowledge" && typeof prefetchArea === "function") {
          prefetchArea("knowledge", {
            search: initialSearch,
            categoryId: initialLocation.categoryId,
            categoryIds: list.map(item => item.id),
            warmData: true,
          });
        }
      }, error => {
        if (generation !== loadGeneration.current) return;
        setCategoryReader(who.principal_id);
        setCategories([]);
        setCategoriesError(error.message);
      });
      if (generation !== loadGeneration.current) return;
      setSession(who);
      setAuth("ready");
      await projectsReq.then(page => {
        if (generation !== loadGeneration.current) return;
        if (needsFullProjects && page.next_cursor === null) {
          replacePortfolioProjects(browserApi, who.principal_id, page.items as unknown as PortfolioProject[]);
        } else {
          for (const item of page.items) {
            if (item.product?.id) rememberProjectProduct(item.project.id, item.product.id);
            if (needsFullProjects) rememberPortfolioProject(browserApi, who.principal_id, item as unknown as PortfolioProject);
          }
        }
        setNavigationProjects(page.items.slice(0, 6));
        setProjectsError("");
        if (!documentMode && !runPageId && initialLocation.area === "cockpit" && initialLocation.projectId && typeof prefetchArea === "function") {
          prefetchArea("cockpit", {
            search: initialSearch,
            categoryId: initialLocation.categoryId,
            projectId: initialLocation.projectId,
            warmData: true,
          });
        }
      }, error => {
        if (generation !== loadGeneration.current) return;
        setNavigationProjects([]);
        setProjectsError(error.message);
      });
    };
    // A local development server may hold a session for this machine; that session decides who is
    // signed in, so a cookie left by another local environment on the same host cannot win.
    if (localSession) { try { await browserApi("local-session", {}); } catch { /* keep the existing cookie */ } }
    try {
      await read();
    } catch (failure) {
      if (generation !== loadGeneration.current) return;
      // Without a local development session, people sign in on the sign-in page (D214).
      if ((failure as { status?: number }).status === 401 && !localSession && !localPreview) { window.location.replace(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`); return; }
      if ((failure as { status?: number }).status !== 401) setEntryError((failure as Error).message);
      setAuth("signed_out");
    }
  }, [localSession, localPreview, documentMode, documentCategoryId, runPageId, runPage?.categoryId]);
  async function signOut() {
    clearBrowserReadCache();
    try { await browserApi("auth/sign-out", {}); } catch { /* the cookie is cleared by the next sign-in either way */ }
    window.location.replace("/login?reason=signed_out");
  }
  useEffect(() => { let active = true; void Promise.resolve().then(() => { if (active) return load(); }); return () => { active = false; }; }, [load]);
  useEffect(() => { const refresh = () => { clearBrowserReadCache(); void load(); }; window.addEventListener("pdos:category-metadata-saved", refresh); return () => window.removeEventListener("pdos:category-metadata-saved", refresh); }, [load]);

  const expandingToPai = useRef(false);
  useEffect(() => {
    if (runPageId) return;
    if (documentCategoryId) { void Promise.resolve().then(() => setLocation({ area: "category", categoryId: documentCategoryId, projectId: "" })); return; }
    const normalized = normalizeGlobalSearch(window.location.search);
    if (normalized.changed) window.history.replaceState(null, "", normalized.search);
    const read = () => {
      const next = normalizeGlobalSearch(window.location.search);
      if (next.changed) window.history.replaceState(null, "", next.search);
      const destination = resolveGlobalLocation(next.search);
      // P249 (P0-2): preserve active PaiRail context/conversation when expanding to full ?area=pai.
      if (expandingToPai.current && destination.area === "pai") {
        expandingToPai.current = false;
      } else if (lastArea.current !== destination.area && (destination.area === "work" || destination.area === "pai")) {
        setPaiEntry(null);
      }
      lastArea.current = destination.area;
      // U21: on a phone the 小Pai rail covers the page, so going to another page puts the rail away. The saved choice is kept.
      if (phoneWidth()) setPaiOpen(false);
      setLocation(destination);
    };
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, [documentCategoryId, runPageId]);

  const setRailOpen = useCallback((open: boolean) => {
    setPaiOpen(open);
    try { if (session) localStorage.setItem(`pdos-next:pai-rail:${session.principal_id}`, open ? "open" : "closed"); } catch { /* optional */ }
  }, [session]);
  const openPai = useCallback((options: Pick<PaiEntry, "context" | "run"> = {}) => {
    if (!session) return;
    const key = options.context?.material?.request?.id ?? crypto.randomUUID();
    setPaiEntry({ ...options, key, principalId: session.principal_id });
    setRailOpen(true);
  }, [session, setRailOpen]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return;
      if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "j") {
        if (location.area === "pai" || documentMode) return;
        event.preventDefault();
        if (paiOpen) setRailOpen(false); else openPai();
        return;
      }
      if (event.key === "Escape" && paiOpen && location.area !== "pai") {
        const target = event.target instanceof HTMLElement ? event.target : null;
        if (target?.closest("dialog[open], details[open], [role='dialog']")) return;
        setRailOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [location.area, documentMode, paiOpen, openPai, setRailOpen]);

  useEffect(() => {
    if (typeof navigator === "undefined") return;
    const platform = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform || navigator.platform || navigator.userAgent || "";
    if (!/mac|iphone|ipad|ipod/i.test(platform)) void Promise.resolve().then(() => setShortcutKey("Ctrl+K"));
  }, []);
  const principalId = session?.principal_id ?? "";
  useEffect(() => {
    if (!principalId) return;
    let active = true;
    void Promise.resolve().then(() => {
      if (!active) return;
      try {
        setCollapsed(localStorage.getItem(`pdos-next:sidebar:${principalId}`) === "collapsed");
        setPaiOpen(localStorage.getItem(`pdos-next:pai-rail:${principalId}`) === "open" && !phoneWidth());
      } catch { /* Appearance is optional. */ }
    });
    return () => { active = false; };
  }, [principalId]);

  // Interface settings (D40): read once per session; a failure keeps the app defaults.
  useEffect(() => {
    if (!principalId) return;
    let active = true;
    // Only a bare entry can be redirected; any named page shows at once.
    if (documentMode || runPageId || !bareEntry(window.location.search)) homeApplied.current = true;
    const settle = () => { homeApplied.current = true; if (active) setHomeReady(true); };
    // A slow read shows the app default; a late answer then no longer moves the page.
    const timer = homeApplied.current ? undefined : setTimeout(settle, homeWaitMs);
    if (homeApplied.current) void Promise.resolve().then(settle);
    browserApi<unknown>("v1/personal/preferences").then(value => {
      if (!active) return;
      const preferences = shellPreferences(value);
      setInterfacePreferences(preferences);
      setUserRole(preferenceRole(value));
      if (homeApplied.current) return;
      clearTimeout(timer);
      const home = defaultHomeArea(window.location.search, preferences);
      if (home) {
        const href = globalHref({ area: home, categoryId: "", projectId: "" });
        if (typeof prefetchArea === "function") prefetchArea(home, { search: href, warmData: true });
        window.history.replaceState(null, "", href);
        setLocation(resolveGlobalLocation(href));
      }
      settle();
    }).catch(() => { if (active) { clearTimeout(timer); setInterfacePreferences(shellPreferences(null)); setUserRole(null); settle(); } });
    const saved = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      setInterfacePreferences(shellPreferences(detail));
      setUserRole(preferenceRole(detail));
    };
    window.addEventListener(preferencesSavedEvent, saved);
    return () => { active = false; clearTimeout(timer); window.removeEventListener(preferencesSavedEvent, saved); };
  }, [principalId, documentMode, runPageId]);
  const reminders = !!principalId && !!interfacePreferences?.pending_reminders;
  useEffect(() => {
    if (!reminders) { void Promise.resolve().then(() => setPendingCount(null)); return; }
    let active = true, last = 0, latestUpdate = 0;
    const read = () => {
      if (Date.now() - last < 60000) return;
      last = Date.now();
      const token = ++latestUpdate;
      // An unreadable queue shows no number rather than a wrong or zero count.
      readPendingCount(browserApi, principalId)
        .then(count => { if (active && token === latestUpdate) setPendingCount(count); })
        .catch(() => { if (active && token === latestUpdate) setPendingCount(null); });
    };
    read();
    window.addEventListener("focus", read);
    // D798: after the person refreshes 我的工作 or sets a package aside, the badge follows that read.
    const refreshed = (event: Event) => {
      const detail = (event as CustomEvent<{ principalId: string; page: PersonalBoards }>).detail;
      if (active && detail?.principalId === principalId) {
        latestUpdate += 1;
        setPendingCount(detail.page.counts.reminder);
      }
    };
    window.addEventListener(boardsReadEvent, refreshed);
    return () => { active = false; window.removeEventListener("focus", read); window.removeEventListener(boardsReadEvent, refreshed); };
  }, [reminders, principalId]);

  useEffect(() => {
    if (auth !== "ready" || location.area !== "category" || new URLSearchParams(window.location.search).get("focus") !== "proposals") return;
    // The category area downloads separately, so its section may appear after this effect runs.
    let frame = 0, retry: ReturnType<typeof setTimeout> | undefined, attempts = 0;
    const focusProposals = () => { frame = requestAnimationFrame(() => {
      const section = document.querySelector<HTMLElement>('section[aria-label="立项书"]');
      if (!section) { if (attempts++ < 100) retry = setTimeout(focusProposals, 100); return; }
      section.tabIndex = -1;
      section.scrollIntoView({ block: "start" });
      section.focus({ preventScroll: true });
    }); };
    focusProposals();
    return () => { cancelAnimationFrame(frame); clearTimeout(retry); };
  }, [auth, location]);

  function pushAndApply(href: string) {
    if (documentMode || runPageId) { window.location.assign(pageHref(href)); return; }
    if (href === categoryGuideHref) { setPaiEntry(null); setGuideVisit(value => value + 1); }
    const destination = resolveGlobalLocation(href);
    if (typeof prefetchArea === "function") {
      prefetchArea(destination.area, {
        search: href,
        categoryId: destination.categoryId,
        projectId: destination.projectId,
        categoryIds: destination.area === "knowledge" ? categories.map(item => item.id) : undefined,
        warmData: true,
      });
    }
    window.history.pushState(null, "", href);
    setLocation(destination);
    // 内嵌工作台与全局外壳共用 popstate 感知 URL 变化；pushState 自身不触发。
    window.dispatchEvent(new PopStateEvent("popstate"));
    requestAnimationFrame(() => window.scrollTo({ top: 0 }));
  }
  function navigate(area: GlobalArea, extras: { categoryId?: string; projectId?: string; productId?: string } = {}) {
    if (area === "pai") setPaiEntry(null);
    if (extras.projectId && extras.productId) {
      rememberProjectProduct(extras.projectId, extras.productId);
      setOpenedProduct({ projectId: extras.projectId, productId: extras.productId });
    }
    const keepCategory = area === "category" || area === "cockpit" || area === "settings";
    const categoryId = extras.categoryId ?? (keepCategory ? location.categoryId : "");
    const projectId = extras.projectId ?? "";
    const href = globalHref({ area, categoryId, projectId }, window.location.search);
    pushAndApply(href);
    closeMobile();
  }
  function openWorkbench(categoryId: string, productId: string, projectId: string) {
    pushAndApply(projectWorkbenchHref(categoryId, productId, projectId));
  }
  function openProductManagement(view: "categories" | "proposals") {
    const managed = productManagementCategories(categories);
    const categoryId = view === "categories" ? "" : managed.find(item => item.id === location.categoryId)?.id ?? managed[0]?.id ?? "";
    pushAndApply(productManagementHref(categoryId, view));
    closeMobile();
  }
  useEffect(() => {
    if (documentMode || location.area !== "category" || location.categoryId || new URLSearchParams(window.location.search).get("focus") !== "proposals") return;
    const first = productManagementCategories(categories)[0];
    if (first) { const params = new URLSearchParams(window.location.search); params.set("category", first.id); window.history.replaceState(null,"",`?${params}`); window.dispatchEvent(new PopStateEvent("popstate")); }
  }, [categories, documentMode, location.area, location.categoryId]);

  function selectCategory(id: string) {
    const params = new URLSearchParams(window.location.search);
    if (id) params.set("category", id); else params.delete("category");
    params.delete("bench"); params.delete("view"); params.delete("task"); params.delete("product");
    pushAndApply(`?${params.toString()}`);
  }
  function toggleSidebar() {
    const next = !collapsed; setCollapsed(next);
    try { if (session) localStorage.setItem(`pdos-next:sidebar:${session.principal_id}`, next ? "collapsed" : "expanded"); } catch { /* optional */ }
  }
  function togglePai() {
    if (paiOpen) setRailOpen(false); else openPai();
  }
  function closeMobile() { const open = mobileDialog.current?.open; mobileDialog.current?.close(); if (open) mobileTrigger.current?.focus(); }
  function openSearch(mobile = false) {
    if (mobile) closeMobile();
    requestAnimationFrame(() => searchControl.current?.querySelector<HTMLButtonElement>("button")?.click());
  }
  function showPai() { openPai(); closeMobile(); }
  function openRun(runId: string, categoryId: string) {
    const normalized = categoryId && categoryId !== "null" && categoryId !== "undefined" ? categoryId : "";
    openPai({ run: { runId, categoryId: normalized } });
  }

  // D416: open skill-quality holds, counted on the sidebar 设置 entry for administrators.
  const holdsCategory = location.categoryId || categories[0]?.id || "";
  const holdsApi = useCallback(<T,>(path: string, body?: unknown) => browserApi<T>(`v1/categories/${holdsCategory}/${path.slice(3)}`, body), [holdsCategory]);
  const holds = useQualityHolds(holdsApi, session?.administrator === true && Boolean(holdsCategory));
  if (auth === "loading") return <main className="mx-auto max-w-5xl px-4 py-16"><p role="status">正在载入你的工作区…</p></main>;
  if (auth === "signed_out") return <>
    <header className="workspace-public-header"><span className={styles.brandMark} aria-hidden="true">P</span><span className="font-semibold">PDOS</span><Button className="ml-auto" size="icon" variant="ghost" aria-label="切换明暗主题" onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}>{resolvedTheme === "dark" ? <Sun/> : <Moon/>}</Button></header>
    <main className="mx-auto max-w-lg px-4 py-16"><div className="panel">
      {localSession && <p className="subtle">本地开发环境</p>}
      <h1 className="mt-3 text-2xl font-semibold">PDOS 研发工作区</h1>
      <p className="my-5">从我的工作开始，办理项目、整理项目集、查找知识。小Pai 对所有岗位开放，产品管理入口按本人品类权限显示。{localSession ? "此环境只用于本地开发。" : ""}</p>
      {entryError && <p role="alert" className="mb-4">{entryError}</p>}
      {localSession ? <Button onClick={async () => { setEntryError(""); try { await browserApi("local-session", {}); await load(); } catch (failure) { setEntryError((failure as Error).message); } }}>进入本地开发环境</Button>
        : <div className="flex gap-2"><Button onClick={() => { setEntryError(""); setAuth("loading"); void load(); }}>重新读取</Button><Button asChild variant="outline"><a href={typeof window !== "undefined" ? `/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}` : "/login"}>前往登录</a></Button></div>}
    </div></main>
  </>;

  const entry = paiEntry?.principalId === session!.principal_id ? paiEntry : null;
  const focusRun = entry ? entry.run ?? null : runPageId ? { runId: runPageId, categoryId: runPage?.categoryId ?? "" } : null;
  const paiContext = entry?.context ?? null;
  const paiCategoryId = focusRun?.categoryId ?? paiContext?.categoryId ?? "";
  const category = categories.find(item => item.id === location.categoryId);
  const managedCategories = productManagementCategories(categories);
  const managementError = categoriesError || (categories.some(item => typeof item.capabilities?.product_management !== "boolean") ? "品类产品管理权限尚未提供，请刷新重试。" : "");
  const previewCategorySetup = localSession && !localPreview && session?.administrator === true
    && categoryReader === session.principal_id && !managementError && managedCategories.length === 0;
  const productRoleCategorySetup = userRole === "product"
    && categoryReader === session?.principal_id && !managementError;
  const areaEntry = globalAreas.find(item => item.id === location.area) ?? globalAreas[0];
  const search = new URLSearchParams(window.location.search);
  const proposalFocus = documentMode || location.area === "category" && search.get("focus") === "proposals";
  const projectWorkbench = location.area === "category" && (search.get("bench") === "projects" || Boolean(location.projectId));
  const knowledgeWorkbench = location.area === "knowledge" && search.get("bench") === "knowledge" && Boolean(search.get("product"));
  // A member without product management still reads the category list and a category home (P260).
  const readableCategoryHome = location.area === "category" && !search.has("bench") && search.get("focus") !== "proposals" && (location.categoryId ? categories.some(item => item.id === location.categoryId) : categories.length > 0);
  const previewCategoryDirectory = (previewCategorySetup || productRoleCategorySetup) && !location.categoryId && !proposalFocus && !projectWorkbench && !search.has("bench");
  const activeProject = navigationProjects.find(entry => entry.project.id === location.projectId);
  const currentPageContext: PaiContext | null = (location.area === "cockpit" || projectWorkbench) && location.categoryId && location.projectId
    ? {
        categoryId: location.categoryId,
        categoryName: category?.name ?? "",
        productId: openedProduct?.projectId === location.projectId ? openedProduct.productId : activeProject?.product?.id ?? "",
        projectId: location.projectId,
        projectName: activeProject?.project?.name,
        sources: [],
      }
    : (location.area === "category" && location.categoryId && !proposalFocus)
      ? { categoryId: location.categoryId, categoryName: category?.name ?? "", productId: "", sources: [] }
      : (location.area === "pai" && location.categoryId)
        ? {
            categoryId: location.categoryId,
            categoryName: category?.name ?? "",
            productId: location.projectId ? (activeProject?.product?.id ?? "") : "",
            projectId: location.projectId || undefined,
            projectName: activeProject?.project?.name,
            sources: [],
          }
        : null;
  function navigation(mobile = false) {
    return <>
      <div className="workspace-brand"><span className={styles.brandMark} aria-hidden="true">P</span><span className="workspace-nav-label font-bold">PDOS</span><Button size="icon" variant="ghost" className="workspace-brand-toggle" aria-label={mobile ? "关闭导航" : collapsed ? "展开侧栏" : "收起侧栏"} onClick={mobile ? closeMobile : toggleSidebar}>{mobile ? <X/> : <SidebarSimple/>}</Button></div>
      <button type="button" className="workspace-search" aria-label="搜索或跳转" title={`搜索或跳转（${shortcutKey}）`} onClick={() => openSearch(mobile)}><MagnifyingGlass size={15} aria-hidden="true"/><span className="workspace-nav-label">搜索或跳转</span><kbd className="workspace-nav-label">{shortcutKey}</kbd></button>
      <nav aria-label={mobile ? "移动工作区导航" : "工作区导航"} className="workspace-navigation">
        {location.area === "settings" ? <SettingsSidebar administrator={Boolean(session?.administrator)} holds={holds} onBack={() => { navigate("work"); if (mobile) closeMobile(); }} onChoose={() => { if (mobile) closeMobile(); }}/> : <>
        {globalAreas.filter(item => item.group === "main").map(item => {
          const Icon = areaIcons[item.id];
          return <div key={item.id}>
            <a href={pageHref(globalHref({ area: item.id, categoryId: "", projectId: "" }, window.location.search))} className={`workspace-nav-item ${styles.primaryLink}`} aria-current={location.area === item.id ? "page" : item.id === "projects" && (location.area === "cockpit" || projectWorkbench) ? "location" : undefined} aria-label={item.id === "work" && pendingCount ? `${item.label}，等我决定、接收或验证 ${pendingCount} 项` : item.label} title={item.id === "work" && pendingCount ? `${item.label} · 等我决定、接收或验证 ${pendingCount} 项（不含我自己的任务）` : item.label} onMouseEnter={() => prefetchArea(item.id)} onFocus={() => prefetchArea(item.id)} onClick={event => { if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); navigate(item.id); }}><Icon size={17} weight="regular" aria-hidden="true"/><span className="workspace-nav-label">{item.label}</span>{item.planned && <span className="workspace-nav-label subtle ml-auto text-[10px]">尚未接入</span>}{item.id === "work" && !!pendingCount && <span className="workspace-nav-count" aria-hidden="true">{countText(pendingCount)}</span>}</a>

          </div>;
        })}
        {(categories.length > 0 || previewCategorySetup || productRoleCategorySetup) && <div>
          {previewCategorySetup && !productRoleCategorySetup && <p className="workspace-nav-group workspace-nav-label">本地预览</p>}
          <a href={pageHref(productManagementHref())} className="workspace-nav-item" title="产品：品类与立项书" aria-label="产品" aria-current={location.area === "category" && !projectWorkbench ? "page" : undefined} onMouseEnter={() => prefetchArea("category")} onFocus={() => prefetchArea("category")} onClick={event => { if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); openProductManagement(proposalFocus ? "proposals" : "categories"); }}><Cube size={17} aria-hidden="true"/><span className="workspace-nav-label">产品</span></a>
        </div>}
            {<div className={`workspace-project-shortcuts ${styles.projects}`} aria-label="最近的在办项目"><p className="workspace-nav-group workspace-nav-label">常用项目</p>
              {navigationProjects.filter(entry => entry.project.status === "active").map(entry => <a key={entry.project.id} href={pageHref(globalHref({ area: "cockpit", categoryId: entry.category.id, projectId: entry.project.id }))} className={styles.projectLink} aria-current={location.projectId === entry.project.id ? "page" : undefined} title={entry.project.name} onMouseEnter={() => prefetchArea("cockpit")} onFocus={() => prefetchArea("cockpit")} onClick={event => { if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); navigate("cockpit", { categoryId: entry.category.id, projectId: entry.project.id, productId: entry.product?.id }); }}><span className={styles.projectMark} aria-hidden="true">{Array.from(entry.project.name.trim()).slice(0, 2).join("")}</span><span className={`workspace-nav-label ${styles.projectName}`}>{entry.project.name}</span></a>)}
              {projectsError && <div className={styles.readNotice}><p role="status">项目导航暂不可读</p><button type="button" onClick={() => void load()} className={styles.retry} title={projectsError}>重新读取</button></div>}
            </div>}
        {managementError && <div className={styles.readNotice}><p className="workspace-nav-label" role="status">品类权限读取未完成</p><button type="button" className={`workspace-nav-item w-full ${styles.retry}`} title={managementError} aria-label="重新读取品类权限" onClick={() => void load()}><ArrowClockwise size={16} aria-hidden="true"/><span className="workspace-nav-label">重新读取</span></button></div>}
      </>}</nav>
      <div className="workspace-sidebar-bottom">
        <a href={pageHref(globalHref({ area: "settings", categoryId: location.categoryId, projectId: "" }, window.location.search))} className="workspace-nav-item" aria-label="设置" title="设置" aria-current={location.area === "settings" ? "page" : undefined} onMouseEnter={() => prefetchArea("settings")} onFocus={() => prefetchArea("settings")} onClick={event => { if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); navigate("settings"); }}><GearSix size={17} aria-hidden="true"/><span className="workspace-nav-label">设置</span>{holds?.length ? <><span className="workspace-nav-count" aria-hidden="true">{countText(holds.length)}</span><span className="sr-only">，{holds.length} 项技能待复审</span></> : null}</a>
        <div className="workspace-profile"><span className="workspace-avatar" aria-hidden="true" style={avatarStyle(session?.name)}>{session?.name.slice(0, 1) ?? "P"}</span><div className="workspace-nav-label min-w-0"><p className="truncate text-xs font-medium">{session?.name}</p><p className="workspace-environment">{localSession || localPreview ? "本地开发环境" : session?.login_name ?? ""}</p></div>{!localPreview && <Button size="icon" variant="ghost" className="workspace-nav-label ml-auto" aria-label="退出登录" title="退出登录" onClick={() => void signOut()}><SignOut/></Button>}</div>
      </div>
    </>;
  }

  let content: ReactNode;
  if (documentMode) content = children;
  else if (!homeReady) content = <ListSkeleton label="正在打开你的首页…" heading rows={5}/>;
  else if (location.area === "work") content = <MyWork api={browserApi} session={session!} categories={categories} onOpenRun={openRun} onOpenProject={(categoryId, projectId) => navigate("cockpit", { categoryId, projectId })} onAskPai={context => openPai({ context })} />;
  else if (location.area === "inbox") content = <Inbox api={browserApi} principalId={session!.principal_id} onOpenRun={openRun} onOpenProject={(categoryId, projectId) => navigate("cockpit", { categoryId, projectId })} onOpenTarget={pushAndApply}/>;
  else if (location.area === "pai") content = null;
  else if (location.area === "projects") content = <ProjectList api={browserApi} principalId={session!.principal_id} hintProjects={navigationProjects.filter((item): item is ProjectIndexEntry => Boolean(item.category.name && item.product?.id && item.product?.name && item.project.owner_id))} onOpenProject={(categoryId, projectId) => navigate("cockpit", { categoryId, projectId })} onOpenPlan={(categoryId, projectId) => pushAndApply(`${globalHref({ area: "cockpit", categoryId, projectId })}&projectView=plan`)} onStartProposal={managedCategories.length ? () => openProductManagement("proposals") : undefined} />;
  else if (location.area === "cockpit") content = <ProjectCockpit key={`${session?.principal_id}:${location.categoryId}:${location.projectId}`} initialView={projectView(search.get("projectView"))} hintProductId={openedProduct?.projectId === location.projectId ? openedProduct.productId : activeProject?.product?.id} api={browserApi} session={session!} location={location} onOpenProject={(categoryId, projectId) => navigate("cockpit", { categoryId, projectId })} onOpenOverview={() => navigate("projects")} onOpenWorkbench={openWorkbench} onOpenRun={openRun} onAskPai={context => openPai({ context })} />;
  else if (location.area === "programs") content = <ProjectSets api={browserApi} principalId={session!.principal_id} onOpenProject={(categoryId, projectId) => navigate("cockpit", { categoryId, projectId })}/>;
  else if ((location.area === "category" || location.area === "knowledge") && categoriesError) content = <section className="workspace-empty"><p role="alert">品类范围与产品管理权限暂未读取完成：{categoriesError}</p><Button variant="outline" onClick={() => void load()}><ArrowClockwise/>重新读取</Button></section>;
  else if (location.area === "knowledge" && !knowledgeWorkbench) content = <KnowledgeIndex key={`${session!.principal_id}:knowledge`} api={browserApi} categories={categories} principalId={session!.principal_id}/>;
  else if (location.area === "category" && !projectWorkbench && categoryReader !== session!.principal_id) content = <p role="status" className="workspace-empty">正在读取品类…</p>;
  else if (location.area === "category" && !projectWorkbench && managementError && !managedCategories.some(item => item.id === location.categoryId)) content = <section className="workspace-empty"><p role="status">{managementError}</p><Button variant="outline" onClick={() => void load()}><ArrowClockwise/>重新读取权限</Button></section>;
  else if (location.area === "category" && !projectWorkbench && !previewCategoryDirectory && !readableCategoryHome && (!managedCategories.length || Boolean(location.categoryId) && !managedCategories.some(item => item.id === location.categoryId))) content = <section className="workspace-empty"><p>当前范围没有产品管理权限。你可以从我的工作和项目办理岗位工作，小Pai 仍可使用。</p><Button variant="outline" onClick={() => navigate("projects")}>打开项目</Button></section>;
  else if (location.area === "category" || location.area === "knowledge") content = <CategoryArea key={session!.principal_id} principalId={session!.principal_id} area={location.area} projectId={location.projectId} categories={location.area === "category" && !projectWorkbench ? managedCategories : categories} readableCategories={categories} categoryId={location.categoryId} onSelectCategory={selectCategory} onStartCategoryGuide={() => pushAndApply(categoryGuideHref)} onCategoryCreated={created => { setCategories(old => [...old.filter(item => item.id !== created.id), { ...created, capabilities: { product_management: true } }]); void load(); }} onPaiContext={updateMaterialContext} onOpenPai={openPai} />;
  else content = <PlatformSettings administrator={Boolean(session?.administrator)} categories={categories} initialCategoryId={location.categoryId} principalId={session!.principal_id} onOpenRun={openRun} preferences={<section className="workspace-preferences"><h2>界面外观</h2><div className="workspace-preference-row"><div><p>主题</p><p className="subtle">选择适合当前工作环境的显示方式</p></div><ThemeOptions /></div><div className="workspace-preference-row"><div><p>侧栏</p><p className="subtle">按当前用户记住展开或收起状态</p></div><Button size="sm" variant="outline" onClick={toggleSidebar}><SidebarSimple/>{collapsed ? "展开侧栏" : "收起侧栏"}</Button></div><div className="workspace-preference-row"><div><p>小Pai 工作栏</p><p className="subtle">按当前用户记住右侧工作栏开关</p></div><Button size="sm" variant="outline" aria-pressed={paiOpen} onClick={togglePai}><Sparkle/>{paiOpen ? "关闭小Pai 工作栏" : "打开小Pai 工作栏"}</Button></div></section>}/>;

  return <SimilarHistoryPaiContext.Provider value={selection => {
    if (selection.anchor.category_id !== location.categoryId || location.projectId && selection.anchor.project_id !== location.projectId) return;
    openPai({ context: { categoryId: selection.anchor.category_id, productId: selection.anchor.product_id, projectId: selection.anchor.project_id, sources: [], material: similarHistoryMaterial(selection, crypto.randomUUID()) } });
  }}><div data-preview={localPreview} className={`workspace-frame${location.area === "projects" ? " workspace-projects-page" : ""}${location.area === "pai" ? " workspace-pai-page" : ""}${collapsed ? " workspace-collapsed" : ""}${paiOpen && location.area !== "pai" ? " workspace-pai-open" : ""}`}>
    <a href="#workspace-content" className="workspace-skip">跳到工作内容</a>
    <aside className="workspace-sidebar">{navigation()}</aside>
    <dialog ref={mobileDialog} className="workspace-mobile-navigation" aria-label="工作区导航" onCancel={event => { event.preventDefault(); closeMobile(); }}>{navigation(true)}</dialog>
    <div className="workspace-body">
      <header className="workspace-header">
        <Button ref={mobileTrigger} size="icon" variant="ghost" className="workspace-mobile-trigger" aria-label="打开导航" onClick={() => mobileDialog.current?.showModal()}><List/></Button>
        <div className="workspace-breadcrumb"><span>工作空间</span><CaretRight size={12} aria-hidden="true"/>{(location.area === "cockpit" && location.projectId || projectWorkbench) && <><a href={pageHref(globalHref({ area: "projects", categoryId: "", projectId: "" }))} onClick={event => { if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); navigate("projects"); }}>项目</a><CaretRight size={12} aria-hidden="true"/></>}<span className="font-medium truncate">{projectWorkbench || location.area === "cockpit" && location.projectId ? activeProject?.project.name ?? "项目工作区" : proposalFocus ? "立项书" : location.area === "category" ? "产品" : areaEntry.label}</span>{category && (location.area === "category" && !projectWorkbench && !proposalFocus || knowledgeWorkbench) && <><CaretRight size={12} aria-hidden="true"/><span className="truncate">{category.name}</span></>}</div>
        <div className="workspace-header-actions">
          <Button size="icon" variant="ghost" aria-label="切换明暗主题" title="切换明暗主题" onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}>{resolvedTheme === "dark" ? <Sun/> : <Moon/>}</Button>
          <div ref={searchControl} className={styles.searchAction}><ObjectSearch api={browserApi} previewCategorySetup={previewCategorySetup} canCreateCategory={productRoleCategorySetup} onNavigate={href => { pushAndApply(href); requestAnimationFrame(() => document.getElementById("workspace-content")?.focus()); }} /></div>
        </div>
      </header>
      <main id="workspace-content" tabIndex={-1} className={`workspace-content ${styles.content}`}>{content}</main>
    </div>
    {!paiOpen && location.area !== "pai" && !documentMode && <button type="button" className={styles.fab} onMouseEnter={() => prefetchArea("pai")} onFocus={() => prefetchArea("pai")} onClick={showPai} title={`打开小Pai（${shortcutKey.replace("K", "J")}）`} aria-label="打开小Pai工作栏"><Sparkle size={22} aria-hidden="true"/></button>}
    {(paiOpen || location.area === "pai") && <PaiRail key={entry?.key ?? `${session!.principal_id}:pai:${focusRun?.runId ?? (location.guide ? `category-guide-${guideVisit}` : "chat")}`} categoryGuide={!entry && !focusRun && location.guide === "category"} standalone={location.area === "pai"} open onExpandWorkspace={() => { expandingToPai.current = true; pushAndApply(globalHref({ area: "pai", categoryId: paiContext?.categoryId || currentPageContext?.categoryId || location.categoryId, projectId: paiContext?.projectId || currentPageContext?.projectId || location.projectId }, window.location.search)); }} onClose={location.area === "pai" ? () => { setRailOpen(false); navigate("work"); } : () => setRailOpen(false)} categoryName={categories.find(item => item.id === paiCategoryId)?.name ?? currentPageContext?.categoryName ?? ""} paiContext={paiContext} pageContext={currentPageContext} focusRun={focusRun} session={session!} onCreated={created => { setCategories(old => [...old.filter(item => item.id !== created.id), created]); void load(); }} />}
  </div></SimilarHistoryPaiContext.Provider>;
}

/** In settings the sidebar lists the settings sections instead of the work areas (2026-11-25 design). */
function SettingsSidebar({ administrator, holds, onBack, onChoose }: { administrator: boolean; holds: QualityHold[] | null; onBack: () => void; onChoose: () => void }) {
  const current = useSettingsSection();
  return <div className={styles.settingsNav}>
    <button type="button" className="workspace-nav-item" onClick={onBack}><ArrowLeft size={16} aria-hidden="true"/><span className="workspace-nav-label">返回工作区</span></button>
    <p className={`workspace-nav-label ${styles.settingsTitle}`}>设置</p>
    {settingsSections(administrator).map(section => <div key={section.group}>
      <p className="workspace-nav-group workspace-nav-label">{section.group}</p>
      {section.items.map(([id, label]) => <button type="button" key={id} className="workspace-nav-item w-full" aria-current={current === id ? "page" : undefined} title={label} onClick={() => { chooseSettingsSection(id); onChoose(); }}><span aria-hidden="true" className={styles.settingsDot}/><span className="workspace-nav-label">{label}{id === "pai" && holdsSuffix(holds)}</span></button>)}
    </div>)}
  </div>;
}
