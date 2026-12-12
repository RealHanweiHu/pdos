"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUpRight, BookOpen, CheckCircle, Circle, HourglassMedium, Info, Sparkle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/browser-api";
import { saveGuideHint, safeGuideHref, type GuideAction, type GuideHintKey, type GuideStep, type GuideTrack, type GuideTrackKey, type GuideView } from "@/lib/getting-started";
import { coreOperatingGuides, pageHints, roleOperatingManuals } from "@/lib/getting-started-manual";
import { newPersonalPreferences, preferencesSavedEvent, type PersonalPreferences, type PreferenceView } from "@/lib/personal-preferences";
import type { PaiContext } from "@/features/xiaopai/pai-rail";
import styles from "./getting-started.module.css";

type Api = typeof browserApi;
const stateText = { done: "已完成", ready: "可以做", waiting: "等别人" } as const;
const roleChoices: [NonNullable<PersonalPreferences["role"]>, string][] = [
  ["product", "产品"], ["engineering", "研发"], ["quality", "质量"],
  ["manufacturing", "制造"], ["supply", "采购与供应"], ["management", "管理与协调"], ["other", "其他"],
];
const adminLater = [
  ["工作日历", "?area=settings&settings=calendar"],
  ["项目角色", "?area=settings&settings=roles"],
  ["钉钉集成", "?area=settings&settings=preferences"],
  ["记忆策略", "?area=settings&settings=pai"],
] as const;

/** One sentence about what this person can reach, from current grants only. */
export function accessSummary(view: GuideView): string {
  const access = view.welcome.access;
  if (!access.length) return "你还没有任何品类的权限。管理员为你授权后，相关工作会出现在这里。";
  const owned = access.filter(item => item.owner).map(item => `「${item.name}」`);
  const listed = access.map(item => `「${item.name}」（${item.level_label}）`).join("、");
  return `${owned.length ? `你是${owned.join("、")}的负责人。` : ""}你可以访问：${listed}。`;
}

/** What to do next, phrased by which start tracks currently apply (design §6.1). */
export function welcomeNext(view: GuideView): string {
  const open = new Set(view.tracks.filter(track => !track.completed).map(track => track.key));
  const lines: string[] = [];
  if (open.has("admin")) lines.push("完成工作区准备并邀请同事");
  if (open.has("product")) lines.push("从品类资料走到第一份立项书");
  if (open.has("project_owner")) lines.push("为项目采用计划、组建团队并分派任务");
  if (open.has("member")) lines.push("承接任务并开始记录进展");
  if (open.has("management")) lines.push("开启管理者驾驶舱与每周摘要");
  if (lines.length) return `下面的起步卡片会带你${lines.join("，并")}。`;
  return "分派给你的任务、要你确认的事会出现在下面的「要我干活」和「要我决定」。";
}

export function stepPaiContext(step: GuideStep): PaiContext | null {
  const pai = step.pai;
  if (!pai) return null;
  const request = { id: crypto.randomUUID(), prompt: pai.prompt };
  if (pai.kind === "personal") {
    return {
      categoryId: "", productId: "", sources: [],
      material: { kind: "work_item", title: "我的工作", request },
    };
  }
  if (pai.kind === "work_item") {
    return {
      categoryId: pai.category_id, categoryName: pai.category_name,
      productId: pai.product_id, projectId: pai.project_id, projectName: pai.project_name,
      sources: [],
      material: { kind: "work_item", title: pai.project_name, request },
    };
  }
  return {
    categoryId: pai.category_id, categoryName: pai.category_name, productId: "", sources: [],
    material: pai.kind === "proposal"
      ? { kind: "proposal", title: `${pai.category_name} · 新立项书`, draft: { category_name: pai.category_name }, request }
      : { kind: "category", title: pai.category_name, id: pai.category_id, request },
  };
}

