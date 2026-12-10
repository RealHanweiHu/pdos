"use client";
import { Button } from "@/components/ui/button";
import { DecisionSummary } from "@/components/ui/decision-summary";
import { gateStateNames, type BasisChange, type Governance, type PlanFinish, type ReviewPack, type StageCondition, type StageFollowUp } from "@/lib/project-governance";
import { formatDay } from "@/lib/format-time";
import { utcText } from "@/lib/project-plan-view";
import styles from "./project-governance.module.css";

export type ConditionEdits = Record<string, { owner_id: string; due_date: string }>;

/** Whole days from a to b (date part only); null when either is missing. */
function daysBetween(a: string | null | undefined, b: string | null | undefined) {
  if (!a || !b) return null;
  const day = (value: string) => Date.UTC(+value.slice(0, 4), +value.slice(5, 7) - 1, +value.slice(8, 10));
  return Math.round((day(b) - day(a)) / 86_400_000);
}

/** D850 J-13: when the plan finishes now, against the approved baseline. */
export function finishLine(finish: PlanFinish | undefined) {
  if (!finish?.forecast) return "完工日期还算不出来（有任务缺工期）";
  const shift = daysBetween(finish.baseline, finish.forecast);
  const against = shift === null ? "尚无已批准基线" : shift === 0 ? "与上版基线持平" : shift > 0 ? `比上版基线晚 ${shift} 天` : `比上版基线早 ${-shift} 天`;
  return `完工预测 ${utcText(finish.forecast)} · ${against}`;
}

export function changeText(change: BasisChange) {
  if (!change.key) return change.label;
  const name = (state: BasisChange["before"]) => state ? gateStateNames[state] : "无此项";
  return `${change.label}：${name(change.before)} → ${name(change.after)}`;
}

export function conditionsOf(decision: NonNullable<Governance["decision"]>, edits: ConditionEdits) {
  return decision.conditions.map(item => ({ check_key: item.check_key, owner_id: edits[item.check_key]?.owner_id ?? item.owner_id, due_date: edits[item.check_key]?.due_date ?? item.due_date }));
}

/** The payload of the decision the owner takes on the submitted review (P251 第 4–6 项). */
export function decisionFields(data: Governance, outcome: "approved" | "returned", edits: ConditionEdits, followUps: StageFollowUp[]) {
  const decision = data.decision!;
  const stale = !data.gate.review_current;
  const base = { review: { id: data.review!.id, revision: data.review!.revision }, outcome, ...(stale ? { basis_digest: decision.basis_digest } : {}) };
  if (outcome === "returned") return base;
  const conditions = conditionsOf(decision, edits);
  return { ...base, follow_ups: followUps.map(item => ({ task: item.task, owner_id: item.owner_id, due_date: item.due_date })), ...(conditions.length ? { conditions } : {}), ...(decision.baseline_plan ? { plan: decision.baseline_plan } : {}) };
}

/**
 * D820 + D850 J-3: the stage decision card at the top of the page. The gate result is shown and
 * recorded but does not lock the decision: what is not ready is carried, prefilled, into the
 * next stage; a basis that changed after submission is shown and decided on as it is now.
 */
