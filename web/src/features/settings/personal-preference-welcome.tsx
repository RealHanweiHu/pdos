"use client";

import { useEffect, useState } from "react";
import { ArrowUpRight, Sparkle } from "@phosphor-icons/react";
import type { browserApi } from "@/lib/browser-api";
import { firstReadyPrompt, type GuideView } from "@/lib/getting-started";
import type { PreferenceView } from "@/lib/personal-preferences";
import { PaiWelcome, welcomeExamples } from "../xiaopai/pai-conversation";
import { QuickStatus } from "../xiaopai/quick-status";
import styles from "../xiaopai/pai-conversation.module.css";
import preferencesStyles from "./personal-preferences.module.css";

/** Suggestions only fill the composer; current chat scope is never changed. */
export function PersonalPreferenceWelcome({ api, onSuggest, principalId }: { api: typeof browserApi; onSuggest: (text: string) => void; principalId?: string }) {
  const [reading, setReading] = useState<PreferenceView | null>(null);
  const [guidePrompt, setGuidePrompt] = useState<string | null>(null);
  const [statusOpen, setStatusOpen] = useState(false);
  useEffect(() => {
    // Focus always rechecks; browserApi's 60s cache for v1/personal/preferences keeps this cheap.
    let active = true, sequence = 0;
    const refresh = () => {
      const request = ++sequence;
      void api<PreferenceView>("v1/personal/preferences").then(value => {
        if (active && request === sequence && Array.isArray(value?.role_defaults?.welcome_examples) && Array.isArray(value.navigation_candidates)) setReading(value);
      }).catch(() => { /* Optional personalization must not block chat. */ });
      void api<GuideView>("v1/personal/getting-started").then(value => {
        if (active && request === sequence) setGuidePrompt(firstReadyPrompt(value));
      }).catch(() => { /* Optional guidance must not block chat. */ });
    };
    refresh();
    window.addEventListener("focus", refresh);
    return () => { active = false; window.removeEventListener("focus", refresh); };
  }, [api]);
  const baseExamples = reading?.role_defaults.welcome_examples ?? [];
  const candidates = reading?.navigation_candidates ?? [];
  // D795 (P237): what waits on the person and where their projects stand, folded behind one toggle so empty chat stays focused.
  const status = principalId ? <details className="w-full max-w-xl text-left text-xs text-muted-foreground" onToggle={event => { if (event.currentTarget.open) setStatusOpen(true); }}><summary className="cursor-pointer text-center hover:text-foreground">查看当前待办与项目</summary><div className="mt-3">{statusOpen && <QuickStatus api={api} principalId={principalId}/>}</div></details> : null;
  if (!baseExamples.length && !candidates.length && !guidePrompt) return <PaiWelcome onSuggest={onSuggest} extra={status}/>;
  const source = baseExamples.length ? baseExamples : welcomeExamples;
  const examples = guidePrompt ? [guidePrompt, ...source.filter(item => item !== guidePrompt)].slice(0, 3) : source;
  return <div className={styles.empty}>
    <Sparkle size={22} aria-hidden="true"/><h1>有什么想一起解决的？</h1>
    <div className={styles.suggestions}>{examples.map(text => <button key={text} type="button" onClick={() => onSuggest(text)}>{text}<ArrowUpRight size={12} aria-hidden="true"/></button>)}</div>
    {!!candidates.length && <nav aria-label="常用范围" className={`${styles.suggestions} ${preferencesStyles.welcomeNavigation}`}>{candidates.map(item => <a key={`${item.kind}:${item.id}`} href={item.href}>{item.label}<ArrowUpRight size={12} aria-hidden="true"/></a>)}</nav>}
    {status}
  </div>;
}