export function SystemManual({ trackKeys, accessNote, onClose }: { trackKeys: GuideTrackKey[]; accessNote?: string; onClose?: () => void }) {
  const keys = trackKeys.length ? trackKeys : (["member"] as GuideTrackKey[]);
  const manuals = keys.map(key => roleOperatingManuals[key]).filter(Boolean);
  return <section className={styles.manual} aria-label="帮助与操作指南">
    <header className={styles.cardHeading}>
      <BookOpen size={14} aria-hidden="true"/>
      <h2>帮助与操作指南</h2>
      {onClose && <button type="button" className={styles.dismiss} onClick={onClose}>收起</button>}
    </header>
    <div className={styles.manualBody}>
      {accessNote && <p className={styles.stepWhy}>{accessNote}</p>}
      <div className={styles.manualGrid}>
        {coreOperatingGuides.map(topic => <article key={topic.title} className={styles.manualItem}>
          <h3>{topic.title}</h3>
          <p>{topic.body}</p>
        </article>)}
      </div>
      {manuals.map(manual => <article key={manual.key} className={styles.manualRole}>
        <h3>{manual.title}</h3>
        <p className={styles.stepWhy}>{manual.summary}</p>
        <ol className={styles.manualSteps}>{manual.steps.map(line => <li key={line}>{line}</li>)}</ol>
      </article>)}
    </div>
  </section>;
}

export function StepRow({ step, primary = false, onAskPai }: { step: GuideStep; primary?: boolean; onAskPai: (context: PaiContext) => void }) {
  const href = step.action ? safeGuideHref(step.action.href) : null;
  const pai = stepPaiContext(step);
  const how = step.state !== "done" && Array.isArray(step.how) ? step.how : [];
  const Icon = step.state === "done" ? CheckCircle : step.state === "waiting" ? HourglassMedium : Circle;
  return <li className={styles.step} data-state={step.state}>
    <Icon size={16} weight={step.state === "done" ? "fill" : "regular"} className={styles.stepIcon} aria-hidden="true"/>
    <div className={styles.stepBody}>
      <p className={styles.stepTitle}>{step.title}<span className={styles.stepState}>{stateText[step.state]}</span></p>
      {step.state !== "done" && <p className={styles.stepWhy}>{step.reason ?? step.why}</p>}
      {!!how.length && <details className={styles.how}>
        <summary>操作步骤</summary>
        <ol>{how.map(line => <li key={line}>{line}</li>)}</ol>
      </details>}
    </div>
    {step.state !== "done" && <div className={styles.stepActions}>
      {pai && <button type="button" className={styles.askPai} onClick={() => onAskPai(pai)}><Sparkle size={12} aria-hidden="true"/>问小Pai</button>}
      {href && step.action && <Button size="sm" variant={primary && step.state === "ready" ? "default" : "outline"} asChild><a href={href}>{step.action.label}<ArrowUpRight/></a></Button>}
    </div>}
  </li>;
}

export function TrackCard({ track, busy, primary = true, onDismiss, onAskPai, onToggleManual, manualOpen = false }: {
  track: GuideTrack; busy: boolean; primary?: boolean; onDismiss: () => void; onAskPai: (context: PaiContext) => void;
  onToggleManual?: () => void; manualOpen?: boolean;
}) {
  const done = track.steps.filter(step => step.state === "done").length;
  const focus = track.steps.find(step => step.state === "ready") ?? track.steps.find(step => step.state !== "done") ?? null;
  const rest = focus ? track.steps.filter(step => step.key !== focus.key) : track.steps;
  return <section className={styles.card} aria-labelledby={`guide-${track.key}`}>
    <header className={styles.cardHeading}>
      <h2 id={`guide-${track.key}`}>{track.title}</h2>
      <span className={styles.progress}>{done} / {track.steps.length}</span>
      <div className={styles.headActions}>
        {onToggleManual && <button type="button" className={styles.dismiss} aria-expanded={manualOpen} onClick={onToggleManual}>{manualOpen ? "收起帮助" : "帮助"}</button>}
        <button type="button" className={styles.dismiss} disabled={busy} onClick={onDismiss}>收起</button>
      </div>
    </header>
    {focus && <ol className={styles.steps}><StepRow key={focus.key} step={focus} primary={primary} onAskPai={onAskPai}/></ol>}
    {(rest.length > 0 || track.key === "admin") && <details className={styles.moreSteps}>
      <summary>{rest.length > 0 ? `查看其余 ${rest.length} 步` : "更多设置"}</summary>
      {rest.length > 0 && <ol className={styles.steps}>{rest.map(step => <StepRow key={step.key} step={step} onAskPai={onAskPai}/>)}</ol>}
      {track.key === "admin" && <footer className={styles.cardFoot}><span>以后再说：</span>{adminLater.map(([label, href]) => <a key={label} href={href}>{label}</a>)}</footer>}
    </details>}
  </section>;
}

