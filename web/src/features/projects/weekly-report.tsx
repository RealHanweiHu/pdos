"use client";

/* P290: the project's automatic weekly report — switched on once by the owner, and
   withdrawn by its publisher or the owner. */
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { ENTRY_TIME_ZONES, formatMoment } from "@/lib/format-time";
import { weeklySlotFromIso, weeklySlotSchedule } from "@/lib/personal-summary";
import { refusedOutright, type PreparedCommand } from "@/lib/named-command";
import { automationPreviewCurrent, type WorkspaceApi } from "@/lib/automation-rules";
import type { WorkScope } from "@/lib/project-work";
import { confirmReportSwitch, prepareReportPause, prepareReportSwitch, prepareWithdrawal, readReportCadence, submitWithdrawal, type PreparedSwitch, type ReportCadence } from "./lib/weekly-report";
import styles from "./weekly-report.module.css";

const ZONE = "Asia/Shanghai";
const weekdays: [number, string][] = [[1, "周一"], [2, "周二"], [3, "周三"], [4, "周四"], [5, "周五"], [6, "周六"], [0, "周日"]];
const text = (failure: unknown, fallback: string) => failure instanceof Error && failure.message ? failure.message : fallback;
type Action = "on" | "off";
/** A slot belongs to the rule's zone: a reader elsewhere must not see another day. */
export const slotText = (at: string | null, zone?: string) => at && zone ? `${formatMoment(at, { timeZone: zone })}（${ENTRY_TIME_ZONES.find(item => item.zone === zone)?.label ?? zone}）` : formatMoment(at);

export function WeeklyReportSettings({ api, scope, onClose, onChanged }: { api: WorkspaceApi; scope: WorkScope; onClose: () => void; onChanged: () => void }) {
  const [cadence, setCadence] = useState<ReportCadence | null | undefined>(undefined);
  const [day, setDay] = useState(4), [clock, setClock] = useState("17:00"), [zone, setZone] = useState(ZONE);
  const [prepared, setPrepared] = useState<{ action: Action; firstAt: string; value: PreparedSwitch } | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [attempt, setAttempt] = useState(0);
  const lock = useRef(false), alive = useRef(true);
  const { categoryId, productId, projectId, principalId } = scope;
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    let active = true;
    void readReportCadence(api, { categoryId, productId, projectId, principalId }).then(value => {
      if (!active) return;
      setCadence(value); setError("");
      if (value) { const slot = weeklySlotFromIso(value.first_at, value.original_timezone); setDay(slot.weekday); setClock(slot.clock); setZone(value.original_timezone); }
    }).catch(failure => { if (active) setError(text(failure, "周报设置暂时读不出，请重试。")); });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, principalId, attempt]);
  async function run(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try { await action(); } catch (failure) {
      if (!alive.current) return;
      setError(text(failure, "没有办成，请重试。"));
      // A refusal names a changed rule; the prepared request cannot succeed any more.
      if (refusedOutright((failure as { status?: number })?.status)) setPrepared(null);
    } finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  const prepare = (action: Action) => run(async () => {
    const firstAt = action === "on" ? weeklySlotSchedule(day, zone, clock) : "";
    const value = action === "on" ? await prepareReportSwitch(api, scope, { firstAt, zone }) : await prepareReportPause(api, scope, cadence!.rule_id);
    if (alive.current) setPrepared({ action, firstAt, value });
  });
  const confirm = () => run(async () => {
    if (!prepared) return;
    if (!automationPreviewCurrent(prepared.value.preview)) { setPrepared(null); throw new Error("这次确认已过期，请重新点一次。"); }
    await confirmReportSwitch(api, scope, prepared.value);
    onChanged(); if (alive.current) onClose();
  });
  const on = cadence?.mode === "publish", promise = prepared?.value.promise;
  return <DetailSheet title="每周自动发周报" onClose={onClose}>
    <div className={styles.settings}>
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {cadence === undefined ? (error ? <Button size="sm" variant="outline" onClick={() => setAttempt(value => value + 1)}>重新读取</Button> : <p role="status" className={styles.quiet}>正在读取…</p>)
        : prepared ? <section aria-label={prepared.action === "on" ? "确认开启" : "确认暂停"} className={styles.settings}>
          {prepared.action === "on" ? <>
            <p>第一次：<strong>{formatMoment(prepared.firstAt, { timeZone: zone })}</strong>，以后每周同一时间。</p>
            {promise && ([["到点会做", promise.does], ["先准备，等你点", promise.prepares], ["不会做", promise.never]] as const).filter(([, items]) => items.length).map(([label, items]) => <div key={label}><h4>{label}</h4><ul>{items.map(item => <li key={item}>{item}</li>)}</ul></div>)}
          </> : <p>暂停后不再自动发周报，已发布的周报不变。</p>}
          <div className={styles.actions}><Button size="sm" disabled={busy} onClick={() => void confirm()}>{busy ? "正在保存…" : prepared.action === "on" ? "确认开启" : "确认暂停"}</Button><Button size="sm" variant="outline" disabled={busy} onClick={() => setPrepared(null)}>返回</Button></div>
        </section> : <>
          <p>{on ? `已开启。下次发布：${slotText(cadence!.next_slot_at, cadence!.original_timezone)}。` : cadence ? "现在是小Pai 每周起草、你确认后发布。开启后改为到点直接发布。" : "到点按当时登记的事实生成周报，用你的名义发布。不调用模型，不花预算。"}</p>
          {cadence?.last_outcome?.message && <p className={styles.quiet}>上一期 {slotText(cadence.last_outcome.slot_at, cadence.original_timezone)}：{cadence.last_outcome.message}</p>}
          <div className={styles.fields}>
            <label>每周<select value={String(day)} onChange={event => setDay(Number(event.target.value))}>{weekdays.map(([value, label]) => <option key={value} value={String(value)}>{label}</option>)}</select></label>
            <label>时间<input type="time" required value={clock} onChange={event => setClock(event.target.value)}/></label>
          </div>
          <p className={styles.quiet}>{zone === ZONE ? "北京时间" : zone}。发布前 {cadence?.preview_hours ?? 7} 小时会在“要我决定”里提醒你，可以先改写或自己发。</p>
          <div className={styles.actions}><Button size="sm" disabled={busy} onClick={() => void prepare("on")}>{busy ? "正在准备…" : on ? "修改时间" : "开启"}</Button>{on && <Button size="sm" variant="outline" disabled={busy} onClick={() => void prepare("off")}>暂停自动发</Button>}</div>
        </>}
    </div>
  </DetailSheet>;
}

