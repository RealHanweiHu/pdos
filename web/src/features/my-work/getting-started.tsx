"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowUpRight, CheckCircle, Circle, HourglassMedium, Sparkle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import { safeGuideHref, type GuideAction, type GuideStep, type GuideTrack, type GuideView } from "@/lib/getting-started";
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
  if (open.has("product")) lines.push("从品类资料走到第一份立项提案");
  if (open.has("project_owner")) lines.push("为项目采用计划、组建团队并分派任务");
  if (open.has("member")) lines.push("承接任务并开始记录进展");
  if (open.has("management")) lines.push("开启管理者驾驶舱与每周摘要");
  if (lines.length) return `下面的起步卡片会带你${lines.join("，并")}。`;
  return "分派给你的任务、要你确认的事会出现在下面的「要我干活」和「要我拍板」。";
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
      ? { kind: "proposal", title: `${pai.category_name} · 新提案`, draft: { category_name: pai.category_name }, request }
      : { kind: "category", title: pai.category_name, id: pai.category_id, request },
  };
}

export function StepRow({ step, onAskPai }: { step: GuideStep; onAskPai: (context: PaiContext) => void }) {
  const href = step.action ? safeGuideHref(step.action.href) : null;
  const pai = stepPaiContext(step);
  const Icon = step.state === "done" ? CheckCircle : step.state === "waiting" ? HourglassMedium : Circle;
  return <li className={styles.step} data-state={step.state}>
    <Icon size={16} weight={step.state === "done" ? "fill" : "regular"} className={styles.stepIcon} aria-hidden="true"/>
    <div className={styles.stepBody}>
      <p className={styles.stepTitle}>{step.title}<span className={styles.stepState}>{stateText[step.state]}</span></p>
      {step.state !== "done" && <p className={styles.stepWhy}>{step.reason ?? step.why}</p>}
    </div>
    {step.state !== "done" && <div className={styles.stepActions}>
      {pai && <button type="button" className={styles.askPai} onClick={() => onAskPai(pai)}><Sparkle size={12} aria-hidden="true"/>问小Pai</button>}
      {href && step.action && <Button size="sm" variant={step.state === "ready" ? "default" : "outline"} asChild><a href={href}>{step.action.label}<ArrowUpRight/></a></Button>}
    </div>}
  </li>;
}

export function TrackCard({ track, busy, onDismiss, onAskPai }: { track: GuideTrack; busy: boolean; onDismiss: () => void; onAskPai: (context: PaiContext) => void }) {
  const done = track.steps.filter(step => step.state === "done").length;
  return <section className={styles.card} aria-labelledby={`guide-${track.key}`}>
    <header className={styles.cardHeading}>
      <h2 id={`guide-${track.key}`}>{track.title}</h2>
      <span className={styles.progress}>{done} / {track.steps.length}</span>
      <button type="button" className={styles.dismiss} disabled={busy} onClick={onDismiss}>收起</button>
    </header>
    <ol className={styles.steps}>{track.steps.map(step => <StepRow key={step.key} step={step} onAskPai={onAskPai}/>)}</ol>
    {track.key === "admin" && <footer className={styles.cardFoot}><span>以后再说：</span>{adminLater.map(([label, href]) => <a key={label} href={href}>{label}</a>)}</footer>}
  </section>;
}

