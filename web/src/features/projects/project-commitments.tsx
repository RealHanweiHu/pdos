"use client";

import { useEffect, useState } from "react";
import { Handshake } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { readProjectWork, workRecord, workSame, workUuid } from "@/lib/project-work";
import type { ProjectWorkApi, ProjectWorkView, WorkCommitment, WorkScope } from "@/lib/project-work";
import { readFulfillment } from "@/features/projects/lib/commitment-fulfillment";
import type { FulfillmentCommitment, FulfillmentReview, FulfillmentView } from "@/features/projects/lib/commitment-fulfillment";
import styles from "./project-commitments.module.css";

type Props = WorkScope & { api: ProjectWorkApi; readVersion: number };
type FixedCommitment = WorkCommitment & { task_revision: number; recorded_at: string };
type PairedCommitment = { commitment: FixedCommitment; projection: FulfillmentCommitment };
type CommitmentReading = { view: ProjectWorkView; fulfillment: FulfillmentView; commitments: PairedCommitment[] };
const taskStates: Record<string, string> = { proposed: "待分派", assigned: "待接受", accepted: "已接受", in_progress: "进行中", submitted: "待验收", completed: "验收通过", cancelled: "已取消" };
const rawInstant = (value: unknown): value is string => typeof value === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));

/** The shared readers preserve these Snapshot fields beyond their older TS declarations. */
function fixedCommitment(value: unknown): FixedCommitment {
  if (!workRecord(value) || !Number.isSafeInteger(value.task_revision) || Number(value.task_revision) < 1 || !rawInstant(value.recorded_at) || !rawInstant(value.created_at)
    || !(value.replaces === null || workRecord(value.replaces) && workUuid(value.replaces.id) && Number.isSafeInteger(value.replaces.revision) && Number(value.replaces.revision) > 0)) throw new Error("承诺没能完整加载，请刷新重试。");
  return value as FixedCommitment;
}
export function currentProjectCommitments(view: ProjectWorkView): FixedCommitment[] {
  const current = view.commitments.filter(item => item.status === "current");
  if (new Set(current.map(item => item.id)).size !== current.length) throw new Error("承诺记录有重复，请刷新重试。");
  return current.map(fixedCommitment);
}

/** Independently read heads must agree before any fulfillment state is published. */
export function pairProjectCommitments(view: ProjectWorkView, fulfillment: FulfillmentView): PairedCommitment[] {
  const mismatch = () => { throw new Error("承诺与履行记录对不上，请刷新重试。"); };
  if (view.project.id !== fulfillment.project.id || view.project.revision !== fulfillment.project.revision || view.product_revision !== fulfillment.product_revision) mismatch();
  const commitments = currentProjectCommitments(view), projections = fulfillment.commitments.filter(item => item.status === "current");
  const byId = new Map(projections.map(item => [item.id, item]));
  if (byId.size !== projections.length || commitments.length !== projections.length) mismatch();
  const keys = ["id", "revision", "task_id", "task_revision", "promisor_id", "recipient_id", "outcome_keys", "promised_at", "original_timezone", "calendar_id", "recorded_at", "created_at", "replaces"] as const;
  return commitments.map(commitment => {
    const projection = byId.get(commitment.id);
    if (!projection) return mismatch();
    const fixed = fixedCommitment(projection);
    if (keys.some(key => !workSame(commitment[key], fixed[key]))) mismatch();
    const task = view.tasks.find(item => item.id === commitment.task_id);
    if (!task || !["id", "version_id", "revision", "state", "title"].every(key => workSame(task[key as keyof typeof task], projection.task[key as keyof typeof projection.task]))) mismatch();
    const records = projection.fulfillment.history;
    if (records.some(record => record.state !== (record.decision === "accepted" ? "fulfilled" : "open"))) mismatch();
    return { commitment, projection };
  });
}

export function ProjectCommitments(props: Props) {
  return <ScopedProjectCommitments key={JSON.stringify([props.principalId, props.categoryId, props.productId, props.projectId, props.readVersion])} {...props} />;
}