export function WithdrawReport({ api, scope, updateId, onDone }: { api: WorkspaceApi; scope: WorkScope; updateId: string; onDone: () => void }) {
  const [open, setOpen] = useState(false), [reason, setReason] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  // Kept after an unknown result so the next click repeats the same request, not a second one.
  const prepared = useRef<PreparedCommand | null>(null), lock = useRef(false);
  async function submit() {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try {
      prepared.current ??= await prepareWithdrawal(api, scope, updateId, reason);
      await submitWithdrawal(api, scope, prepared.current);
      prepared.current = null; setOpen(false); onDone();
    } catch (failure) {
      const status = (failure as { status?: number })?.status, expires = prepared.current?.expires_at;
      if (refusedOutright(status) || status === 401 || status === 403 || expires && Date.parse(expires) <= Date.now()) prepared.current = null;
      setError(text(failure, "没能确认是否撤回，请再试一次。"));
    } finally { lock.current = false; setBusy(false); }
  }
  if (!open) return <Button size="xs" variant="ghost" onClick={() => setOpen(true)}>撤回</Button>;
  return <form className={styles.withdraw} aria-label="撤回周报" onSubmit={event => { event.preventDefault(); void submit(); }}>
    <label>撤回原因<input autoFocus required maxLength={1000} value={reason} disabled={busy} onChange={event => { prepared.current = null; setReason(event.target.value); }} placeholder="例如：样机数量写错了"/></label>
    <p className={styles.quiet}>原文留在周报记录里并标明已撤回，项目概览和小Pai 不再引用它。</p>
    {error && <p role="alert" className={styles.error}>{error}</p>}
    <div className={styles.actions}><Button size="xs" type="submit" disabled={busy || !reason.trim()}>{busy ? "正在撤回…" : "撤回这份周报"}</Button><Button size="xs" type="button" variant="ghost" disabled={busy} onClick={() => { prepared.current = null; setOpen(false); setError(""); }}>取消</Button></div>
  </form>;
}
