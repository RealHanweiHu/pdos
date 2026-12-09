"use client";

import { formatMoment } from "@/lib/format-time";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { BarList, DailyBars, LimitMeter } from "@/components/ui/viz";
import { budgetIntegerMax, budgetPendingKey, dollars, matchBudgetReceipt, microDollars, parseBudgetPending, validLimits, type AgentBudget, type BudgetCommand, type BudgetLimits, type BudgetPreview, type BudgetReading, type BudgetReceipt, type BudgetUsage, type MemberBudgetList, type MemberBudgetRow } from "@/features/settings/lib/agent-budgets";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { WorkspaceTransport } from "@/lib/workspace-api";

function Usage({ row, unlimited = false }: { row: AgentBudget; unlimited?: boolean }) {
  if (unlimited) return <div className="space-y-1 text-sm"><p>费用：已计 {dollars(row.spent_micro_usd)} · 占用 {dollars(row.held_micro_usd)} USD · 不设额度</p><p>调用 {row.calls} 次 · 不设次数上限</p><p>输入：已用 {row.used_input_tokens} · 占用 {row.held_input_tokens} tokens</p><p>输出：已用 {row.used_output_tokens} · 占用 {row.held_output_tokens} tokens · 按模型支持范围生成</p></div>;
  // D914: each limit as a meter — solid is used, hatched is held by calls still running.
  return <div className="space-y-1">{row.development_unlimited && <p className="text-sm">此记录含开发期不限额用量；以下额度保留原设置。</p>}
    <LimitMeter label="费用" used={row.spent_micro_usd} held={row.held_micro_usd} limit={row.limit_micro_usd} text={`已计 ${dollars(row.spent_micro_usd)} · 占用 ${dollars(row.held_micro_usd)} / ${dollars(row.limit_micro_usd)} USD`}/>
    <LimitMeter label="调用" used={row.calls} held={0} limit={row.call_limit} text={`${row.calls} / ${row.call_limit} 次`}/>
    <LimitMeter label="输入" used={row.used_input_tokens} held={row.held_input_tokens} limit={row.input_token_limit} text={`已用 ${row.used_input_tokens} · 占用 ${row.held_input_tokens} / ${row.input_token_limit} tokens`}/>
    <LimitMeter label="输出" used={row.used_output_tokens} held={row.held_output_tokens} limit={row.output_token_limit} text={`已用 ${row.used_output_tokens} · 占用 ${row.held_output_tokens} / ${row.output_token_limit} tokens`}/>
    <p className="text-xs text-muted-foreground">实色为已计，斜线为进行中的调用暂时占用。</p>
  </div>;
}

/** D914: where the reader's own budget went — per local day, and by what started the run. */
function UsageDetail({ usage }: { usage: BudgetUsage }) {
  const total = usage.days.reduce((sum, day) => sum + day.micro_usd, 0);
  return <div className="grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
    <section aria-label="每天用量" className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2"><h3 className="text-sm font-medium">每天用量</h3><span className="text-xs text-muted-foreground">近 {usage.window_days} 天共 {dollars(total)} USD</span></div>
      <DailyBars label={`近 ${usage.window_days} 天每天用量`} days={usage.days.map(day => ({ date: day.date, value: day.micro_usd, note: `${day.calls} 次调用` }))} format={value => `${dollars(value)} USD`}/>
    </section>
    <section aria-label="用在哪里" className="space-y-2 rounded-lg border border-border p-3">
      <h3 className="text-sm font-medium">用在哪里</h3>
      <BarList label="按发起方式的用量" empty="这份预算还没有用量。" items={usage.by_trigger.filter(item => item.micro_usd > 0).map(item => ({ key: item.trigger, label: item.label, value: item.micro_usd, display: `${(item.micro_usd / 1_000_000).toFixed(2)} USD`, title: `${item.label} · ${dollars(item.micro_usd)} USD · ${item.runs} 次运行` }))}/>
      {usage.by_trigger.some(item => item.micro_usd > 0) && <p className="text-xs text-muted-foreground">条长按金额比例；悬停看金额和运行次数。</p>}
    </section>
  </div>;
}

