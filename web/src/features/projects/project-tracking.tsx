"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { formatMoment } from "@/lib/format-time";
import type { CockpitApi, ConceptCostView, CostAmount } from "@/lib/project-cockpit";

const sources = { review: "评审", tool_trial: "试模", test: "测试", customer: "客户", supplier: "供应商", incoming: "来料检验", other: "其他", g0: "立项决定" };
const types = { issue: "问题", risk: "风险", quality: "质量问题" } as const;
const severities = { critical: "严重", high: "高", medium: "中", low: "低" } as const;
type IssueType = keyof typeof types;
type Person = { id: string; name: string | null };
type HistoryEvent = { kind: "close" | "reopen"; at: string; by?: Person | null; note?: string | null };
type IssueItem = { id: string; type: "issue" | "risk"; origin: "logged" | "g0"; source: keyof typeof sources; description: string; severity?: keyof typeof severities | null; status: "open" | "closed"; assignee?: Person | null; due_date?: string | null; related_object?: string | null; created_at: string; reporter?: Person | null; resolution: string | null; closed_at?: string | null; closed_by?: Person | null; reopened?: number; history?: HistoryEvent[] };
type QualityItem = { id: string; type: "quality"; description: string; severity?: keyof typeof severities | null; status: "open" | "closed"; stage: string; assignee?: Person | null; updated_at: string };
/** D981: open and closed per type, counted by the server (tracking.issue_counts); 小Pai reads the same. */
type IssueCounts = Record<"all" | "issue" | "risk" | "quality", { open: number; closed: number }>;
type Issues = { can_report: boolean; members?: Person[]; items: IssueItem[]; quality?: QualityItem[]; counts: IssueCounts };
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

type Filter = "all" | IssueType;
type StateFilter = "open" | "closed" | "all";

/** P258: one list for issues, risks and quality issues, told apart by type. */
export function ProjectIssues({ api, path, readVersion, principalId, onOpenQuality }: Transport & { readVersion: number; principalId?: string; onOpenQuality?: (issueId: string) => void }) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ data?: Issues; error?: string; key: string } | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [state, setState] = useState<StateFilter>("open");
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
    const optional = (name: string) => String(values.get(name) ?? "").trim() || null;
    const assigneeId = optional("assignee_id"), dueDate = optional("due_date"), relatedObject = optional("related_object"), severity = optional("severity");
    if (await submit({
      kind: "issue",
      type: values.get("type"),
      source: values.get("source"),
      description: values.get("description"),
      ...(severity ? { severity } : {}),
      ...(assigneeId ? { assignee_id: assigneeId } : {}),
      ...(dueDate ? { due_date: dueDate } : {}),
      ...(relatedObject ? { related_object: relatedObject } : {}),
    })) form.reset();
  }
  if (current?.error) return <p role="alert">{current.error} <Button onClick={reload}>重新读取</Button></p>;
  const data = current?.data;
  if (!data) return <p role="status">正在读取问题…</p>;
  const rows: (IssueItem | QualityItem)[] = [...data.items, ...(data.quality ?? [])];
  const typed = rows.filter(item => filter === "all" || item.type === filter);
  const shown = typed.filter(item => state === "all" || item.status === state);
  const counted = data.counts[filter];
  const canFollow = (item: IssueItem) => data.can_report || (item.origin === "g0" && !!principalId && item.assignee?.id === principalId);
  return <section className="space-y-3" aria-label="问题">
    {data.can_report && <details className="panel"><summary>登记问题或风险</summary><form className="space-y-2" onSubmit={report}>
      <div className="grid gap-3 sm:grid-cols-3">
        <label>类型<select name="type" defaultValue="issue"><option value="issue">问题（已经发生）</option><option value="risk">风险（可能发生）</option></select></label>
        <label>发现来源<select name="source">{Object.entries(sources).filter(([id]) => id !== "g0").map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label>严重度（可选）<select name="severity"><option value="">未分级</option><option value="high">高</option><option value="medium">中</option><option value="low">低</option></select></label>
        <label>处理人（可选）<select name="assignee_id"><option value="">暂未指定</option>{(data.members ?? []).map(m => <option key={m.id} value={m.id}>{personName(m)}</option>)}</select></label>
        <label>期望解决日期（可选）<input type="date" name="due_date"/></label>
        <label>关联对象或环节（可选）<input name="related_object" maxLength={200} placeholder="例如：EVT 样件 #3、结构件开模"/></label>
      </div>
      <label>描述<textarea name="description" required maxLength={2000}/></label>
      <p className="text-xs text-muted-foreground">正式测试失败由验证流程登记为质量问题，不在这里登记。</p>
      <Button disabled={busy} type="submit">登记</Button>
    </form></details>}
    {error && <p role="alert">{error}</p>}
    <div className="flex flex-wrap items-center gap-2">
      <nav className="workspace-view-tabs" aria-label="按类型筛选">{(["all", "issue", "risk", "quality"] as const).map(id => <button type="button" key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>{id === "all" ? "全部" : types[id]}</button>)}</nav>
      <nav className="workspace-view-tabs" aria-label="按状态筛选">{([["open", "未关闭"], ["closed", "已关闭"], ["all", "全部"]] as const).map(([id, label]) => <button type="button" key={id} aria-pressed={state === id} onClick={() => setState(id)}>{label}</button>)}</nav>
    </div>
    <h3>未关闭 {counted.open} · 已关闭 {counted.closed}</h3>
    {!shown.length && <p>{rows.length ? "没有符合筛选的条目。" : "还没有问题或风险。"}</p>}
    {shown.map(item => item.type === "quality"
      ? <article key={item.id} className="panel">
          <p><strong>{types.quality}</strong>{item.severity ? ` · ${severities[item.severity]}` : ""} · {item.stage}</p>
          <p className="whitespace-pre-wrap">{item.description}</p>
          <small>{item.assignee ? `负责人：${personName(item.assignee)} · ` : ""}更新于 {formatMoment(item.updated_at)}</small>
          {onOpenQuality && <div><Button size="sm" variant="outline" onClick={() => onOpenQuality(item.id)}>{item.status === "open" ? "去处理" : "查看记录"}</Button></div>}
        </article>
      : <IssueCard key={item.id} item={item} members={data.members ?? []} editable={canFollow(item)} busy={busy} submit={submit}/>)}
  </section>;
}

