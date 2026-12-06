"use client";

import { useEffect, useState } from "react";
import { FileText, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { conversationProgress, processAge, progressCounts, progressTitle, usedSkillName, type RunProcessData } from "@/lib/run-process";
import type { LoadedSkill } from "./pai-conversation";
import styles from "./pai-conversation.module.css";

const ended = ["completed", "partial", "failed", "cancelled"];

/**
 * 本次运行 (design A): what the open run already carries — its state, the skills it loaded,
 * the sources bound to it and its steps. It reads nothing and runs no command; earlier steps,
 * more sources and the receipts stay in the run record.
 */
export function RunAside({ process, skills, onClose }: { process?: RunProcessData | null; skills: LoadedSkill[]; onClose?: () => void }) {
  const [clock, setClock] = useState({ snapshot: "", seconds: 0 });
  const active = !!process && !ended.includes(process.status) && !process.reverted;
  useEffect(() => {
    if (!process || !active) return;
    const snapshot = process.observed_at;
    const started = Date.now();
    const timer = setInterval(() => setClock({ snapshot, seconds: Math.max(0, (Date.now() - started) / 1000) }), 1000);
    return () => clearInterval(timer);
  }, [active, process]);
  if (!process) return null;
  const entries = conversationProgress(process.steps).filter(entry => entry.kind !== "note");
  const shown = entries.slice(-8);
  const state = process.reverted || process.status === "failed" || process.error_code ? "issue" : process.status === "waiting_input" ? "waiting" : active ? "running" : "done";
  const elapsed = clock.snapshot === process.observed_at ? clock.seconds : 0;
  return <aside className={styles.runAside} aria-label="本次运行">
    <section>
      <div className={styles.runAsideHead}>
        <h3>本次运行</h3>
        {onClose && <Button type="button" size="sm" variant="ghost" className={styles.toolbarButton} aria-label="关闭运行详情" onClick={onClose}><X size={14} aria-hidden="true" /></Button>}
      </div>
      <p className={styles.runState} data-state={state}><i aria-hidden="true" />{progressTitle(process, process.steps)}</p>
      <small title="从受理起算，含等你答复的时间">{active ? "已用" : "历时"} {processAge(process, elapsed)}</small>
    </section>
    {skills.length > 0 && <section>
      <h3>用到的技能</h3>
      {skills.map(skill => <p key={`${skill.key}:${skill.version ?? ""}`}>{usedSkillName(skill.key)}</p>)}
    </section>}
    <section>
      <h3>用到的资料</h3>
      {process.sources.length
        ? process.sources.map(source => <p key={source.id} className={styles.runSource} title={source.title}><FileText size={13} aria-hidden="true" /><span>{source.title}</span>{source.current_revision !== source.bound_revision && <small>（已有新版本）</small>}</p>)
        : <p className={styles.runMuted}>{process.source_count ? `绑定了 ${process.source_count} 份资料` : "没有绑定资料"}</p>}
      {process.source_count > process.sources.length && process.sources.length > 0 && <small>共 {process.source_count} 份，其余见运行记录</small>}
    </section>
    {shown.length > 0 && <section>
      <h3>步骤</h3>
      <ol className={styles.runSteps}>
        {shown.map(entry => {
          const count = progressCounts(entry, active);
          return <li key={entry.id} data-state={entry.kind === "issue" ? "issue" : entry.pending && active ? "running" : "done"}>
            <span>{entry.text}</span>{count && <small>{count}</small>}
          </li>;
        })}
      </ol>
      {entries.length > shown.length && <small>更早的 {entries.length - shown.length} 步见对话里的“查看更早步骤”</small>}
    </section>}
    {process.business_receipt_count > 0 && <section>
      <h3>已提交</h3>
      <p>{process.business_receipt_count} 条动作，记录在运行记录里</p>
    </section>}
  </aside>;
}
