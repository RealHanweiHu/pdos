"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { categoryTransport } from "@/lib/category-transport";
import { refusedOutright } from "@/lib/named-command";
import type { ProjectApi } from "@/lib/project-plan-view";
import styles from "./project-governance.module.css";

type Operation = "product.definition.review" | "product.definition.publish";
type ReviewDecision = "accepted" | "returned" | "not_applicable";
type ProfessionalReview = {
  id: string; actor_id: string; actor_name?: string | null; receipt_id: string; self_reviewed: boolean;
  declaration: { decision: ReviewDecision; reason: string };
};
type Specification = {
  project_id: string; product_revision: number;
  definition: { id: string; revision: number; title: string };
  definition_digest: string; framework: { id: string; revision: number };
  review_revision: number; workflow_state: "draft" | "in_review" | "published";
  review_policy_configured: boolean; can_review_roles: string[]; can_publish: boolean;
  change_control?: { change_request_id: string | null; order_id: string | null };
  self_review_roles: string[];
  checks: { role_key: string; role_name: string; state: ReviewDecision | "pending"; review: ProfessionalReview | null; candidates: string[] }[];
  blockers: { content: { key: string; parameter: string }; blocker_reasons: string[] }[];
  receipt_id: string | null;
  required_source_read_set: { artifact_id: string; expected_revision: number }[];
};
type Command = {
  command_id: string; idempotency_key: string; operation: Operation;
  product_id: string; expected_revision: number;
  source_read_set: Specification["required_source_read_set"];
  payload: Record<string, unknown>;
};
type Pending = { stage: "preview" | "execute"; command: Command };
type Prepared = { command: Command; review: Specification & { operation: Operation; self_reviewed?: boolean; declaration: { reason: string; decision?: ReviewDecision } } };
const decisions = { accepted: "通过", returned: "退回", not_applicable: "不适用", pending: "待核对" };

export function SpecificationFreeze(props: { api: ProjectApi; categoryId: string; productId: string; projectId: string; principalId: string; onSaved: () => void; readVersion: number }) {
  return <FreezeForm key={`${props.categoryId}:${props.productId}:${props.projectId}:${props.principalId}`} {...props}/>;
}