export function StageDecision({ data, reason, onReason, edits, onEdit, followUpDates, onFollowUpDate, disabled, onDecide }: {
  data: Governance; reason: string; onReason: (value: string) => void;
  edits: ConditionEdits; onEdit: (key: string, value: { owner_id: string; due_date: string }) => void;
  followUpDates: Record<string, string>; onFollowUpDate: (taskId: string, value: string) => void;
  disabled: boolean; onDecide: (outcome: "approved" | "returned") => void;
}) {
  const decision = data.decision;
  if (!decision || !data.review || !data.current_stage) return null;
  const stage = data.current_stage.name;
  const stale = !data.gate.review_current;
  const ready = data.gate.checks.filter(check => check.state === "READY" || check.state === "READY_WITH_CONDITIONS").length;
  const open: StageCondition[] = decision.conditions;
  const lastStage = !decision.next_stage_name;
  const blockedAtEnd = lastStage && decision.open_checks > 0;
  const conclusion = blockedAtEnd ? `${stage}还有 ${decision.open_checks} 项未就绪；这是最后一个阶段，补齐后才能批准`
    : stale ? "提交评审后依据有变化，看过差异后可按当前依据决定"
    : decision.open_checks ? `${stage}还有 ${decision.open_checks} 项未就绪，可带条件通过`
    : `${stage}出口条件已就绪，等你决定`;
  const names = new Map(decision.people.map(person => [person.id, person.name]));
  const lines: [string, string][] = [
    ["会改什么", lastStage ? "全部阶段完成" : `进入${decision.next_stage_name}${open.length ? `；${open.length} 项转为${decision.next_stage_name}的跟进项，下一次评审时重新检查` : ""}`],
    ...(decision.baseline_plan ? [["同时批准", `当前计划 v${decision.baseline_plan.revision} 为基线 · ${finishLine(data.plan?.finish)}`] as [string, string]] : []),
    ["影响谁", open.length ? `跟进项负责人会收到通知（${[...new Set(conditionsOf(decision, edits).map(item => names.get(item.owner_id) ?? "成员"))].join("、")}）` : "项目成员在阶段历史里看到这次决定"],
  ];
  return <DecisionSummary label="阶段决定" tone={blockedAtEnd ? "block" : stale || open.length ? "warn" : "ok"} conclusion={conclusion}
    facts={[["出口条件", `${ready}/${data.gate.checks.length} 就绪`], ["依据", stale ? "提交后有变化" : "与提交时一致"], ["下一阶段", decision.next_stage_name ?? "无"]]}
    lines={lines}
    first={open.length ? { title: "未就绪的检查", items: open.map(item => `${item.label}（${gateStateNames[item.state]}）`) } : undefined}>
    {stale && !!decision.basis_changes?.length && <div className="mt-2"><h4 className="mb-0.5 text-xs font-medium text-muted-foreground">提交后的变化</h4><ul className="list-disc pl-[18px]">{decision.basis_changes.map((change, index) => <li key={change.key ?? index}>{changeText(change)}</li>)}</ul></div>}
    {!!open.length && !lastStage && <details className="mt-2" open><summary className="cursor-pointer text-xs font-medium">跟进项（已预填负责人与期限，只改需要改的）</summary>
      {open.map(item => {
        const value = { owner_id: edits[item.check_key]?.owner_id ?? item.owner_id, due_date: edits[item.check_key]?.due_date ?? item.due_date };
        return <div key={item.check_key} className={styles.formRow}><p>{item.label}</p>
          <label>负责人<select value={value.owner_id} disabled={disabled || item.owner_fixed} onChange={event => onEdit(item.check_key, { ...value, owner_id: event.target.value })}>{decision.people.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}{!names.has(value.owner_id) && <option value={value.owner_id}>任务执行人</option>}</select></label>
          <label>期限<input type="date" value={value.due_date} disabled={disabled} onChange={event => onEdit(item.check_key, { ...value, due_date: event.target.value })}/></label>
        </div>;
      })}
    </details>}
    {!!data.available_follow_ups?.length && !lastStage && <details className="mt-2"><summary className="cursor-pointer text-xs font-medium">另附进行中的任务（下一阶段评审时检查是否已验收）</summary>
      {data.available_follow_ups.map(item => <label className={styles.formRow} key={item.task.id}>{item.title} · {item.owner_name ?? item.owner_id}
        <input type="date" value={followUpDates[item.task.id] ?? ""} disabled={disabled} onChange={event => onFollowUpDate(item.task.id, event.target.value)}/></label>)}
    </details>}
    <label className="mt-2 grid gap-1">决定说明<textarea maxLength={2000} value={reason} disabled={disabled} onChange={event => onReason(event.target.value)} placeholder="决定的依据和要求"/></label>
    <div className={styles.actions}>
      <Button size="sm" variant="outline" disabled={disabled} onClick={() => onDecide("returned")}>退回</Button>
      <Button size="sm" disabled={disabled || blockedAtEnd} onClick={() => onDecide("approved")}>{open.length ? "带条件通过，进入下一阶段" : lastStage ? "批准，完成项目阶段" : "批准，进入下一阶段"}</Button>
    </div>
  </DecisionSummary>;
}

const triggerWords: Record<string, string> = { ready: "出口条件已就绪", milestone: "里程碑任务已完成", date: "阶段评审日临近" };

/** D823: the note a one-click submission carries when the owner wrote none. */
export const packReason = (pack: ReviewPack) => `按系统备好的${pack.stage_name}评审包提交（${pack.ready}/${pack.total} 项就绪）`;

/**
 * P252 item 4 (D823): the current stage's review, already assembled. Submitting is one
 * confirmation; open checks can be passed with conditions in the decision that follows.
 */
export function ReviewPackCard({ pack, reason, onReason, disabled, onSubmit }: {
  pack: ReviewPack; reason: string; onReason: (value: string) => void; disabled: boolean; onSubmit: () => void;
}) {
  const open = pack.gaps.length;
  const conclusion = open ? `${pack.stage_name}评审包已备好：${pack.ready}/${pack.total} 项就绪，${open} 项未就绪可在决定时带条件通过` : `${pack.stage_name}评审包已备好：出口条件全部就绪`;
  const facts: [string, string][] = [
    ["出口条件", `${pack.ready}/${pack.total} 就绪`],
    ["评审日", pack.review_date ? formatDay(pack.review_date) : "未定（批准基线并关联里程碑后有）"],
    ["发布包", pack.release_package ? `已关联 v${pack.release_package.revision}` : "未关联"],
  ];
  return <DecisionSummary label="阶段评审" tone={open ? "warn" : "ok"} conclusion={conclusion} facts={facts}
    lines={[["为什么现在", pack.trigger ? triggerWords[pack.trigger] : "随时可以提交"], ["提交后", "评审依据按当前门禁固定，页顶出现阶段决定，由你具名决定"]]}
    first={open ? { title: "未就绪的检查", items: pack.gaps.map(gap => `${gap.label}（${gateStateNames[gap.state]}）`) } : undefined}>
    <label className="mt-2 grid gap-1">说明（可不填）<textarea maxLength={2000} value={reason} disabled={disabled} onChange={event => onReason(event.target.value)} placeholder={packReason(pack)}/></label>
    <div className={styles.actions}><Button size="sm" disabled={disabled} onClick={onSubmit}>提交评审</Button></div>
  </DecisionSummary>;
}