function IssueCard({ item, members, editable, busy, submit }: { item: IssueItem; members: Person[]; editable: boolean; busy: boolean; submit: (body: Record<string, unknown>) => Promise<boolean> }) {
  const closed = item.status === "closed";
  return <article className="panel">
    <p><strong>{types[item.type]}</strong>{item.severity ? ` · ${severities[item.severity]}` : ""} · {closed ? "已关闭" : "未关闭"}{item.reopened ? ` · 重开过 ${item.reopened} 次` : ""}</p>
    <p className="whitespace-pre-wrap">{item.description}</p>
    <small>{sources[item.source]}{item.related_object ? ` · 关联：${item.related_object}` : ""}{item.assignee ? ` · 处理人：${personName(item.assignee)}` : ""}{item.due_date ? ` · 期限：${item.due_date}` : ""} · {item.reporter ? `${personName(item.reporter)} 登记于 ` : "立项时定下 · "}{formatMoment(item.created_at)}</small>
    {closed && <p>处理结果 · {item.resolution}{item.closed_at ? <small> · {personName(item.closed_by)} 关闭于 {formatMoment(item.closed_at)}</small> : null}</p>}
    {!!item.history?.length && <details><summary>处理记录 {item.history.length} 条</summary><ul>{item.history.map((event, index) => <li key={index}>{event.kind === "close" ? "关闭" : "重新打开"} · {personName(event.by)} · {formatMoment(event.at)}{event.note ? ` · ${event.note}` : ""}</li>)}</ul></details>}
    {editable && (closed
      ? <details><summary>重新打开</summary><form onSubmit={event => { event.preventDefault(); void submit({ kind: "reopen", issue_id: item.id, reason: new FormData(event.currentTarget).get("reason") }); }}><label>原因<textarea name="reason" required maxLength={2000}/></label><Button disabled={busy}>确认重新打开</Button></form></details>
      : <>
          <details><summary>修改</summary><form className="space-y-2" onSubmit={event => {
            event.preventDefault();
            const values = new FormData(event.currentTarget), body: Record<string, unknown> = { kind: "update", issue_id: item.id };
            const assignee = String(values.get("assignee_id") ?? ""), due = String(values.get("due_date") ?? ""), severity = String(values.get("severity") ?? "");
            if (assignee !== (item.assignee?.id ?? "")) body.assignee_id = assignee || null;
            if (due !== (item.due_date ?? "")) body.due_date = due || null;
            if (severity !== (item.severity ?? "")) body.severity = severity || null;
            if (Object.keys(body).length > 2) void submit(body);
          }}>
            <div className="grid gap-3 sm:grid-cols-3">
              <label>处理人<select name="assignee_id" defaultValue={item.assignee?.id ?? ""}><option value="">暂未指定</option>{item.assignee && !members.some(m => m.id === item.assignee!.id) && <option value={item.assignee.id}>{personName(item.assignee)}</option>}{members.map(m => <option key={m.id} value={m.id}>{personName(m)}</option>)}</select></label>
              <label>期限<input type="date" name="due_date" defaultValue={item.due_date ?? ""}/></label>
              <label>严重度<select name="severity" defaultValue={item.severity ?? ""}><option value="">未分级</option><option value="high">高</option><option value="medium">中</option><option value="low">低</option></select></label>
            </div>
            <Button disabled={busy}>保存修改</Button>
          </form></details>
          <details><summary>关闭</summary><form onSubmit={event => { event.preventDefault(); void submit({ kind: "close", issue_id: item.id, resolution: new FormData(event.currentTarget).get("resolution") }); }}><label>处理结果<textarea name="resolution" required maxLength={2000}/></label><Button disabled={busy}>确认关闭</Button></form></details>
        </>)}
  </article>;
}