const BUDGET_PRESETS = [
  { label: "轻度 $5 / 500次", amount: "5", calls: "500", input: "5000000", output: "1000000" },
  { label: "标准 $20 / 2000次", amount: "20", calls: "2000", input: "20000000", output: "4000000" },
  { label: "高频 $50 / 5000次", amount: "50", calls: "5000", input: "50000000", output: "10000000" },
] as const;

// Without `member` this is the person's own budget; with it, a tenant administrator
// configures that named member's budget (P47 item 5). The server re-checks both.
export function ConnectedAgentBudgets({ api, principalId, categoryId, member, onChanged }: { api: WorkspaceTransport; principalId: string; categoryId: string; member?: { id: string; name: string }; onChanged?: () => void }) {
  const prefix = useId(), epoch = useRef(0), locked = useRef(false), focus = useRef<HTMLElement>(null), noticeFocus = useRef<HTMLParagraphElement>(null);
  const memberId = member?.id, owner = memberId ?? principalId, whose = member ? member.name : "本人";
  const key = budgetPendingKey(principalId, categoryId, memberId);
  const [reading, setReading] = useState<BudgetReading | null>(null), [preview, setPreview] = useState<BudgetPreview | null>(null);
  const [pending, setPending] = useState<BudgetCommand | null>(null), [busy, setBusy] = useState(true), [broken, setBroken] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [form, setForm] = useState({ amount: "20", input: "20000000", output: "4000000", calls: "2000" });
  const [formOpen, setFormOpen] = useState(false);
  useEffect(() => { if (preview || pending) focus.current?.focus(); }, [preview, pending]);
  useEffect(() => { if (notice) noticeFocus.current?.focus(); }, [notice]);

  async function load(current: number, cursor?: string) {
    const value = await api<BudgetReading>(`v1/agent-budgets?page_size=20${memberId ? `&member_id=${encodeURIComponent(memberId)}` : ""}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
    if (value.requester_id !== owner) throw new Error("预算读取范围与所选成员不一致。");
    if (epoch.current === current) setReading(previous => cursor && previous ? { ...value, items: [...previous.items, ...value.items] } : value);
    return value;
  }
  function accept(original: BudgetCommand, receipt: BudgetReceipt, current: number) {
    if (!matchBudgetReceipt(receipt, original, principalId, categoryId, memberId)) throw new Error("返回的结果与这次预算操作对不上，请再试一次。");
    if (epoch.current !== current) return;
    setPending(null); setPreview(null);
    setNotice(`${original.payload.action === "allocate" ? "新预算已建立" : "活动预算已停用"} · 记录 ${receipt.id}`);
    onChanged?.();
    try { localStorage.removeItem(key); }
    catch { setError("已办理成功。浏览器里暂存的操作记录还没清掉，重新打开时会再查看一次结果。"); }
  }
  useEffect(() => {
    const current = ++epoch.current; locked.current = true;
    async function open() {
      try {
        const raw = localStorage.getItem(key);
        if (raw) {
          let original: BudgetCommand;
          try { original = parseBudgetPending(raw, categoryId, memberId); }
          catch (failure) { setBroken(true); throw failure; }
          if (epoch.current !== current) return;
          setPending(original);
          const value = await api<{ receipt: BudgetReceipt | null }>("v1/agent-budgets/recover", original);
          if (value.receipt) accept(original, value.receipt, current);
        }
      } catch (failure) { if (epoch.current === current) setError((failure as Error).message); }
      try { await load(current); }
      catch (failure) { if (epoch.current === current) setError((failure as Error).message); }
      finally { if (epoch.current === current) { locked.current = false; setBusy(false); } }
    }
    void open();
    return () => { epoch.current = current + 1; };
    // The workspace remounts this component on person/category changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, categoryId, memberId]);
  async function run(action: (current: number) => Promise<void>) {
    if (locked.current) return;
    const current = epoch.current; locked.current = true; setBusy(true); setError("");
    try { await action(current); }
    catch (failure) { if (epoch.current === current) setError((failure as Error).message); }
    finally { if (epoch.current === current) { locked.current = false; setBusy(false); } }
  }
  async function prepare(action: "allocate" | "stop", limits: BudgetLimits | null, current: number) {
    const value = await load(current);
    if (!value.can_edit) throw new Error("当前身份已无预算变更权限。");
    if (action === "stop" && !value.active_budgets.length) { if (epoch.current === current) setNotice("当前已没有活动预算。"); return; }
    const result = await api<BudgetPreview>("v1/commands/preview", { command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
      category_id: categoryId, product_id: null, operation: "ai.budget.configure", expected_revision: value.category_revision, source_read_set: [],
      payload: { action, expected_active_digest: value.active_digest, limits, ...(memberId ? { member_id: memberId } : {}) } });
    if (epoch.current === current) { setPreview(result); setNotice(""); }
  }
  function allocate(event: FormEvent) {
    event.preventDefault();
    void run(async current => {
      const limits = { limit_micro_usd: microDollars(form.amount), input_token_limit: Number(form.input), output_token_limit: Number(form.output), call_limit: Number(form.calls) };
      if (!validLimits(limits)) throw new Error("请填写有效的费用额度、调用次数和 token 额度。");
      const value = await load(current);
      if (!value.can_edit) throw new Error("当前身份已无预算变更权限。");
      const command: BudgetCommand = {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
        category_id: categoryId, product_id: null, operation: "ai.budget.configure",
        expected_revision: value.category_revision, source_read_set: [],
        payload: { action: "allocate", expected_active_digest: value.active_digest, limits, ...(memberId ? { member_id: memberId } : {}) },
      };
      await save(command, current);
      if (epoch.current === current) setFormOpen(false);
    });
  }
  async function save(original: BudgetCommand, current: number) {
    localStorage.setItem(key, JSON.stringify(original));
    if (epoch.current === current) { setPending(original); setPreview(null); }
    let receipt: BudgetReceipt;
    try { receipt = await api<BudgetReceipt>("v1/commands", original); }
    catch (failure) {
      const status = (failure as { status?: number }).status;
      if (epoch.current === current && status !== undefined && status >= 400 && status < 500) { localStorage.removeItem(key); setPending(null); }
      throw failure;
    }
    accept(original, receipt, current);
    try { await load(current); }
    catch { if (epoch.current === current) setError("预算变更已保存；列表没有读出来，请刷新。"); }
  }
  const disabled = busy || !reading?.can_edit || !!pending || !!preview || broken;
  const showForm = formOpen || (!!reading?.can_edit && !reading.active_budgets.length);
  const title = member ? `${member.name} 的模型预算` : "我的模型预算";
  return <section aria-label={title} className="space-y-4 rounded-lg border border-border p-4 sm:p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="font-semibold">{title}</h2><p className="mt-0.5 text-xs text-muted-foreground">{member ? `${member.name} 的小Pai 用量在全工作区累计。` : "小Pai 用量在全工作区累计。"}</p></div>
      <div className="flex flex-wrap items-center gap-2">
        {reading?.can_edit && reading.active_budgets.length > 0 && <Button size="sm" variant="outline" disabled={disabled} onClick={() => setFormOpen(value => !value)}>{formOpen ? "收起调整" : "调整预算"}</Button>}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(async current => { await load(current); })}>刷新</Button>
      </div>
    </div>
    {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    {notice && <p ref={noticeFocus} tabIndex={-1} role="status" className="break-all text-sm">{notice}</p>}
    {busy && <p role="status" className="text-sm text-muted-foreground">正在读取预算…</p>}
    {reading && <div className="space-y-3">
      {reading.development_unlimited && <p role="status" className="text-xs text-muted-foreground">当前为开发期不限额模式，用量仍照常记录。</p>}
      {!reading.active_budgets.length && <p className="text-sm text-muted-foreground">尚未设置活动预算，选一个常用档位即可立即生效。</p>}
      {reading.active_budgets.map(row => <article key={row.id} className="space-y-2 rounded-lg border border-border p-3"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-medium">{row.id === reading.selected_budget_id ? "当前活动预算" : "其他活动预算"} · 第 {row.revision} 版</h3>{reading.can_edit && <Button size="xs" variant="ghost" disabled={disabled} onClick={() => void run(current => prepare("stop", null, current))}>停用预算</Button>}</div><Usage row={row} unlimited={reading.development_unlimited} /></article>)}
      {reading.usage?.available && reading.active_budgets.length > 0 && <UsageDetail usage={reading.usage}/>}
      {!reading.can_edit && <p className="text-xs text-muted-foreground">{member ? "仅管理员可调整该成员预算。" : "如需调整预算额度，请联系工作区管理员。"}</p>}
    </div>}
    {showForm && reading?.can_edit && <form onSubmit={allocate} className="space-y-3 rounded-lg border border-border/80 bg-muted/20 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">{reading.active_budgets.length ? "更换为新预算" : "建立预算"}</h3>
        <div className="flex flex-wrap gap-1.5">
          {BUDGET_PRESETS.map(preset => <Button key={preset.label} type="button" size="xs" variant="outline" disabled={disabled} onClick={() => setForm({ amount: preset.amount, calls: preset.calls, input: preset.input, output: preset.output })}>{preset.label}</Button>)}
        </div>
      </div>
      <fieldset disabled={disabled} className="grid gap-3 sm:grid-cols-2">
        <label htmlFor={`${prefix}-amount`}>费用额度（USD）<input id={`${prefix}-amount`} inputMode="decimal" required autoComplete="off" value={form.amount} onChange={event => setForm({ ...form, amount: event.target.value })} /></label>
        {([{ key: "calls", label: "调用次数额度" }, { key: "input", label: "输入 tokens 额度" }, { key: "output", label: "输出 tokens 额度" }] as const).map(field => <label htmlFor={`${prefix}-${field.key}`} key={field.key}>{field.label}<input id={`${prefix}-${field.key}`} type="number" min={1} max={budgetIntegerMax} step={1} required value={form[field.key]} onChange={event => setForm({ ...form, [field.key]: event.target.value })} /></label>)}
      </fieldset>
      <div className="flex flex-wrap items-center gap-2"><Button size="sm" disabled={disabled} type="submit">保存预算</Button>{reading.active_budgets.length > 0 && <Button size="sm" variant="ghost" type="button" onClick={() => setFormOpen(false)}>取消</Button>}</div>
    </form>}
    {preview && <section ref={focus} tabIndex={-1} aria-label="确认预算变更" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm">
      <h3 className="font-medium">{preview.review.action === "allocate" ? "确认建立新预算" : "确认停用活动预算"}</h3>
      {preview.review.limits && <p>新额度 {dollars(preview.review.limits.limit_micro_usd)} USD · 调用 {preview.review.limits.call_limit} 次 · 输入 {preview.review.limits.input_token_limit} / 输出 {preview.review.limits.output_token_limit} tokens</p>}
      {member && <p>成员：{member.name} · 分配人：你</p>}
      <p>预算配置将保存为第 {preview.review.next_revision} 版，停用{whose} {preview.review.retired_budgets.length} 份活动预算。已有用量和占用保留，进行中的调用继续归原预算结算。</p>
      {!!preview.review.retired_budgets.length && <details><summary className="cursor-pointer">查看受影响预算</summary>{preview.review.retired_budgets.map(row => <p key={row.id} className="break-all">{row.id} · 第 {row.previous_revision} → {row.next_revision} 版</p>)}</details>}
      <div className="flex flex-wrap gap-2"><Button disabled={busy || !reading?.can_edit || !proofClockCurrent("T1", preview.expires_at)} onClick={() => void run(current => save(preview.command, current))}>确认此预算变更</Button><Button variant="outline" disabled={busy} onClick={() => setPreview(null)}>返回修改</Button></div>
    </section>}
    {pending && <section ref={focus} tabIndex={-1} aria-label="恢复原预算请求" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm"><h3 className="font-medium">原预算{pending.payload.action === "allocate" ? "建立" : "停用"}结果待核对</h3><p>重新打开时先查看上一次的结果；还没有结果的话，由你点“再试一次”。核对内容过期则重新核对。</p><Button disabled={busy} onClick={() => void run(async current => {
      const result = await api<{ receipt: BudgetReceipt | null }>("v1/agent-budgets/recover", pending);
      if (result.receipt) { accept(pending, result.receipt, current); await load(current); }
      else { const value = await load(current); if (!value.can_edit) throw new Error("你现在没有预算变更权限，只能查看上一次操作的结果。"); await save(pending, current); }
    })}>核对并重试原预算请求</Button></section>}
    {reading && <details className="space-y-3"><summary className="cursor-pointer text-sm">查看{whose}预算历史</summary><div className="mt-3 space-y-3">{reading.items.map(row => <article key={row.id} className="space-y-2 rounded-lg border border-border p-3 text-sm"><p>{row.active ? "活动" : "已停用"} · {formatMoment(row.created_at)} · 第 {row.revision} 版</p><Usage row={row} /><p className="break-all text-xs text-muted-foreground">预算 {row.id}<br />变更记录编号：{row.receipt_id ?? "尚无管理记录"}</p></article>)}{reading.next_cursor && <Button variant="outline" disabled={busy} onClick={() => void run(async current => { await load(current, reading.next_cursor!); })}>读取更多预算历史</Button>}</div></details>}
    {broken && <Button variant="outline" className="h-auto whitespace-normal" disabled={busy || !reading} onClick={() => { try { localStorage.removeItem(key); setBroken(false); setError(""); } catch { setError("本地恢复记录暂时无法移除。"); } }}>已核对当前预算，移除损坏的恢复记录</Button>}
  </section>;
}

function memberSummary(row: MemberBudgetRow) {
  const budget = row.budget;
  if (!budget) return "未办理预算，小Pai 暂不可用";
  return `已计 ${dollars(budget.spent_micro_usd)} / ${dollars(budget.limit_micro_usd)} USD · 调用 ${budget.calls} / ${budget.call_limit} 次`;
}

// Tenant administrators: pick a member, then configure that member's budget.
export function MemberAgentBudgets({ api, principalId, categoryId }: { api: WorkspaceTransport; principalId: string; categoryId: string }) {
  const [rows, setRows] = useState<MemberBudgetRow[]>([]), [next, setNext] = useState<string | null>(null);
  const [selected, setSelected] = useState<MemberBudgetRow | null>(null), [busy, setBusy] = useState(true), [error, setError] = useState("");
  const [round, setRound] = useState({ count: 0, cursor: undefined as string | undefined });
  function load(cursor?: string) { setBusy(true); setRound(previous => ({ count: previous.count + 1, cursor })); }
  useEffect(() => {
    let live = true;
    const cursor = round.cursor;
    async function open() {
      try {
        const value = await api<MemberBudgetList>(`v1/agent-budgets/members?page_size=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
        if (!live) return;
        setRows(previous => cursor ? [...previous, ...value.items] : value.items); setNext(value.next_cursor); setError("");
      } catch (failure) { if (live) setError((failure as Error).message); }
      finally { if (live) setBusy(false); }
    }
    void open();
    return () => { live = false; };
  }, [api, categoryId, round]);
  const others = rows.filter(row => !row.self);
  return <section aria-label="成员模型预算" className="space-y-4 rounded-lg border border-border p-4 sm:p-5">
    <div className="flex flex-wrap justify-between gap-3"><h2 className="font-semibold">成员模型预算</h2><Button variant="outline" disabled={busy} onClick={() => load()}>刷新成员与用量</Button></div>
    <p className="text-sm text-muted-foreground">成员没有预算时，小Pai 对其第一次提问就会停下。为成员办理或停用预算须确认一次，记录里会写明分配人与成员。</p>
    {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    {busy && !rows.length && <p role="status" className="text-sm">正在读取成员与预算…</p>}
    {!busy && !others.length && !error && <p className="text-sm">当前工作区没有其他在用成员。</p>}
    {!!others.length && <ul className="divide-y divide-border rounded-lg border border-border">{others.map(row => <li key={row.principal_id} className="flex flex-wrap items-center justify-between gap-3 p-3">
      <div className="min-w-0 space-y-1"><p className="font-medium">{row.name}</p><p className={`text-sm ${row.budget ? "text-muted-foreground" : "text-destructive"}`}>{memberSummary(row)}</p></div>
      <Button variant={selected?.principal_id === row.principal_id ? "default" : "outline"} aria-pressed={selected?.principal_id === row.principal_id} onClick={() => setSelected(row)}>{row.budget ? "调整预算" : "办理预算"}</Button>
    </li>)}</ul>}
    {next && <Button variant="outline" disabled={busy} onClick={() => load(next)}>读取更多成员</Button>}
    {selected && <ConnectedAgentBudgets key={selected.principal_id} api={api} principalId={principalId} categoryId={categoryId} member={{ id: selected.principal_id, name: selected.name }} onChanged={() => load()} />}
  </section>;
}