const recentGuide = new WeakMap<Api, Map<string, { at: number; epoch: number; view: GuideView }>>();
let guideEpoch = 0;
if (typeof window !== "undefined") {
  window.addEventListener("pdos:read-cache-cleared", () => { guideEpoch += 1; });
  window.addEventListener("pdos:read-cache-stale", () => { guideEpoch += 1; });
}
const GUIDE_CACHE_TTL_MS = 60_000;

function readCachedGuide(api: Api, principalId: string): GuideView | null {
  const entry = recentGuide.get(api)?.get(principalId);
  if (entry && entry.epoch === guideEpoch && Date.now() - entry.at < GUIDE_CACHE_TTL_MS) return entry.view;
  return null;
}
function writeCachedGuide(api: Api, principalId: string, view: GuideView): void {
  let people = recentGuide.get(api);
  if (!people) recentGuide.set(api, people = new Map());
  people.set(principalId, { at: Date.now(), epoch: guideEpoch, view });
  try {
    if (typeof window !== "undefined") {
      const hasOpen = !view.welcome.seen || view.tracks.some(track => !track.dismissed && !track.completed);
      window.localStorage.setItem(`pdos:guide-open:${principalId}`, hasOpen ? "1" : "0");
    }
  } catch { /* storage optional */ }
}
function expectedGuideHeight(principalId: string): number {
  try {
    if (typeof window === "undefined") return 0;
    const raw = window.localStorage.getItem(`pdos:guide-height:${principalId}`);
    if (raw) {
      const parsed = Number.parseInt(raw, 10);
      if (Number.isFinite(parsed) && parsed > 0 && parsed < 900) return parsed;
    }
    return window.localStorage.getItem(`pdos:guide-open:${principalId}`) === "1" ? 360 : 0;
  } catch { return 0; }
}

