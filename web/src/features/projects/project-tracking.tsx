"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { formatMoment } from "@/lib/format-time";
import type { CockpitApi, ConceptCostView, CostAmount } from "@/lib/project-cockpit";

const sources = { review: "评审", tool_trial: "试模", test: "测试", customer: "客户", supplier: "供应商", incoming: "来料检验", other: "其他" };
type Person = { id: string; name: string | null };
type Issues = { can_report: boolean; members?: Person[]; items: { id: string; source: keyof typeof sources; description: string; assignee?: Person | null; due_date?: string | null; related_object?: string | null; created_at: string; reporter?: Person; resolution: string | null; closed_at?: string | null; closed_by?: Person | null }[] };
const personName = (person?: Person | null) => person?.name?.trim() || "未取得姓名";
type Transport = { api: CockpitApi; path: string };

function useTrackingWrite({ api, path }: Transport, saved: () => void) {
  const pending = useRef<{ payload: string; key: string } | null>(null);
  const lock = useRef(false);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  async function submit(body: Record<string, unknown>) {
    if (lock.current) return false;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const payload = JSON.stringify(body);
      if (pending.current?.payload !== payload) pending.current = { payload, key: crypto.randomUUID() };
      await api(path, { ...body, request_key: pending.current.key });
      pending.current = null;
      saved();
      return true;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "保存结果未确认，请重试。");
      return false;
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return { submit, busy, error };
}

export function ProjectIssues({ api, path, readVersion }: Transport & { readVersion: number }) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ data?: Issues; error?: string; key: string } | null>(null);
  const key = JSON.stringify([path, readVersion, attempt]);
  const current = result?.key === key ? result : null;
  useEffect(() => {
    let active = true;
    void api<Issues>(path).then(data => { if (active) setResult({ data, key }); })
      .catch(failure => { if (active) setResult({ error: (failure as Error).message, key }); });
    return () => { active = false; };
  }, [api, path, key]);
  const reload = () => setAttempt(value => value + 1);
  const { submit, busy, error } = useTrackingWrite({ api, path }, reload);
  async function report(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget, values = new FormData(form);
    const assigneeId = String(values.get("assignee_id") ?? "").trim() || null;
    const dueDate = String(values.get("due_date") ?? "").trim() || null;
    const relatedObject = String(values.get("related_object") ?? "").trim() || null;
    if (await submit({
      kind: "issue",
      source: values.get("source"),
      description: values.get("description"),
      ...(assigneeId ? { assignee_id: assigneeId } : {}),
      ...(dueDate ? { due_date: dueDate } : {}),
      ...(relatedObject ? { related_object: relatedObject } : {}),
    })) form.reset();
  }
  if (current?.error) return <p role="alert">{current.error} <Button onClick={reload}>重新读取</Button></p>;
  const data = current?.data;
  if (!data) return <p role="status">正在读取项目问题…</p>;
  return <section className="space-y-3" aria-label="项目问题">
    {data.can_report && <form className="panel space-y-2" onSubmit={report}>
      <h3>记项目问题</h3>
      <div className="grid gap-3 sm:grid-cols-3">
        <label>发现来源<select name="source">{Object.entries(sources).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label>处理人（可选）<select name="assignee_id"><option value="">暂未指定</option>{(data.members ?? []).map(m => <option key={m.id} value={m.id}>{personName(m)}</option>)}</select></label>
        <label>期望解决日期（可选）<input type="date" name="due_date"/></label>
      </div>
      <label>关联对象或环节（可选）<input name="related_object" maxLength={200} placeholder="例如：EVT 样件 #3、结构件开模、压力传感器验证"/></label>
      <label>发现了什么<textarea name="description" required maxLength={2000}/></label>
      <Button disabled={busy} type="submit">登记问题</Button>
    </form>}
    {error && <p role="alert">{error}</p>}
    <h3>已登记 · {data.items.length}</h3>
    {!data.items.length && <p>还没有项目问题。</p>}
    {data.items.map(item => <article key={item.id} className="panel">
      <p className="whitespace-pre-wrap">{item.description}</p>
      <small>{sources[item.source]}{item.related_object ? ` · 关联：${item.related_object}` : ""}{item.assignee ? ` · 处理人：${personName(item.assignee)}` : ""}{item.due_date ? ` · 期限：${item.due_date}` : ""} · {item.reporter ? `${personName(item.reporter)} 登记于 ` : ""}{formatMoment(item.created_at)} · {item.resolution ? "已关闭" : "待处理"}</small>
      {item.resolution ? <p>处理结果 · {item.resolution}{item.closed_at ? <small> · {personName(item.closed_by)} 关闭于 {formatMoment(item.closed_at)}</small> : null}</p> : data.can_report && <details><summary>关闭问题</summary>
        <form onSubmit={event => {
          event.preventDefault();
          void submit({ kind: "close", issue_id: item.id, resolution: new FormData(event.currentTarget).get("resolution") });
        }}><label>处理结果<textarea name="resolution" required maxLength={2000}/></label><Button disabled={busy}>确认关闭</Button></form>
      </details>}
    </article>)}
  </section>;
}

const money = (value?: CostAmount | null) => value ? [value.amount, value.currency].filter(Boolean).join(" ") : "待填写";

export function ConceptCost({ value, owner, api, path, onSaved }: Transport & {
  value: ConceptCostView; owner: boolean; onSaved: () => void;
}) {
  const { submit, busy, error } = useTrackingWrite({ api, path }, onSaved);
  const goals = value.goals;
  return <section className="panel space-y-2" aria-label="商业目标与概念成本">
    <h3 className="font-semibold">商业目标与概念成本</h3>
    <p>单件目标 {money(value.target)} · 当前估算 {value.estimate == null ? "待估算" : money({ amount: value.estimate, currency: value.currency })} · 差额 {value.delta == null ? "待核对" : money({ amount: value.delta, currency: value.currency })}</p>
    {!value.goals_readable && <p>立项目标的固定版本或来源当前不可读。</p>}
    {value.goals_readable && <p className="text-sm">目标售价 {money(goals.target_price)} · 模具投入 {money(goals.tooling)} · 预计销量 {goals.volume?.amount ?? "待填写"} · 上市窗口 {goals.launch_window ?? "待填写"}</p>}
    {value.basis && <p className="text-sm">估算依据 · {value.basis}</p>}
    {owner && value.can_edit && <details><summary>更新概念成本</summary><form className="space-y-2" onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      void submit({ kind: "cost", expected_revision: value.revision, currency: fields.get("currency"),
        target: fields.get("target") || null, estimate: fields.get("estimate") || null, basis: fields.get("basis") });
    }}>
      <label>币种<input name="currency" required pattern="[A-Z]{3}" maxLength={3} defaultValue={value.currency ?? value.target?.currency ?? "CNY"}/></label>
      <label>项目单件目标（留空沿用立项目标）<input name="target" type="number" min="0" step="0.0001" defaultValue={value.target_override ?? ""}/></label>
      <label>当前单件估算<input name="estimate" type="number" min="0" step="0.0001" defaultValue={value.estimate ?? ""}/></label>
      <label>估算依据<textarea name="basis" required maxLength={2000} defaultValue={value.basis ?? ""}/></label>
      <Button disabled={busy}>保存概念成本</Button>
      {error && <p role="alert">{error}</p>}
    </form></details>}
  </section>;
}
