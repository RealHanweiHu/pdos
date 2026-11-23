"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import type { ProjectApi, FrameworkDiff } from "@/lib/project-plan-view";
import styles from "./platform-settings.module.css";

type Kind = "new_product" | "derivative";
type Definition = {
  stages: { key: string; name: string; node: string }[];
  outcomes: { key: string; name: string; stage: string; role: string; redline: boolean; when_any: string[] }[];
  metrics: { key: string; name: string; stage: string; minimum_percent: number }[];
};
type Revision = {
  id: string; revision: number; state: "draft" | "published" | "retired"; reason: string;
  author_id: string; receipt_id: string; created_at: string; framework: Definition;
};
type Reading = { category_revision: number; can_manage: boolean; items: Revision[]; starter?: Definition | null };
const kindNames: Record<Kind, string> = { new_product: "新品", derivative: "派生" };
type Command = {
  command_id: string; idempotency_key: string; operation: "work.framework.draft" | "work.framework.publish";
  category_id: string; product_id: null; expected_revision: number; source_read_set: [];
  payload: Record<string, unknown>;
};
type Pending = { stage: "preview" | "execute"; command: Command };
type Prepared = {
  command: Command;
  review: { operation: string; state: Revision["state"]; next_revision: number; framework: Definition; changes: FrameworkDiff[]; reason: string };
};
const stateNames = { draft: "草稿", published: "已发布", retired: "已停用" };