/** Welcome once, then the start card; reading failures stay silent so 我的工作 never waits on it. */
export function GettingStarted({ api, principalId, onAskPai }: { api: Api; principalId: string; onAskPai: (context: PaiContext) => void }) {
  const [state, setState] = useState<{ owner: string; view: GuideView } | null>(null);
  const [busy, setBusy] = useState(false);
  const [savingPref, setSavingPref] = useState(false);
  const [error, setError] = useState("");
  const read = useCallback(() => api<GuideView>("v1/personal/getting-started")
    .then(view => { if (view && Array.isArray(view.tracks)) setState({ owner: principalId, view }); })
    .catch(() => { /* Optional guidance must not block 我的工作. */ }), [api, principalId]);
  useEffect(() => {
    void read();
    window.addEventListener("focus", read);
    return () => window.removeEventListener("focus", read);
  }, [read]);
  const view = state?.owner === principalId ? state.view : null;
  if (!view) return null;
  async function act(body: GuideAction) {
    setBusy(true); setError("");
    try { setState({ owner: principalId, view: await api<GuideView>("v1/personal/getting-started", body) }); }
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
  const open = view.tracks.filter(track => !track.dismissed && !track.completed);
  if (view.welcome.seen && !open.length) return null;
  const paiStatus = view.welcome.pai_status;
  return <div className={styles.guide}>
    {!view.welcome.seen && <section className={styles.welcome} aria-labelledby="guide-welcome">
      <h2 id="guide-welcome">欢迎，{view.welcome.name}。</h2>
      <p>{accessSummary(view)}{view.welcome.administrator ? "你也是本工作区的管理员。" : ""}</p>
      <p>{welcomeNext(view)}</p>
      <div className={styles.roleBlock}>
        <p className={styles.roleLabel}>你主要做哪类工作？（可选）</p>
        <div className={styles.rolePills} role="group" aria-label="主要岗位">
          {roleChoices.map(([key, label]) => <button key={key} type="button" className={styles.rolePill} aria-pressed={view.welcome.role === key} disabled={savingPref} onClick={() => void updatePreference({ role: view.welcome.role === key ? null : key })}>{label}</button>)}
        </div>
        <p className={styles.roleHint}>只影响示例和推荐，不改变你能看到和能做的事。</p>
        {view.welcome.role === "management" && <label className={styles.cockpitToggle}><input type="checkbox" checked={view.welcome.default_home === "cockpit"} disabled={savingPref} onChange={event => void updatePreference({ default_home: event.target.checked ? "cockpit" : "work" })}/>打开时直接进入管理者首页（驾驶舱）</label>}
      </div>
      {paiStatus && <p className={styles.paiStatus} data-ready={paiStatus.ready || undefined}><Sparkle size={12} aria-hidden="true"/><strong>{paiStatus.label}</strong>{paiStatus.reason ? `：${paiStatus.reason}` : ""}</p>}
      <div className={styles.welcomeActions}>
        <Button size="sm" disabled={busy} onClick={() => void act({ expected_revision: view.revision, action: "welcome_seen" })}>开始使用</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void act({ expected_revision: view.revision, action: "welcome_seen" })}>跳过</Button>
      </div>
    </section>}
    {open.map(track => <TrackCard key={track.key} track={track} busy={busy} onAskPai={onAskPai}
      onDismiss={() => void act({ expected_revision: view.revision, action: "dismiss_track", track: track.key })}/>)}
    {error && <p role="alert" className={styles.error}>{error}</p>}
  </div>;
}

/** Settings entry (design §3.6): brings back dismissed tracks without altering facts. */
export function GettingStartedRestore({ api }: { api: Api }) {
  const [view, setView] = useState<GuideView | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void api<GuideView>("v1/personal/getting-started").then(next => {
      if (active && next && Array.isArray(next.tracks)) setView(next);
    }).catch(() => { /* Optional control must not block preferences. */ });
    return () => { active = false; };
  }, [api]);
  const dismissed = view?.tracks.filter(track => track.dismissed && !track.completed) ?? [];
  if (!view || (!dismissed.length && !notice)) return null;
  async function restore() {
    if (!view || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const next = await api<GuideView>("v1/personal/getting-started", { expected_revision: view.revision, action: "restore" });
      setView(next); setNotice("已重新显示，回到「我的工作」即可查看。");
    } catch (failure) {
      setError((failure as Error).message);
      void api<GuideView>("v1/personal/getting-started").then(setView).catch(() => {});
    } finally { setBusy(false); }
  }
  return <section className={styles.card} aria-label="起步指引">
    <div className={styles.cardHeading}><h2>起步指引</h2></div>
    <div className={styles.step}>
      <div className={styles.stepBody}>
        <p className={styles.stepWhy}>{dismissed.length ? `已收起：${dismissed.map(track => track.title).join("、")}。` : notice}</p>
        {error && <p role="alert" className={styles.error}>{error}</p>}
      </div>
      {!!dismissed.length && <Button size="sm" variant="outline" disabled={busy} onClick={() => void restore()}>重新显示起步指引</Button>}
    </div>
  </section>;
}