/** Welcome once, then the start card; reading failures stay silent so 我的工作 never waits on it. */
export function GettingStarted({ api, principalId, onAskPai }: { api: Api; principalId: string; onAskPai: (context: PaiContext) => void }) {
  const guideRef = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<{ owner: string; view: GuideView } | null>(() => {
    const cached = readCachedGuide(api, principalId);
    return cached ? { owner: principalId, view: cached } : null;
  });
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [savingPref, setSavingPref] = useState(false);
  const [manualOpen, setManualOpen] = useState(false);
  const [error, setError] = useState("");
  const read = useCallback(() => api<GuideView>("v1/personal/getting-started")
    .then(view => {
      if (view && Array.isArray(view.tracks)) {
        writeCachedGuide(api, principalId, view);
        setState({ owner: principalId, view });
        setFailed(false);
      }
    })
    .catch(() => { setFailed(true); /* Optional guidance must not block 我的工作. */ }), [api, principalId]);
  useEffect(() => {
    if (!readCachedGuide(api, principalId)) void read();
    window.addEventListener("focus", read);
    return () => window.removeEventListener("focus", read);
  }, [api, principalId, read]);
  const view = state?.owner === principalId ? state.view : readCachedGuide(api, principalId);
  const open = view ? view.tracks.filter(track => !track.dismissed && !track.completed) : [];
  const visible = Boolean(view && (!view.welcome.seen || open.length > 0 || manualOpen));
  useEffect(() => {
    if (!view || typeof window === "undefined") return;
    try {
      if (!visible) {
        window.localStorage.setItem(`pdos:guide-height:${principalId}`, "0");
      } else if (guideRef.current) {
        const measured = Math.round(guideRef.current.getBoundingClientRect().height);
        if (measured > 0) window.localStorage.setItem(`pdos:guide-height:${principalId}`, String(measured));
      }
    } catch { /* storage optional */ }
  }, [principalId, view, visible, open.length, manualOpen]);
  if (!view) {
    const reserved = !failed ? expectedGuideHeight(principalId) : 0;
    if (reserved > 0) {
      return <div className={styles.guide} aria-hidden="true" style={{ minHeight: reserved }}><div className="workspace-skeleton"><div className="workspace-skeleton-row"><i /><i /></div><div className="workspace-skeleton-row"><i /><i /></div></div></div>;
    }
    return null;
  }
  async function act(body: GuideAction) {
    setBusy(true); setError("");
    try {
      const next = await api<GuideView>("v1/personal/getting-started", body);
      writeCachedGuide(api, principalId, next);
      setState({ owner: principalId, view: next });
    }
    catch (failure) {
      setError((failure as { status?: number }).status === 409 ? "起步指引已在别处更新，已重新读取。" : (failure as Error).message);
      void read();
    } finally { setBusy(false); }
  }
  async function updatePreference(patch: Partial<Pick<PersonalPreferences, "role" | "default_home">>) {
    if (savingPref) return;
    setSavingPref(true); setError("");
    try {
      const current = await api<PreferenceView>("v1/personal/preferences");
      const next: PersonalPreferences = { ...newPersonalPreferences(), ...current.preferences, ...patch };
      const saved = await api<PreferenceView>("v1/personal/preferences", { expected_revision: current.revision, preferences: next });
      window.dispatchEvent(new CustomEvent(preferencesSavedEvent, { detail: saved.preferences }));
      await read();
    } catch (failure) {
      setError((failure as Error).message || "个人偏好保存失败。");
    } finally { setSavingPref(false); }
  }
  if (!visible) return null;
  const paiStatus = view.welcome.pai_status;
  const trackKeys = view.tracks.map(track => track.key);
  const accessNote = `${accessSummary(view)}${view.welcome.administrator ? " 你也是本工作区的管理员。" : ""}`;
  return <div ref={guideRef} className={styles.guide}>
    {!view.welcome.seen && <section className={styles.welcome} aria-labelledby="guide-welcome">
      <h2 id="guide-welcome">欢迎，{view.welcome.name}。</h2>
      <div className={styles.roleBlock}>
        <p className={styles.roleLabel}>主要岗位（可选）</p>
        <div className={styles.rolePills} role="group" aria-label="主要岗位">
          {roleChoices.map(([key, label]) => <button key={key} type="button" className={styles.rolePill} aria-pressed={view.welcome.role === key} disabled={savingPref} onClick={() => void updatePreference({ role: view.welcome.role === key ? null : key })}>{label}</button>)}
        </div>
        {view.welcome.role === "management" && <label className={styles.cockpitToggle}><input type="checkbox" checked={view.welcome.default_home === "cockpit"} disabled={savingPref} onChange={event => void updatePreference({ default_home: event.target.checked ? "cockpit" : "work" })}/>默认打开管理者首页</label>}
      </div>
      {paiStatus && !paiStatus.ready && <p className={styles.paiStatus}><Sparkle size={12} aria-hidden="true"/><strong>{paiStatus.label}</strong>{paiStatus.reason ? `：${paiStatus.reason}` : ""}</p>}
      <div className={styles.welcomeActions}>
        <Button size="sm" disabled={busy} onClick={() => void act({ expected_revision: view.revision, action: "welcome_seen" })}>开始使用</Button>
        <Button size="sm" variant="ghost" aria-expanded={manualOpen} onClick={() => setManualOpen(value => !value)}><BookOpen/>{manualOpen ? "收起帮助" : "帮助"}</Button>
      </div>
    </section>}
    {manualOpen && <SystemManual trackKeys={trackKeys} accessNote={accessNote} onClose={() => setManualOpen(false)}/>}
    {open[0] && <TrackCard key={open[0].key} track={open[0]} busy={busy} primary={view.welcome.seen} onAskPai={onAskPai}
      onToggleManual={() => setManualOpen(value => !value)} manualOpen={manualOpen}
      onDismiss={() => void act({ expected_revision: view.revision, action: "dismiss_track", track: open[0].key })}/>}
    {open.length > 1 && <details className={styles.moreSteps}>
      <summary>其余 {open.length - 1} 份起步清单（{open.slice(1).map(track => track.title).join("、")}）</summary>
      <div className="mt-2 space-y-3">
        {open.slice(1).map(track => <TrackCard key={track.key} track={track} busy={busy} primary={false} onAskPai={onAskPai}
          onDismiss={() => void act({ expected_revision: view.revision, action: "dismiss_track", track: track.key })}/>)}
      </div>
    </details>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
  </div>;
}

/** One-time contextual operating hint inside a workspace page (design §6.3); silent on error. */
export function OnboardingHint({ api = browserApi, hintKey }: { api?: (path: string, body?: unknown) => Promise<unknown>; hintKey: GuideHintKey }) {
  const [view, setView] = useState<Pick<GuideView, "revision" | "seen_hints"> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (api === browserApi && typeof window === "undefined") return;
    let active = true;
    function read() {
      // Lightweight 1-query endpoint avoids recomputing all 5 onboarding tracks on every page;
      // falls back to the full endpoint for older servers or custom test stubs.
      void api("v1/personal/getting-started/hints")
        .catch(() => api("v1/personal/getting-started"))
        .then(raw => {
          const value = raw as Pick<GuideView, "revision" | "seen_hints"> | null;
          if (active && Array.isArray(value?.seen_hints)) setView(value);
        }).catch(() => { /* An optional hint never blocks the host page. */ });
    }
    read();
    window.addEventListener("pdos-guide-restored", read);
    return () => { active = false; window.removeEventListener("pdos-guide-restored", read); };
  }, [api]);
  if (!view || !Array.isArray(view.seen_hints) || view.seen_hints.includes(hintKey)) return null;
  const copy = pageHints[hintKey];
  async function acknowledge() {
    if (!view || busy) return;
    setBusy(true); setError("");
    try {
      const next = await saveGuideHint(api, view, hintKey);
      setView(next);
      window.dispatchEvent(new Event("pdos-guide-hint-saved"));
    } catch {
      setError("操作提示未能保存，请再试一次。");
    } finally { setBusy(false); }
  }
  return <aside className={styles.hintBar} aria-label={copy.label}>
    <Info size={15} className={styles.hintIcon} aria-hidden="true"/>
    <p><strong>{copy.label}：</strong>{copy.text}</p>
    {error && <span role="alert">{error}</span>}
    <button type="button" className={styles.hintClose} disabled={busy} onClick={() => void acknowledge()}>知道了</button>
  </aside>;
}