export function NpiFrameworkSettings({ api, categoryId, principalId }: {
  api: ProjectApi; categoryId: string; principalId: string;
}) {
  const [kind, setKind] = useState<Kind>("new_product");
  const [reading, setReading] = useState<Reading | null>(null);
  const [definition, setDefinition] = useState("");
  const [reason, setReason] = useState("");
  const [editing, setEditing] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [ready, setReady] = useState(false);
  const alive = useRef(false), locked = useRef(false);
  const storage = `pdos:npi-frameworks:${principalId}:${categoryId}`;
  const latest = reading?.items[0];
  const active = reading?.items.find(item => item.state !== "draft");
  const disabled = !ready || busy || !!pending || !!prepared;

  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => {
      if (!alive.current) return;
      try {
        const saved = JSON.parse(localStorage.getItem(storage) ?? "null") as Pending | null;
        if (saved && ["execute", "preview"].includes(saved.stage)
          && ["work.framework.draft", "work.framework.publish"].includes(saved.command.operation)
          && saved.command.category_id === categoryId && saved.command.product_id === null
          && typeof saved.command.command_id === "string" && typeof saved.command.idempotency_key === "string"
          && ["new_product", "derivative"].includes(String(saved.command.payload.project_type))) {
          setKind(saved.command.payload.project_type as Kind);
          setPending(saved);
        }
        setReady(true);
      } catch {
        setError("无法保留本次请求，请恢复浏览器本地存储后刷新。");
      }
    });
    return () => { alive.current = false; };
  }, [storage, categoryId]);

  useEffect(() => {
    let current = true;
    void api<Reading>(`v1/npi-frameworks/${kind}/settings`).then(value => {
      if (current) setReading(value);
    }).catch(failure => { if (current) { setReading(null); setError((failure as Error).message); } });
    return () => { current = false; };
  }, [api, kind, attempt]);

  function retain(value: Pending | null) {
    if (value) localStorage.setItem(storage, JSON.stringify(value));
    else localStorage.removeItem(storage);
    setPending(value);
  }
  async function run(value: Pending) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError("");
    let saved = false;
    try {
      retain(value);
      if (value.stage === "preview") {
        const result = await api<Prepared>("v1/commands/preview", value.command);
        if (result.command.command_id !== value.command.command_id
          || result.command.operation !== value.command.operation
          || result.review.operation !== value.command.operation
          || result.command.payload.project_type !== value.command.payload.project_type) {
          throw new Error("确认材料与本次请求不一致，请重新核对原请求。");
        }
        if (alive.current) { retain(null); setPrepared(result); }
      } else {
        const receipt = await api<{ id: string; subject_type: string; subject_revision: number }>("v1/commands", value.command);
        if (!receipt.id || receipt.subject_type !== "npi_framework_revision") throw new Error("保存回执尚待核实，请按原请求重试。");
        saved = true;
        if (alive.current) {
          retain(null); setPrepared(null); setEditing(false); setReason("");
          setNotice(`框架 v${receipt.subject_revision} 已保存，回执 ${receipt.id}`);
          setAttempt(count => count + 1);
        }
      }
    } catch (failure) {
      if (alive.current) {
        const failed = failure as Error & { status?: number };
        setError(saved ? `业务已保存，读回待刷新。${failed.message}` : failed.message);
        setPrepared(null);
        if (failed.status === 401 || failed.status === 403) setReading(null);
        if ([400, 403, 404, 409, 422].includes(failed.status ?? 0)) retain(null);
      }
    } finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  function prepare(action: "draft" | "publish" | "retire") {
    if (!reading || disabled || !reading.can_manage) return;
    try {
      if (reason.trim().length < 3) throw new Error("请填写至少 3 字的办理说明。");
      const payload = {
        project_type: kind, expected_framework_revision: latest?.revision ?? 0, reason: reason.trim(),
        ...(action === "draft" ? { framework: JSON.parse(definition) as Definition }
          : { action, framework_id: action === "publish" ? latest?.id : active?.id }),
      };
      const command: Command = {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
        operation: action === "draft" ? "work.framework.draft" : "work.framework.publish",
        category_id: categoryId, product_id: null, expected_revision: reading.category_revision,
        source_read_set: [], payload,
      };
      void run({ stage: "preview", command });
    } catch (failure) { setError((failure as Error).message); }
  }
  async function older() {
    const last = reading?.items.at(-1);
    if (!last || last.revision <= 1 || disabled) return;
    setBusy(true); setError("");
    try {
      const rows = await api<Revision[]>(`v1/npi-frameworks/${kind}?before_revision=${last.revision}`);
      if (alive.current) setReading(value => value ? {...value, items:[...value.items, ...rows.filter(row => !value.items.some(item => item.id === row.id))]} : null);
    } catch (failure) {
      if (alive.current) setError((failure as Error).message);
    } finally { if (alive.current) setBusy(false); }
  }

  return <section className="space-y-4 pt-4" aria-label="NPI 框架设置">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="font-semibold">NPI 框架</h2>
      <Button size="sm" variant="ghost" disabled={disabled} onClick={() => { setError(""); setAttempt(value => value + 1); }}>刷新框架</Button>
    </header>
    <label>项目类型<select disabled={disabled} value={kind} onChange={event => {
      setKind(event.target.value as Kind); setReading(null); setEditing(false); setError("");
    }}><option value="new_product">新品</option><option value="derivative">派生</option></select></label>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!reading && !error && <p role="status">正在读取框架版本…</p>}
    {pending && <div className="space-y-2">
      <p>原请求已保留，可核对本次结果。</p>
      <Button size="sm" disabled={busy} onClick={() => void run(pending)}>按原请求核对结果</Button>
      {pending.stage === "preview" && <Button size="sm" variant="outline" onClick={() => retain(null)}>返回编辑</Button>}
    </div>}
    {reading && <>
      <p>{active?.state === "published" ? `当前发布 v${active.revision}` : active ? "框架已停用" : "尚未发布框架"}</p>
      {active?.state !== "published" && <p className={styles.note} role="status">没有已发布的{kindNames[kind]}框架时，立项批准后的{kindNames[kind]}项目不会固定框架，小Pai 也不会为它生成计划。请先发布一版，再批准立项。</p>}
      {reading.can_manage && <div className="space-y-3">
        {!editing ? <div className="flex flex-wrap gap-2">
          {reading.starter && <Button size="sm" disabled={disabled} onClick={() => {
            setDefinition(JSON.stringify(reading.starter, null, 2)); setEditing(true);
            if (!reason.trim()) setReason(`采用标准${kindNames[kind]}框架作为首版`);
          }}>从标准{kindNames[kind]}框架开始</Button>}
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => {
            setDefinition(JSON.stringify(latest?.framework ?? {stages: [], outcomes: [], metrics: []}, null, 2)); setEditing(true);
          }}>{reading.starter ? "从空白起草" : "起草框架修订"}</Button>
        </div> : <>
          <label className="block">框架内容 JSON<textarea className="mt-2 min-h-72 w-full rounded-md border p-3 font-mono text-xs" value={definition} disabled={disabled} onChange={event => setDefinition(event.target.value)}/></label>
          <Button size="sm" disabled={disabled} onClick={() => prepare("draft")}>核对并保存草稿</Button>
        </>}
        <label className="block">办理说明<textarea className="mt-2 block w-full rounded-md border p-2" value={reason} disabled={disabled} maxLength={2000} onChange={event => setReason(event.target.value)}/></label>
        <div className="flex gap-2">
          {latest?.state === "draft" && <Button size="sm" disabled={disabled} onClick={() => prepare("publish")}>核对发布本版</Button>}
          {active?.state === "published" && <Button size="sm" variant="outline" disabled={disabled} onClick={() => prepare("retire")}>核对停用框架</Button>}
        </div>
      </div>}
      <div className="space-y-3">{reading.items.map(item => <details key={item.id}>
        <summary>v{item.revision} · {stateNames[item.state]}</summary>
        <p className={styles.note}>{item.reason} · 具名人 {item.author_id}</p>
        <p className={styles.note}>{item.created_at}</p>
        <p className={styles.note}>回执 {item.receipt_id}</p>
        {item.framework.stages.map(stage => <section className="mt-3" key={stage.key}>
          <h3 className="font-medium">{stage.name} · {stage.node}</h3>
          <ul className="mt-1 space-y-1 text-sm">{item.framework.outcomes.filter(outcome => outcome.stage === stage.key).map(outcome =>
            <li key={outcome.key}>{outcome.name} · {outcome.role}{outcome.redline && " · 红线"}{!!outcome.when_any.length && ` · 条件 ${outcome.when_any.join("、")}`}</li>)}</ul>
          {item.framework.metrics.filter(metric => metric.stage === stage.key).map(metric => <p className={styles.note} key={metric.key}>{metric.name} ≥ {metric.minimum_percent}%</p>)}
        </section>)}
        <details className="mt-3"><summary>固定内容 JSON</summary><pre className="overflow-x-auto text-xs">{JSON.stringify(item.framework, null, 2)}</pre></details>
      </details>)}</div>
      {(reading.items.at(-1)?.revision ?? 0) > 1 && <Button size="sm" variant="outline" disabled={disabled} onClick={() => void older()}>读取更早版本</Button>}
    </>}
    {prepared && <DetailSheet title={prepared.review.state === "draft" ? "确认保存框架草稿" : prepared.review.state === "published" ? "具名发布框架" : "具名停用框架"} onClose={() => { if (!busy) setPrepared(null); }}>
      <div className="space-y-4">
        <p>v{prepared.review.next_revision} · {stateNames[prepared.review.state]}</p><p>{prepared.review.reason}</p>
        <ul>{prepared.review.changes.map(change => <li key={`${change.section}:${change.key}`}>{change.before ? change.after ? "修改" : "移除" : "新增"}{change.after?.redline ? "红线" : ""} · {change.after?.name ?? change.before?.name}</li>)}</ul>
        <p className={styles.note}>项目继续采用各自固定版本，新版本差异可在项目中核对升级。</p>
        <details><summary>核对本版全部内容</summary><pre className="overflow-x-auto text-xs">{JSON.stringify(prepared.review.framework, null, 2)}</pre></details>
        {error && <p role="alert">{error}</p>}
        <div className="flex gap-2"><Button variant="outline" disabled={busy} onClick={() => setPrepared(null)}>返回编辑</Button><Button disabled={busy} onClick={() => void run({stage: "execute", command: prepared.command})}>{prepared.review.state === "draft" ? "确认保存草稿" : prepared.review.state === "published" ? "本人发布本版框架" : "本人停用框架"}</Button></div>
      </div>
    </DetailSheet>}
  </section>;
}