function FreezeForm({ api, categoryId, productId, projectId, principalId, onSaved, readVersion }: Parameters<typeof SpecificationFreeze>[0]) {
  const scoped = useMemo(() => categoryTransport(categoryId, api), [categoryId, api]);
  const storageKey = `pdos:specification:${principalId}:${categoryId}:${productId}:${projectId}`;
  const [data, setData] = useState<Specification | null>(null);
  const [reason, setReason] = useState("");
  const [role, setRole] = useState("");
  const [decision, setDecision] = useState<ReviewDecision>("accepted");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [rejected, setRejected] = useState(false);
  const alive = useRef(false), lock = useRef(false);

  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => {
      if (!alive.current) return;
      try {
        const saved = JSON.parse(localStorage.getItem(storageKey) ?? "null");
        if (saved?.command?.product_id === productId && saved.command.payload?.project_id === projectId
          && ["preview", "execute"].includes(saved.stage)
          && ["product.definition.review", "product.definition.publish"].includes(saved.command.operation)) setPending(saved);
      } catch { setError("无法读取本机保存的草稿。"); }
    });
    return () => { alive.current = false; };
  }, [storageKey, productId, projectId]);

  useEffect(() => {
    let active = true;
    void scoped<Specification>(`v1/products/${productId}/projects/${projectId}/specification`).then(value => {
      if (value.project_id !== projectId || !value.definition?.id || !/^[a-f0-9]{64}$/.test(value.definition_digest)
        || !Array.isArray(value.checks) || !Array.isArray(value.can_review_roles)) throw new Error("规格资料加载异常，请刷新。");
      if (active) { setData(value); setError(""); }
    }).catch(failure => {
      if (!active) return;
      setData(null); setError(failure.message);
      if (failure.status === 401 || failure.status === 403) {
        setPrepared(null); setPending(null);
        try { localStorage.removeItem(storageKey); } catch { /* Read denial already hides scoped material. */ }
      }
    });
    return () => { active = false; };
  }, [scoped, productId, projectId, attempt, readVersion, storageKey]);

  function remember(value: Pending | null) {
    localStorage.setItem(storageKey, JSON.stringify(value));
    setPending(value);
  }

  async function run(value: Pending) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(""); setRejected(false);
    try {
      remember(value);
      if (value.stage === "preview") {
        const result = await scoped<Prepared>("v1/commands/preview", value.command);
        if (!alive.current) return;
        if (result.command.command_id !== value.command.command_id || result.command.product_id !== productId
          || result.command.payload.project_id !== projectId || result.review.operation !== value.command.operation
          || result.review.definition.id !== value.command.payload.definition_id) throw new Error("确认信息不一致，请重试。");
        remember(null); setPrepared(result);
      } else {
        const receipt = await scoped<{ id: string; operation: string; subject_id: string; subject_type: string }>("v1/commands", value.command);
        if (!alive.current) return;
        const publication = value.command.operation === "product.definition.publish";
        if (!receipt.id || receipt.operation !== value.command.operation
          || receipt.subject_type !== (publication ? "definition_revision" : "definition_review")
          || publication && receipt.subject_id !== value.command.payload.definition_id) throw new Error("保存结果未确认，请重试。");
        remember(null); setPrepared(null);
        setNotice(publication ? "规格已冻结。" : "核对意见已保存。");
        setAttempt(value => value + 1); onSaved();
      }
    } catch (failure) {
      if (!alive.current) return;
      const problem = failure as Error & { status?: number };
      setError(problem.message);
      setRejected([400, 401, 403, 404, 409, 422].includes(problem.status ?? 0));
      if (refusedOutright(problem.status)) {
        setPrepared(null);
        try { remember(null); } catch { /* The refusal stays visible through the error. */ }
      }
      if (problem.status === 401 || problem.status === 403) {
        setData(null); setPrepared(null);
        try { localStorage.removeItem(storageKey); setPending(null); } catch { /* Keep the failed storage visible through the error. */ }
      }
    } finally { lock.current = false; if (alive.current) setBusy(false); }
  }

  async function prepare(operation: Operation) {
    if (!data || reason.trim().length < 3) { setError("请先填写说明（至少 3 个字）。"); return; }
    await run({ stage: "preview", command: {
      command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation,
      product_id: productId, expected_revision: data.product_revision,
      source_read_set: data.required_source_read_set,
      payload: { project_id: projectId, definition_id: data.definition.id,
        expected_definition_revision: data.definition.revision, expected_review_revision: data.review_revision,
        reason: reason.trim(), ...(operation === "product.definition.review" ? { role_key: data.can_review_roles.includes(role) ? role : data.can_review_roles[0], decision } : {}) },
    } });
  }

  return <section className={styles.history} aria-label="规格核对与冻结">
    <h3>规格核对与冻结</h3>
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {pending && <div className={styles.recovery}><p>上次提交的结果未确认。</p>
      <Button size="sm" disabled={busy} onClick={() => void run(pending)}>重试</Button>
      {(pending.stage === "preview" || rejected) && <Button size="sm" variant="ghost" disabled={busy} onClick={() => { try { remember(null); setPrepared(null); setAttempt(value=>value+1); } catch { setError("浏览器无法保存，请检查浏览器存储设置。"); } }}>放弃，重新提交</Button>}
    </div>}
    {!data ? <Button size="sm" variant="ghost" disabled={busy} onClick={() => setAttempt(value => value + 1)}>加载规格</Button> : <>
      <p>{data.definition.title} · v{data.definition.revision} · {data.workflow_state === "published" ? "已冻结" : data.workflow_state === "in_review" ? "核对中" : "待核对"}</p>
      {!data.review_policy_configured && <p role="status">框架里还没有设置规格核对专业，请先在框架中补充。</p>}
      {data.checks.map(item => <details key={item.role_key}><summary>{item.role_name ?? item.role_key} · {decisions[item.state]}{item.review?.self_reviewed && " · 作者自审"}</summary>
        {item.review ? <p>{item.review.self_reviewed && "自审理由："}{item.review.declaration.reason} · 办理人 {item.review.actor_name?.trim() || "（姓名未知）"}</p> : <p>{item.candidates.length ? "等待该专业的成员核对。" : "项目里还没有这个专业的成员。"}</p>}
      </details>)}
      {data.change_control && !data.change_control.order_id && <p>冻结后修订须先取得涵盖当前规格的变更单批准。</p>}
      {!!data.blockers.length && <details><summary>{data.blockers.length} 项规格待补齐</summary><ul>{data.blockers.map((item,index) => <li key={`${item.content.key}:${index}`}>{item.content.parameter} · {item.blocker_reasons.join("、")}</li>)}</ul></details>}
      {data.workflow_state !== "published" && <fieldset disabled={busy || !!pending || !!prepared}>
        <label>{data.self_review_roles.includes(role || data.can_review_roles[0]) ? "自审理由（必填）" : "说明"}<textarea maxLength={2000} value={reason} onChange={event => setReason(event.target.value)}/></label>
        {!!data.can_review_roles.length && <div className={styles.formRow}>
          <label>专业<select value={role || data.can_review_roles[0]} onChange={event => setRole(event.target.value)}>{data.can_review_roles.map(key => <option key={key} value={key}>{data.checks.find(item=>item.role_key===key)?.role_name ?? key}</option>)}</select></label>
          <label>核对结果<select value={decision} onChange={event => setDecision(event.target.value as ReviewDecision)}><option value="accepted">通过</option><option value="returned">退回</option><option value="not_applicable">不适用</option></select></label>
          <Button size="sm" onClick={() => void prepare("product.definition.review")}>提交核对意见</Button>
        </div>}
        <Button size="sm" disabled={!data.can_publish} onClick={() => void prepare("product.definition.publish")}>冻结规格（项目负责人）</Button>
      </fieldset>}
    </>}
    {prepared && <DetailSheet title={prepared.command.operation === "product.definition.publish" ? "冻结规格" : "提交核对意见"} onClose={() => { if (!busy && !pending) setPrepared(null); }}>
      <p>{prepared.review.definition.title} · v{prepared.review.definition.revision}</p>
      <p>{prepared.review.self_reviewed && "自审理由："}{prepared.review.declaration.reason}</p>
      {prepared.review.declaration.decision && <p>{decisions[prepared.review.declaration.decision]}</p>}
      {error && <p role="alert" className={styles.error}>{error}</p>}
      <Button disabled={busy || !!pending} onClick={() => void run({stage:"execute",command:prepared.command})}>{prepared.command.operation === "product.definition.publish" ? "本人签字冻结" : "确认提交"}</Button>
    </DetailSheet>}
  </section>;
}