/** Settings entry (design §3.6): always offers the operating guide and restores dismissed cards/hints. */
export function GettingStartedRestore({ api }: { api: Api }) {
  const [view, setView] = useState<GuideView | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    function read() {
      void api<GuideView>("v1/personal/getting-started").then(next => {
        if (active && next && Array.isArray(next.tracks)) setView(next);
      }).catch(() => { /* Optional control must not block preferences. */ });
    }
    read();
    window.addEventListener("pdos-guide-hint-saved", read);
    return () => { active = false; window.removeEventListener("pdos-guide-hint-saved", read); };
  }, [api]);
  if (!view) return null;
  const dismissed = view.tracks.filter(track => track.dismissed && !track.completed);
  const hasSeenHints = (view.seen_hints?.length ?? 0) > 0;
  async function restore() {
    if (!view || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const next = await api<GuideView>("v1/personal/getting-started", { expected_revision: view.revision, action: "restore" });
      window.dispatchEvent(new Event("pdos-guide-restored"));
      setView(next); setNotice("已重新显示起步指引与页面操作提示，回到「我的工作」即可查看。");
    } catch (failure) {
      setError((failure as Error).message);
      void api<GuideView>("v1/personal/getting-started").then(setView).catch(() => {});
    } finally { setBusy(false); }
  }
  return <section className={styles.card} aria-label="起步指引与操作指南">
    <div className={styles.cardHeading}><h2>起步指引与操作指南</h2></div>
    <div className={styles.step}>
      <div className={styles.stepBody}>
        <p className={styles.stepWhy}>
          {notice || (dismissed.length
            ? `已收起：${dismissed.map(track => track.title).join("、")}。可以随时恢复显示，或直接展开系统操作指南。`
            : "可以随时查看按角色整理的系统操作指南，或恢复已关闭的页面操作提示。")}
        </p>
        {error && <p role="alert" className={styles.error}>{error}</p>}
      </div>
      <div className={styles.stepActions}>
        <Button size="sm" variant="outline" aria-expanded={manualOpen} onClick={() => setManualOpen(value => !value)}><BookOpen/>{manualOpen ? "收起指南" : "查看操作指南"}</Button>
        {(dismissed.length > 0 || hasSeenHints) && <Button size="sm" variant="outline" disabled={busy} onClick={() => void restore()}>重新显示起步指引</Button>}
      </div>
    </div>
    {manualOpen && <SystemManual trackKeys={view.tracks.map(track => track.key)}/>}
  </section>;
}