const money = (value?: CostAmount | null) => value ? [value.amount, value.currency].filter(Boolean).join(" ") : "待填写";

export function ConceptCost({ value, owner, api, path, onSaved }: Transport & {
  value: ConceptCostView; owner: boolean; onSaved: () => void;
}) {
  const { submit, busy, error } = useTrackingWrite({ api, path }, onSaved);
  const goals = value.goals;
  return <section className="panel space-y-2" aria-label="商业目标与概念成本">
    <h3 className="font-semibold">商业目标与概念成本</h3>
    <p>单件目标 {money(value.target)} · 当前单件估算 {value.estimate == null ? "待估算" : money({ amount: value.estimate, currency: value.currency })} · 差额 {value.delta == null ? value.delta_note ?? "待核对" : `${money({ amount: value.delta, currency: value.currency })}${value.delta_note ? `（${value.delta_note}）` : ""}`}</p>
    {value.estimate_label && <p className="text-sm text-muted-foreground">估算取自{value.estimate_label}，比手填的估算更新。</p>}
    {!value.goals_readable && <p>立项目标的固定版本或来源当前不可读。</p>}
    {value.goals_readable && <p className="text-sm">目标售价 {money(goals.target_price)}{goals.net_price ? <> · 到手净价 {money(goals.net_price)}</> : null} · 模具投入 {money(goals.tooling)} · 预计销量 {goals.volume?.amount ?? "待填写"} · 上市窗口 {goals.launch_window ?? "待填写"}</p>}
    {value.basis && <p className="text-sm">估算依据 · {value.basis}</p>}
    {owner && value.can_edit && <details><summary>更新概念成本</summary><form className="space-y-2" onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      void submit({ kind: "cost", expected_revision: value.revision, currency: fields.get("currency"),
        target: fields.get("target") || null, estimate: fields.get("estimate") || null, basis: fields.get("basis"),
        ...(fields.get("includes_tax") ? { includes_tax: fields.get("includes_tax") === "yes" } : {}) });
    }}>
      <label>币种<input name="currency" required pattern="[A-Z]{3}" maxLength={3} defaultValue={value.currency ?? value.target?.currency ?? "CNY"}/></label>
      <label>项目单件目标（留空沿用立项目标）<input name="target" type="number" min="0" step="0.0001" defaultValue={value.target_override ?? ""}/></label>
      <label>当前单件估算<input name="estimate" type="number" min="0" step="0.0001" defaultValue={value.manual_estimate ?? (value.estimate_source === "build" ? "" : value.estimate ?? "")}/></label>
      <label>金额是否含税<select name="includes_tax" defaultValue={value.includes_tax == null ? "" : value.includes_tax ? "yes" : "no"}>
        <option value="">未注明</option><option value="no">不含税</option><option value="yes">含税</option>
      </select></label>
      <label>估算依据<textarea name="basis" required maxLength={2000} defaultValue={value.basis ?? ""}/></label>
      <Button disabled={busy}>保存概念成本</Button>
      {error && <p role="alert">{error}</p>}
    </form></details>}
  </section>;
}