function ScopedProjectCommitments({ api, categoryId, productId, projectId, principalId }: Props) {
  const [attempt, setAttempt] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const [reading, setReading] = useState<{ api: ProjectWorkApi; attempt: number; data: CommitmentReading | null; error: string } | null>(null);
  const current = reading?.api === api && reading.attempt === attempt ? reading : null;
  const data = current?.data ?? null, error = current?.error ?? "";
  useEffect(() => {
    let active = true;
    const scope = { categoryId, productId, projectId, principalId };
    void Promise.all([readProjectWork(api, scope), readFulfillment(api, scope)]).then(([view, fulfillment]) => {
      const commitments = pairProjectCommitments(view, fulfillment);
      if (active) setReading({ api, attempt, data: { view, fulfillment, commitments }, error: "" });
    }).catch(failure => { if (active) setReading({ api, attempt, data: null, error: failure instanceof Error ? failure.message : "承诺没能加载。" }); });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, principalId, attempt]);
  const refresh = () => { setAttempt(value => value + 1); setExpanded(false); };
  const shown = data ? expanded ? data.commitments : data.commitments.slice(0, 3) : [];
  const fulfilled = data ? data.commitments.filter(item => item.projection.fulfillment.state === "fulfilled").length : 0;
  return <section className={styles.panel} aria-label="项目关键承诺">
    <header className={styles.heading}><p><Handshake size={15} aria-hidden="true" /><strong>关键承诺</strong>{data && <span>{data.commitments.length} 条{fulfilled ? ` · ${fulfilled} 条已确认履行` : ""}</span>}</p><Button type="button" size="xs" variant="ghost" aria-label="刷新承诺" onClick={refresh}>刷新</Button></header>
    {error ? <div className={styles.notice} role="alert"><p>承诺没能加载：{error}</p><Button type="button" size="xs" variant="outline" onClick={refresh}>重试</Button></div> : !data ? <p className={styles.notice} role="status">正在加载…</p> : <>
      {data.commitments.length === 0 ? <p className={styles.empty}>还没有承诺。成员承接任务并答应完成时间后，会列在这里。</p> : <div className={styles.list}>{shown.map(item => <CommitmentRow key={item.commitment.id} value={item.commitment} projection={item.projection} view={data.view} />)}</div>}
      {data.commitments.length > 3 && <Button type="button" size="xs" variant="ghost" className={styles.expand} aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>{expanded ? "收起" : `再显示 ${data.commitments.length - 3} 条`}</Button>}
    </>}
  </section>;
}

function CommitmentRow({ value, projection, view }: { value: FixedCommitment; projection: FulfillmentCommitment; view: ProjectWorkView }) {
  const member = (id: string) => { const matches = view.members.filter(item => item.id === id); return matches.length === 1 ? matches[0].name : "未知成员"; };
  const task = view.tasks.find(item => item.id === value.task_id);
  return <article className={styles.row} aria-label={`承诺：${task?.title ?? "任务"}`} data-commitment={value.id}>
    <div className={styles.main}>
      <p className={styles.task}><strong>{task?.title ?? "未知任务"}</strong>{task && taskStates[task.state] && <span>{taskStates[task.state]}</span>}</p>
      <p className={styles.people}><strong>{member(value.promisor_id)}</strong><span>承诺给</span><strong>{member(value.recipient_id)}</strong></p>
      <details className={styles.details}><summary>承诺成果（{value.outcome_keys.length}）</summary><ul>{value.outcome_keys.map(key => <li key={key}>{task?.outcomes.find(outcome => outcome.key === key)?.text ?? key}</li>)}</ul></details>
    </div>
    <div className={styles.time}><span>承诺完成</span>{value.promised_at ? <time dateTime={value.promised_at} title={value.promised_at}>{new Date(value.promised_at).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" })}</time> : <strong>未定</strong>}</div>
    <FulfillmentReading value={projection} members={view.members} />
  </article>;
}

function FulfillmentReading({ value, members }: { value: FulfillmentCommitment; members: ProjectWorkView["members"] }) {
  const state = value.fulfillment, review = state.review;
  const member = (id: string) => { const matches = members.filter(item => item.id === id); return matches.length === 1 ? matches[0].name : "未知成员"; };
  const label = state.state === "fulfilled" ? "已确认履行" : review ? "已退回补充" : "待核对";
  return <div className={styles.fulfillment}>
    <p className={styles.fulfillmentState} data-state={state.state}>{label}</p>
    {review && <p className={styles.meta}>核对人：{member(review.actor_id)}<span><time dateTime={review.recorded_at} title={review.recorded_at}>{new Date(review.recorded_at).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" })}</time></span></p>}
    {review && <details className={styles.reviewHistory}><summary>核对历史（{state.history.length}）</summary>
      {state.history.map(record => <ReviewRecord key={record.id} value={record} current={record.id === review.id && record.revision === review.revision} actor={member(record.actor_id)} />)}
    </details>}
  </div>;
}
function ReviewRecord({ value, current, actor }: { value: FulfillmentReview; current: boolean; actor: string }) {
  const checkLabels = { accepted: "满足", rejected: "不满足", unknown: "待确认" };
  return <section className={styles.review} aria-label={`${actor}的核对记录`}>
    <h4>{value.decision === "accepted" ? "确认履行" : "退回补充"}{current ? " · 最新" : ""}</h4>
    <p>{actor} · <time dateTime={value.recorded_at} title={value.recorded_at}>{new Date(value.recorded_at).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" })}</time></p>
    <ul>{value.checks.map(check => <li key={check.key}><code>{check.key}</code> · {checkLabels[check.decision]}：{check.reason}</li>)}</ul>
  </section>;
}
