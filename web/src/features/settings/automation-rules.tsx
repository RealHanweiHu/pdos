"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowClockwise, ArrowRight, Pause, Play, Plus } from "@phosphor-icons/react";
import { readProjectIndex, type ProjectIndexEntry } from "@/lib/portfolio-reads";
import { parseSummaryOptions, selectedSummaryTemplate, summaryGroups, weeklySlotFromIso, weeklySlotSchedule, type SummaryOptions } from "@/lib/personal-summary";
import { PersonalSummarySettings, summaryFormPatch } from "./personal-summary-settings";
import { SummaryRunReader } from "../xiaopai/personal-summary-result";
import { Button } from "@/components/ui/button";
import { STATUS_PUBLISH_TEMPLATE, STATUS_UPDATE_TEMPLATE, parseAutomationPromise, automationTemplatesPath, parseAutomationTemplates, statusUpdateFormPatch, automationDollars, automationForm, automationFormSpec, automationPreviewCurrent, automationRecord, automationRoot, automationStorageKey, automationTaskStates, blankAutomationForm, blankAutomationLocal, newAutomationCommand, parseAutomationDetail, parseAutomationList, parseAutomationSpec, restoreAutomationLocal, runAutomationRequest, type AutomationDetail, type AutomationForm, type AutomationList, type AutomationLocal, type AutomationPending, type AutomationRule, type AutomationServiceGrant, type AutomationSchedule, type AutomationTemplate, type AutomationTriggerKind, type WorkspaceApi } from "@/lib/automation-rules";

type Props = { api: WorkspaceApi; principalId: string; categoryId: string; onOpenRun?: (runId: string, categoryId: string) => void };
const stateNames: Record<AutomationRule["state"], string> = { draft: "草稿", active: "已启用", paused: "已暂停", retired: "已退役" };
const inputClass = "mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm";
const message = (failure: unknown) => failure instanceof Error ? failure.message : "规则办理暂不可用。";
const triggerNames: Record<AutomationTriggerKind, string> = { manual: "本人手动", schedule: "定时", domain_event: "领域事件", relative_milestone: "相对里程碑" };
const taskStateNames: Record<string, string> = { proposed: "待开始", assigned: "待开始", accepted: "待开始", in_progress: "进行中", submitted: "待验收", completed: "已完成" };
function TriggerFields({ form, eventTypes, change }: { form: AutomationForm; eventTypes: string[]; change: (patch: Partial<AutomationForm>) => void }) {
  const textField = (key: keyof AutomationForm, label: string, required = false) => <label className="block text-sm">{label}<input required={required} className={inputClass} value={String(form[key])} onChange={event => change({ [key]: event.target.value })}/></label>;
  return <div className="space-y-3 rounded-lg border border-border p-3"><label className="block text-sm">触发方式<select className={inputClass} value={form.triggerKind} onChange={event => change({ triggerKind: event.target.value as AutomationTriggerKind })}>{Object.entries(triggerNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
    {form.triggerKind === "manual" && <p className="text-sm text-muted-foreground">仅由本人明确点击触发。启用本身不代表已发起手动运行。</p>}
    {form.triggerKind === "schedule" && <div className="space-y-3">{textField("firstAt", "首次计划时点（含时区 ISO）", true)}{textField("timezone", "原始 IANA 时区", true)}{textField("interval", "重复间隔秒数（留空仅一次）")}<p className="text-xs text-muted-foreground">例如 2030-10-18T09:00:00+08:00 与 Asia/Shanghai。按原声明时点办理，不替未知日期补值。</p></div>}
    {form.triggerKind === "domain_event" && <div className="space-y-3"><fieldset className="space-y-2"><legend className="text-sm font-medium">实际领域事件目录</legend>{!eventTypes.length && <p className="text-sm text-muted-foreground">未取得事件目录，不能保存新的事件选择。</p>}{eventTypes.map(type => <label key={type} className="flex items-start gap-2 break-all text-sm"><input type="checkbox" className="mt-1" checked={form.eventTypes.includes(type)} onChange={event => change({ eventTypes: event.target.checked ? [...form.eventTypes, type] : form.eventTypes.filter(value => value !== type) })}/>{type}</label>)}{form.eventTypes.filter(type => !eventTypes.includes(type)).map(type => <p key={type} className="break-all text-sm text-destructive">原固定事件当前不在目录中：{type}</p>)}</fieldset>{textField("eventSubject", "限定事件对象 UUID（可选）")}{textField("mergeWindow", "来源变化合并窗口秒数", true)}</div>}
    {form.triggerKind === "relative_milestone" && <div className="space-y-3"><p className="text-sm text-muted-foreground">须填写实际型号、项目及任务。日期由实际 owner 读取；未知时钟保留缺项，不由前端生成预计日期。</p><label className="block text-sm">里程碑来源<select className={inputClass} value={form.relativeSource} onChange={event => change(event.target.value === "commitment" ? { relativeSource: "commitment", relativeClock: "promised_at" } : { relativeSource: "plan_task", relativeClock: "earliest_start", promisor: "", recipient: "" })}><option value="plan_task">实际计划任务时钟</option><option value="commitment">本人对指定接收者的承诺时钟</option></select></label>{textField("relativeProject", "实际项目 UUID", true)}{textField("relativeTask", "实际任务 UUID", true)}<label className="block text-sm">相对时钟<select className={inputClass} value={form.relativeClock} onChange={event => change({ relativeClock: event.target.value as AutomationForm["relativeClock"] })}>{(form.relativeSource === "commitment" ? [["promised_at", "实际承诺时点"]] : [["earliest_start", "最早开始"], ["earliest_finish", "最早完成"], ["latest_start", "最晚开始"], ["latest_finish", "最晚完成"]]).map(([key, title]) => <option key={key} value={key}>{title}</option>)}</select></label>{form.relativeSource === "commitment" && <>{textField("promisor", "实际承诺人 UUID", true)}{textField("recipient", "该承诺接收者 UUID", true)}</>}{textField("offset", "相对偏移秒数（负数之前，正数之后）", true)}</div>}
    {form.triggerKind !== "manual" && textField("expiry", "触发失效时点（含时区 ISO，可留空）")}
    <details className="space-y-3"><summary className="cursor-pointer text-sm">任务状态条件与级联上限</summary><div className="mt-3 space-y-3">{textField("conditionTask", "条件绑定的实际任务 UUID（可选）")}{(["onlyStates", "stopStates"] as const).map(key => <fieldset key={key} className="space-y-2"><legend className="text-sm font-medium">{key === "onlyStates" ? "只在这些状态受理（未选不增加状态筛选）" : "到达这些状态停止"}</legend><div className="flex flex-wrap gap-3">{automationTaskStates.map(state => <label key={state} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form[key].includes(state)} onChange={event => change({ [key]: event.target.checked ? [...form[key], state] : form[key].filter(value => value !== state) })}/>{taskStateNames[state]}</label>)}</div></fieldset>)}{textField("cascade", "最大因果级联深度", true)}</div></details>
  </div>;
}
const modeNames: Record<AutomationTemplate["mode"], string> = { deterministic: "按规则办理，不调用模型", model: "小Pai 起草，本人一次确认" };
const weekdayNames: [number, string][] = [[1, "每周一"], [2, "每周二"], [3, "每周三"], [4, "每周四"], [5, "每周五"], [6, "每周六"], [0, "每周日"]];
function StatusUpdateCadence({ form, principalId, categoryId, templates, projects, change, readProjects, onError }: { form: AutomationForm; principalId: string; categoryId: string; templates: AutomationTemplate[] | null; projects: ProjectIndexEntry[] | null; change: (patch: Partial<AutomationForm>) => void; readProjects: () => void; onError: (msg: string) => void }) {
  // P57-2 / P65: only the project owner sets a cadence, and the candidate goes to them.
  const owned = projects?.filter(p => p.category.id === categoryId && p.project.owner_id === principalId) ?? null;
  const tz = form.timezone || "Asia/Shanghai";
  const currentSlot = weeklySlotFromIso(form.firstAt, tz);
  function applyWeekly(weekday: number, clock: string, nextZone = tz) {
    try {
      const firstAt = weeklySlotSchedule(weekday, nextZone, clock);
      change({ triggerKind: "schedule", firstAt, timezone: nextZone, interval: String(7 * 86400) });
    } catch (err) {
      onError(err instanceof Error ? err.message : "周期时间无法换算，请检查时区。");
    }
  }
  return <section aria-label="项目周报周期" className="space-y-3 rounded-lg border border-border p-3 text-sm">
    <p className="text-muted-foreground">到每个周期时点，小Pai 按项目当前事实起草项目周报，作为一次确认候选交你发布；不会自动发布，也不改任务、计划或承诺。想到点直接发，请在项目概览里开启“每周自动发周报”。周期时点后 1 个工作日仍未发布，项目显示“项目周报缺失”（按周一至周五估算，未扣节假日与停线）。</p>
    {owned === null ? <Button type="button" size="sm" variant="outline" onClick={readProjects}>读取我负责的项目</Button> : !owned.length ? <p>当前品类没有你负责的项目；项目周报周期只能由项目负责人设定。</p> : <label className="block">项目<select required className={inputClass} value={form.scheduleProject} onChange={event => { const row = owned.find(p => p.project.id === event.target.value); change({ scheduleProject: row?.project.id ?? "", productId: row?.product.id ?? "" }); }}><option value="">请选择你负责的项目</option>{owned.map(p => <option key={p.project.id} value={p.project.id}>{p.project.name}</option>)}</select></label>}
    <div className="grid gap-3 sm:grid-cols-3">
      <label className="block">每周起草日
        <select className={inputClass} aria-label="每周起草日" value={String(currentSlot.weekday)} onChange={event => applyWeekly(Number(event.target.value), currentSlot.clock)}>
          {weekdayNames.map(([day, label]) => <option key={day} value={String(day)}>{label}</option>)}
        </select>
      </label>
      <label className="block">起草时刻
        <input type="time" className={inputClass} aria-label="起草时刻" value={currentSlot.clock} onChange={event => applyWeekly(currentSlot.weekday, event.target.value)}/>
      </label>
      <label className="block">所在时区
        <input className={inputClass} value={form.timezone} onChange={event => change({ timezone: event.target.value })} onBlur={() => applyWeekly(currentSlot.weekday, currentSlot.clock, form.timezone)}/>
      </label>
    </div>
    <p className="text-xs text-muted-foreground">已自动换算下一次触发 ISO 时间并设为每 7 天重复（也可在下方高级定时字段微调首次时点）。</p>
    {templates && <details><summary className="cursor-pointer">本品类同时生效的跟进规则模板</summary><ul className="mt-2 space-y-2">{templates.map(t => <li key={t.key} className="break-words"><span className="font-medium">{t.name}</span> · {modeNames[t.mode]}{t.always_on ? " · 对每个项目默认生效" : ""}<br/><span className="text-muted-foreground">{t.summary}</span></li>)}</ul><p className="mt-2 text-xs text-muted-foreground">不调用模型的模板，结果进项目负责人的“要我决定”；{templates[0]?.basis_label}。</p></details>}
  </section>;
}
/** P290: what enabling this rule authorizes, in the server's own words. */
export function RulePromise({ value }: { value: unknown }) {
  const promise = parseAutomationPromise(value);
  if (!promise) return null;
  const rows = ([["直接办", promise.does], ["先准备，等你点", promise.prepares], ["不会做", promise.never]] as const).filter(([, items]) => items.length);
  return <dl aria-label="启用后它会做什么" className="space-y-2">{rows.map(([label, items]) => <div key={label} className="grid gap-1 sm:grid-cols-[112px_minmax(0,1fr)]"><dt className="text-muted-foreground">{label}</dt><dd>{items.map(item => <p key={item} className="break-words">{item}</p>)}</dd></div>)}</dl>;
}
/** P290 item 6: an ordinary schedule or event rule may work inside one project only. */
function RuleProject({ form, categoryId, projects, change, readProjects }: { form: AutomationForm; categoryId: string; projects: ProjectIndexEntry[] | null; change: (patch: Partial<AutomationForm>) => void; readProjects: () => void }) {
  const here = projects?.filter(p => p.category.id === categoryId) ?? null;
  if (!here) return <div className="space-y-1 text-sm"><p>只在一个项目里运行（可选）{form.scheduleProject && <span className="text-muted-foreground">：已选定一个项目</span>}</p><Button type="button" size="sm" variant="outline" onClick={readProjects}>选择项目</Button></div>;
  return <label className="block text-sm">只在一个项目里运行（可选）<select className={inputClass} value={form.scheduleProject} onChange={event => { const row = here.find(p => p.project.id === event.target.value); change({ scheduleProject: row?.project.id ?? "", productId: row?.product.id ?? "" }); }}><option value="">整个品类</option>{here.map(p => <option key={p.project.id} value={p.project.id}>{p.project.name}</option>)}{form.scheduleProject && !here.some(p => p.project.id === form.scheduleProject) && <option value={form.scheduleProject}>原项目（当前读不到）</option>}</select></label>;
}
function serviceGrant(value: AutomationServiceGrant | null) {
  if (!value) return <p className="text-sm text-muted-foreground">未读取到实际服务授权记录，不按已授予自动服务权限显示。</p>;
  const labels = { active: "活动", paused: "已暂停", superseded: "已被续版替代", expired: "已到期", stopped: "已停止" };
  return <section aria-label="实际服务授权" className="space-y-2 rounded-lg border border-border p-3 text-sm"><h4 className="font-medium">实际服务授权 · {labels[value.state]}</h4><p className="break-all">服务执行身份 {value.service_principal_id}<br/>委托人 {value.delegator_id}<br/>版本 {value.version_id}<br/>授权记录 {value.id} · 记录 {value.receipt_id}<br/>到期 {value.expires_at ?? "原授权未另设截止"}</p><p className="text-muted-foreground">委托人不是后台执行身份；范围、用途和预算受绑定的固定规则版本及当前服务授权约束。</p></section>;
}

export function ConnectedAutomationRules(props: Props) {
  const [binding, setBinding] = useState({ api: props.api, revision: 0 });
  if (binding.api !== props.api) { setBinding({ api: props.api, revision: binding.revision + 1 }); return null; }
  if (!props.categoryId) return <section aria-label="自动化规则" className="space-y-2 rounded-lg border border-border p-4"><h2 className="font-semibold">自动化规则</h2><p className="text-sm text-muted-foreground">请先选择一个可读品类，再读取或办理本人规则。</p></section>;
  return <ScopedAutomationRules key={`${binding.revision}:${props.principalId}:${props.categoryId}`} {...props}/>;
}

function ScopedAutomationRules({ api, principalId, categoryId, onOpenRun }: Props) {
  const scope = { principalId, categoryId }, key = automationStorageKey(scope);
  const [local, setLocal] = useState<AutomationLocal>(() => blankAutomationLocal(scope));
  const currentLocal = useRef(local), epoch = useRef(0), locked = useRef(false);
  const [reading, setReading] = useState<AutomationList | null>(null), [detail, setDetail] = useState<AutomationDetail | null>(null);
  const [busy, setBusy] = useState(true), [broken, setBroken] = useState(false), [denied, setDenied] = useState(false);
  const [projects, setProjects] = useState<ProjectIndexEntry[] | null>(null);
  const [summaryOptions, setSummaryOptions] = useState<SummaryOptions | null>(null);
  const [templates, setTemplates] = useState<AutomationTemplate[] | null>(null);
  const [error, setError] = useState(""), [notice, setNotice] = useState(""), [rejected, setRejected] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  function remember(value: AutomationLocal) { localStorage.setItem(key, JSON.stringify(value)); currentLocal.current = value; setLocal(value); }
  function rememberEvent(value: AutomationLocal) { try { remember(value); return true; } catch { setError("本机恢复记录保存失败；尚未发送新请求，请恢复本机存储后重试。"); return false; } }
  async function read(stamp: number, selected = currentLocal.current.selectedRuleId) {
    const value = parseAutomationList(await api<unknown>(automationRoot(scope)));
    if (epoch.current !== stamp) return;
    setReading(value); setDenied(false);
    let next: AutomationDetail | null = null;
    if (selected) { next = parseAutomationDetail(await api<unknown>(`${automationRoot(scope)}/${selected}`), selected); if (epoch.current !== stamp) return; setDetail(next); }
    return { listing: value, detail: next };
  }
  function failure(value: unknown, stamp: number) {
    if (epoch.current !== stamp) return;
    const status = (value as { status?: number })?.status;
    if (status === 401 || status === 403) {
      let removed = true; try { localStorage.removeItem(key); } catch { removed = false; }
      const empty = blankAutomationLocal(scope); currentLocal.current = empty; setLocal(empty); setReading(null); setDetail(null); setProjects(null); setSummaryOptions(null); setNotice(""); setDenied(true); setBroken(!removed);
      setError(`${message(value)}。已清除页面私有规则材料${removed ? "及本机恢复记录" : "；本机恢复记录无法移除，请先恢复存储"}。`);
    } else { setError(message(value)); setRejected(status !== undefined && status >= 400 && status < 500 && status !== 408 && status !== 429); }
  }
  useEffect(() => {
    const stamp = ++epoch.current; locked.current = true;
    void Promise.resolve().then(async () => {
      if (epoch.current !== stamp) return;
      try { const raw = localStorage.getItem(key); if (raw) { const restored = restoreAutomationLocal(JSON.parse(raw), { principalId, categoryId }); if (!restored) throw new Error("本机原规则请求无法核对；暂不办理新请求，请保留记录并核对。"); if (epoch.current !== stamp) return; currentLocal.current = restored; setLocal(restored); } }
      catch (value) { if (epoch.current === stamp) { setBroken(true); setError(message(value)); } }
      try { await read(stamp); } catch (value) { failure(value, stamp); }
      finally { if (epoch.current === stamp) { locked.current = false; setBusy(false); } }
    });
    return () => { epoch.current = stamp + 1; locked.current = false; };
    // The wrapper owns a fresh component for every API/person/category binding.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, principalId, categoryId]);
  async function perform(action: (stamp: number) => Promise<void>) {
    if (locked.current) return;
    const stamp = epoch.current; locked.current = true; setBusy(true); setError(""); setRejected(false);
    try { await action(stamp); } catch (value) { failure(value, stamp); }
    finally { if (epoch.current === stamp) { locked.current = false; setBusy(false); } }
  }
  async function summaryDefaults(stamp: number) {
    const productId = currentLocal.current.form.productId || null;
    const query = new URLSearchParams({ category_id: categoryId });
    if (productId) query.set("product_id", productId);
    const options = parseSummaryOptions(await api<unknown>(`v1/personal/inbox/summary-options?${query}`), principalId, categoryId, productId);
    if (stamp === epoch.current && (currentLocal.current.form.productId || null) === productId) { setSummaryOptions(options); return options; }
    return null;
  }
  async function readProjects(stamp: number) {
    setProjects(null);
    const value = await readProjectIndex(api);
    if (stamp !== epoch.current) return;
    setProjects(value.projects);
    if (value.readErrors.length) setError(value.readErrors.map(e => e.message).join(" "));
  }
  function chooseWork(kind: string) {
    if (kind === "status_update") {
      // D75/P65: prefill from the fixed server template; activation is still one confirmation.
      void perform(async stamp => {
        const catalog = parseAutomationTemplates(await api<unknown>(automationTemplatesPath(scope)));
        if (stamp !== epoch.current || !reading) return;
        setTemplates(catalog);
        formChange({ ...statusUpdateFormPatch(catalog.find(t => t.key === STATUS_UPDATE_TEMPLATE)!, reading.skills), scheduleProject: "", productId: "" });
        await readProjects(stamp);
      });
      return;
    }
    if (kind !== "summary") { formChange({ personalSummary: null, calendar: "", template: "", scheduleProject: "" }); return; }
    void perform(async stamp => {
      const options = await summaryDefaults(stamp);
      if (stamp === epoch.current && options) formChange({ ...summaryFormPatch(categoryId, options), template: "", scheduleProject: "" });
    });
  }
  async function send(pending: AutomationPending, stamp: number) {
    const result = await runAutomationRequest(api, pending, scope, () => stamp === epoch.current);
    if (!result || stamp !== epoch.current) return;
    if (result.kind === "preview") { remember({ ...currentLocal.current, pending: { kind: "command", stage: "confirm", command: result.preview.command, preview: result.preview } }); return; }
    const next = { ...currentLocal.current, selectedRuleId: result.ruleId, editRuleId: pending.kind === "command" && pending.command.operation === "ai.automation.draft.save" ? result.ruleId : currentLocal.current.editRuleId, pending: null };
    try { remember(next); } catch { currentLocal.current = next; setLocal(next); setError("已保存。浏览器里暂存的操作记录还没清掉；重新打开时只查看结果，不会自动重发。"); }
    setNotice(result.kind === "saved" ? `规则已保存 · 记录 ${result.receiptId}` : `手动运行已受理 · ${result.runId}。受理不表示模型已经执行或工作已经完成。`);
    setReading(null); setDetail(null);
    try {
      const refreshed = await read(stamp, result.ruleId);
      if (stamp === epoch.current && refreshed?.detail?.rule.draft && pending.kind === "command" && pending.command.operation === "ai.automation.draft.save" && "spec" in pending.command.payload && pending.command.payload.spec.personal_summary) {
        const rule = refreshed.detail.rule;
        const previewRequest: AutomationPending = { kind: "command", stage: "preview", command: newAutomationCommand(scope, refreshed.listing.category_revision, "ai.automation.activate", { rule_id: rule.id, expected_rule_revision: rule.revision, version_id: rule.draft!.id }) };
        if (rememberEvent({ ...currentLocal.current, pending: previewRequest })) await send(previewRequest, stamp);
      }
    } catch (value) { if ([401, 403].includes(Number((value as { status?: number })?.status))) failure(value, stamp); else if (stamp === epoch.current) setError(`已取得办理结果；当前列表或预览读取失败：${message(value)}`); }
  }
  function start(pending: AutomationPending) { if (broken || denied || currentLocal.current.pending || locked.current) return; if (!rememberEvent({ ...currentLocal.current, pending })) return; setNotice(""); void perform(stamp => send(pending, stamp)); }
  function formChange(patch: Partial<AutomationForm>) { rememberEvent({ ...currentLocal.current, form: { ...currentLocal.current.form, ...patch } }); }
  function choose(ruleId: string) {
    if (!rememberEvent({ ...currentLocal.current, selectedRuleId: ruleId })) return;
    setDetail(null); void perform(async stamp => { const value = parseAutomationDetail(await api<unknown>(`${automationRoot(scope)}/${ruleId}`), ruleId); if (stamp === epoch.current) setDetail(value); });
  }
  function edit(rule?: AutomationRule) {
    const spec = rule?.draft?.spec ?? rule?.published?.spec;
    setEditorOpen(true);
    rememberEvent({ ...currentLocal.current, editRuleId: rule?.id ?? null, form: spec ? automationForm(spec) : blankAutomationForm() });
  }
  function saveDraft(event: FormEvent) {
    event.preventDefault(); if (!reading) return;
    try { const target = local.editRuleId ? reading.rules.find(row => row.id === local.editRuleId) : null; if (local.editRuleId && !target) throw new Error("原规则当前不可见，请重新读取。"); const command = newAutomationCommand(scope, reading.category_revision, "ai.automation.draft.save", { rule_id: target?.id ?? null, expected_rule_revision: target?.revision ?? 0, spec: automationFormSpec(local.form, reading), restored_from: null }); start({ kind: "command", stage: "execute", command }); }
    catch (value) { setError(message(value)); }
  }
  function prepare(operation: "ai.automation.activate" | "ai.automation.pause") {
    if (!reading || !detail) return;
    const version = operation === "ai.automation.pause" ? detail.rule.published : detail.rule.draft ?? detail.rule.published;
    if (!version) return;
    try { start({ kind: "command", stage: "preview", command: newAutomationCommand(scope, reading.category_revision, operation, { rule_id: detail.rule.id, expected_rule_revision: detail.rule.revision, version_id: version.id }) }); }
    catch (value) { setError(message(value)); }
  }
  function confirm() {
    const pending = currentLocal.current.pending;
    if (!pending || pending.kind !== "command" || pending.stage !== "confirm" || !pending.preview || !automationPreviewCurrent(pending.preview)) return;
    const request: AutomationPending = { kind: "command", stage: "execute", command: pending.command };
    if (rememberEvent({ ...currentLocal.current, pending: request })) void perform(stamp => send(request, stamp));
  }
  const frozen = busy || broken || denied || !!local.pending, selected = detail?.rule;
  const pending = local.pending, preview = pending?.kind === "command" && pending.stage === "confirm" ? pending.preview : null;
  const summaryPreview = (() => { if (!preview || !automationRecord(preview.review.after)) return null; try { const spec = parseAutomationSpec(preview.review.after.spec); return spec.personal_summary ? spec : null; } catch { return null; } })();
  const summaryChoice = summaryPreview?.personal_summary;
  const summarySchedulePreview = summaryPreview?.trigger_kind === "schedule" ? summaryPreview.trigger_config as AutomationSchedule : null;
  const previewTemplate = summaryChoice ? summaryOptions?.templates.find(t => t.id === selectedSummaryTemplate(summaryChoice, summaryOptions.templates)) : null;
  return <section aria-label="自动化规则" className="min-w-0 space-y-4 rounded-lg border border-border p-4 sm:p-5">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div><h2 className="font-semibold">自动化规则</h2><p className="mt-1 text-xs text-muted-foreground">按定时、事件或里程碑自动生成摘要、周报草稿或执行巡检。</p></div>
      <div className="flex flex-wrap items-center gap-2">
        {reading && <Button size="sm" variant={reading.rules.length ? "outline" : "default"} disabled={frozen} onClick={() => edit()}><Plus aria-hidden="true"/>新建规则草稿</Button>}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void perform(async stamp => { setReading(null); setDetail(null); await read(stamp); })}><ArrowClockwise aria-hidden="true"/>刷新规则</Button>
      </div>
    </header>
    <details className="text-xs text-muted-foreground"><summary className="cursor-pointer hover:text-foreground">规则与边界说明</summary><p className="mt-1.5">支持本人手动、定时、领域事件和相对里程碑。启用规则时你确认一次，之后由小Pai 按这次确认执行，不冒用你的登录；模型调用按你的预算与权限核对。规则可以直接办理少数能撤回的事（登记外部等待、存备忘、承接或开工分给你的任务），其他要改动的事放进你的“要我决定”等你确认；须具名签核的事和对外发送不会做。暂停或改了规则后，之前已开始的运行不再直接写入。由另一条规则引发、或读过外部内容的运行也不直接写入。</p></details>
    {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}{notice && <p role="status" className="break-all text-sm">{notice}</p>}
    {busy && <p role="status" className="text-sm text-muted-foreground">正在读取规则…</p>}
    {!reading && !busy && <p className="text-sm text-muted-foreground">规则列表尚未取得，请刷新重试。</p>}
    {reading && <div className="space-y-3">{!reading.rules.length && <p className="text-sm text-muted-foreground">当前可读范围内尚无本人规则。</p>}<div className="grid gap-3 sm:grid-cols-2">{reading.rules.map(rule => <article className="min-w-0 space-y-2 rounded-lg border border-border p-3 text-sm" key={rule.id}><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="break-words font-medium">{rule.name}</h3><span className="text-xs text-muted-foreground">{stateNames[rule.state]} · v{rule.revision}</span></div><p className="text-xs text-muted-foreground">已运行 {rule.admitted_count} 次{rule.last_admitted_at ? ` · 最近 ${rule.last_admitted_at}` : ""}</p><Button size="sm" variant="outline" disabled={frozen} onClick={() => choose(rule.id)}>读取规则与运行历史</Button></article>)}</div></div>}
    {selected && detail && <section aria-label="所选固定规则" className="space-y-3 rounded-lg border border-border p-3 text-sm"><h3 className="break-words font-medium">{selected.name} · {stateNames[selected.state]}</h3><p>触发方式：{selected.draft || selected.published ? triggerNames[(selected.draft ?? selected.published)!.spec.trigger_kind] : "固定设置尚未取得"}</p>{serviceGrant(selected.service_grant)}{selected.draft && <p className="break-all">草稿范围：{selected.draft.spec.product_id ? `固定型号 ${selected.draft.spec.product_id}` : `当前品类 ${categoryId}`}</p>}{selected.published && <p className="break-all">已发布范围：{selected.published.spec.product_id ? `固定型号 ${selected.published.spec.product_id}` : `当前品类 ${categoryId}`}</p>}<p>草稿 {selected.draft ? `v${selected.draft.revision} · ${selected.draft.id}` : "尚无"}<br/>已发布 {selected.published ? `v${selected.published.revision} · ${selected.published.id}` : "尚无"}</p><div className="flex flex-wrap gap-2">{(selected.draft ?? selected.published)?.spec.template === STATUS_PUBLISH_TEMPLATE ? <p className="w-full text-muted-foreground">发布日和时间在该项目的概览里修改。</p> : <Button size="sm" variant="outline" disabled={frozen || selected.state === "retired"} onClick={() => edit(selected)}>编辑新草稿</Button>}{selected.state !== "retired" && (selected.draft || selected.state === "paused") && <Button size="sm" disabled={frozen} onClick={() => prepare("ai.automation.activate")}><Play aria-hidden="true"/>{selected.draft ? "预览启用固定草稿" : "预览恢复本规则"}</Button>}{selected.state === "active" && selected.published && <><Button size="sm" variant="outline" disabled={frozen} onClick={() => prepare("ai.automation.pause")}><Pause aria-hidden="true"/>预览暂停新运行</Button>{selected.published.spec.trigger_kind === "manual" && <Button size="sm" disabled={frozen} onClick={() => start({ kind: "trigger", ruleId: selected.id, body: { expected_rule_revision: selected.revision, version_id: selected.published!.id, idempotency_key: crypto.randomUUID() } })}>本人手动触发（可能产生模型费用）</Button>}</>}</div>{selected.published && <details><summary>读取已发布的目标、服务范围和预算声明</summary><pre className="mt-2 max-w-full overflow-auto whitespace-pre-wrap break-all rounded-lg bg-muted/40 p-3 text-xs">{JSON.stringify(selected.published.spec, null, 2)}</pre><p className="mt-2 text-muted-foreground">这是固定规则声明；不代表当前运行已经取得资格或额度。</p></details>}<details><summary>规则版本与办理记录</summary><ul className="mt-2 space-y-2">{detail.history.map(row => <li className="break-all" key={row.id}>{row.action} · v{row.revision} · 办理人 {row.actor_id}<br/>{row.created_at} · 记录 {row.receipt_id}</li>)}</ul></details><h4 className="font-medium">触发来源与抑制原因</h4>{!detail.triggers.length && <p>尚无实际触发记录。</p>}{detail.triggers.map(trigger => <article key={trigger.id} className="space-y-2 rounded-lg border border-border p-2"><p className="break-all">{triggerNames[trigger.kind]} · {trigger.decision === "suppressed" ? "已抑制，未创建新运行" : trigger.decision === "admitted" ? "已受理" : "等待受理"}<br/>版本 {trigger.version_id}<br/>记录时点 {trigger.created_at} · 受理时点 {trigger.admitted_at ?? "尚无"}</p>{trigger.error_code && <p className="break-all">实际原因：{trigger.error_code}</p>}<details><summary>实际触发来源</summary><pre className="max-w-full whitespace-pre-wrap break-all text-xs">{JSON.stringify(trigger.source, null, 2)}</pre></details>{trigger.run_id && <p className="break-all">原运行 {trigger.run_id}</p>}</article>)}<h4 className="font-medium">实际运行历史</h4>{!detail.runs.length && <p>尚无已受理的运行记录。</p>}{detail.runs.map(run => <article key={run.id} className="space-y-2 rounded-lg border border-border p-2"><p className="break-all">{run.state} · {run.created_at}<br/>固定规则版本 {run.version_id}<br/>原运行 {run.run_id}</p>{(selected.draft ?? selected.published)?.spec.personal_summary && ["completed", "partial"].includes(run.state) && <SummaryRunReader key={`${principalId}:${categoryId}:${run.run_id}`} api={api} principalId={principalId} categoryId={categoryId} runId={run.run_id}/>} {onOpenRun && <Button size="sm" variant="outline" onClick={() => onOpenRun(run.run_id, categoryId)}>打开原运行并接续<ArrowRight aria-hidden="true"/></Button>}</article>)}</section>}
    {reading && !denied && <details className="rounded-lg border border-border p-3" open={editorOpen || !!local.editRuleId} onToggle={event => setEditorOpen(event.currentTarget.open)}><summary className="cursor-pointer text-sm font-medium">{local.editRuleId ? "保存此规则的新草稿" : "新建或编辑规则草稿"}</summary><form onSubmit={saveDraft} className="mt-3 space-y-3"><fieldset disabled={frozen} className="space-y-3"><label className="block text-sm">规则工作<select className={inputClass} value={local.form.personalSummary ? "summary" : local.form.template === STATUS_UPDATE_TEMPLATE ? "status_update" : "model"} onChange={event => chooseWork(event.target.value)}><option value="model">自定义自动化工作</option><option value="summary">本人结构摘要（不调用模型）</option><option value="status_update">项目周报起草（小Pai 起草，本人确认发布）</option></select></label>{local.form.template === STATUS_UPDATE_TEMPLATE && <StatusUpdateCadence form={local.form} principalId={principalId} categoryId={categoryId} templates={templates} projects={projects} change={formChange} readProjects={() => void perform(readProjects)} onError={setError}/>}{local.form.personalSummary ? <PersonalSummarySettings api={api} principalId={principalId} form={local.form} change={formChange} options={summaryOptions && summaryOptions.product_id === (local.form.productId || null) ? summaryOptions : null} readOptions={() => void perform(async stamp => { await summaryDefaults(stamp); })} projects={projects?.filter(p => p.category.id === categoryId && (!local.form.productId || p.product.id === local.form.productId)) ?? null} readProjects={() => void perform(readProjects)} error={error} onError={setError}/>
 : <><TriggerFields form={local.form} eventTypes={reading.event_types} change={formChange}/>{!local.form.template && ["schedule", "domain_event"].includes(local.form.triggerKind) && <RuleProject form={local.form} categoryId={categoryId} projects={projects} change={formChange} readProjects={() => void perform(readProjects)}/>}</>}{([{ key: "name", label: "规则名称" }, { key: "goal", label: "工作目标" }, { key: "purpose", label: "用途" }, { key: "stop", label: "停止条件" }] as const).filter(row => !local.form.personalSummary || !["goal", "stop"].includes(row.key)).map(row => <label className="block text-sm" key={row.key}>{row.label}{row.key === "goal" || row.key === "stop" ? <textarea required rows={2} className={inputClass} value={local.form[row.key]} onChange={event => formChange({ [row.key]: event.target.value })}/> : <input required className={inputClass} value={local.form[row.key]} onChange={event => formChange({ [row.key]: event.target.value })}/>}</label>)}<details><summary className="cursor-pointer text-xs text-muted-foreground">高级范围、技能与预算设置</summary><div className="mt-3 space-y-3">{!local.editRuleId && !local.form.personalSummary && <label className="block text-sm">指定型号 ID（可选，相对里程碑必填）<input className={inputClass} value={local.form.productId} onChange={event => formChange({ productId: event.target.value })}/></label>}<label className="block text-sm">规则固定范围<input readOnly className={inputClass} value={local.form.productId ? `固定型号 ${local.form.productId}` : `当前品类 ${categoryId}`}/></label>{local.form.personalSummary && !local.form.calendar && <TriggerFields form={local.form} eventTypes={reading.event_types} change={formChange}/>}{local.form.personalSummary && local.form.budgetId && <><p className="text-sm text-muted-foreground">保留这条已保存规则的原技能和预算声明；未经本人改选不会替换。</p><Button type="button" size="sm" variant="outline" onClick={() => formChange({ skills: [], budgetId: "", amount: "0", input: "0", output: "0", calls: "0", tokens: "1" })}>改为不用模型预算的规则摘要</Button></>}{(!local.form.personalSummary || !!local.form.budgetId) && <><fieldset className="space-y-2"><legend className="text-sm font-medium">使用的技能</legend>{!reading.skills.length && <p className="text-sm text-muted-foreground">未取得可选技能，不能准备此规则。</p>}{reading.skills.map(skill => <label className="flex items-start gap-2 break-words text-sm" key={skill.key}><input type="checkbox" className="mt-1" checked={local.form.skills.includes(skill.key)} onChange={event => formChange({ skills: event.target.checked ? [...local.form.skills, skill.key] : local.form.skills.filter(value => value !== skill.key) })}/><span>{skill.name}</span></label>)}</fieldset><label className="block text-sm">本人实际预算<select required className={inputClass} value={local.form.budgetId} onChange={event => { const budget = reading.budgets.find(row => row.id === event.target.value); formChange({ budgetId: event.target.value, ...(budget ? { amount: automationDollars(budget.limit_micro_usd), input: String(budget.input_token_limit), output: String(budget.output_token_limit), calls: String(budget.call_limit) } : {}) }); }}><option value="">请选择实际预算</option>{reading.budgets.map(budget => <option key={budget.id} value={budget.id}>{budget.id} · {automationDollars(budget.limit_micro_usd)} USD</option>)}</select></label><details><summary className="cursor-pointer text-xs text-muted-foreground">费用与运行上限</summary><div className="mt-3 grid gap-3 sm:grid-cols-2">{([{ key: "amount", label: "本规则费用上限（USD）", step: "0.000001", min: 0 }, { key: "input", label: "输入 token 上限", min: 1 }, { key: "output", label: "输出 token 上限", min: 1 }, { key: "calls", label: "模型调用次数上限", min: 1 }, { key: "tokens", label: "单次工作 token 上限", min: 1 }, { key: "cooldown", label: "两次受理冷却秒数", min: 0 }, { key: "maxRuns", label: "最多受理运行数", min: 1 }] as const).map(row => <label className="block text-sm" key={row.key}>{row.label}<input required type="number" min={row.min} step={"step" in row ? row.step : 1} className={inputClass} value={local.form[row.key]} onChange={event => formChange({ [row.key]: event.target.value })}/></label>)}</div></details></>}{local.form.personalSummary && !local.form.budgetId && <><p className="text-xs text-muted-foreground">规则摘要不调用模型，不消耗模型预算。</p><label className="block text-sm">两次受理冷却秒数<input type="number" min={0} required className={inputClass} value={local.form.cooldown} onChange={event => formChange({ cooldown: event.target.value })}/></label></>}</div></details></fieldset><Button size="sm" type="submit" disabled={frozen || !local.form.personalSummary && (!reading.skills.length || !reading.budgets.length)}>{local.form.personalSummary ? "预览摘要订阅" : local.form.triggerKind === "manual" ? "保存手动规则草稿" : "保存自动触发规则草稿"}</Button></form></details>}
    {preview && <section aria-label="确认规则状态变更" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm"><h3 className="font-medium">{preview.command.operation === "ai.automation.pause" ? "确认暂停新运行" : "确认启用固定规则版本"}</h3><p>规则 {(preview.command.payload as { rule_id: string }).rule_id} · 版本 {(preview.command.payload as { version_id: string }).version_id}</p>{summaryPreview && summaryChoice ? <section aria-label="摘要订阅预览" className="space-y-2"><p>摘要模板：{previewTemplate?.title ?? "本人自选分组与类型"}</p><p>订阅分组：{summaryChoice.groups.map(g => summaryGroups[g]).join("、") || "未选分组"}</p><p>投递位置：{summaryChoice.dingtalk_binding_id ? "站内及本人已验证钉钉单聊" : "仅站内摘要"}</p><p>已选择 {summaryChoice.followed_project_ids.length} 个本人关注项目；每次按本人当前权限核对。</p><p>频率：{summarySchedulePreview ? summarySchedulePreview.calendar === "weekly_monday" ? "每周一" : summarySchedulePreview.calendar === "weekdays" ? "每个工作日" : "保留原自定义定时" : "保留原自定义触发"}</p>{summarySchedulePreview && <p className="break-words">首次时点：{String(summarySchedulePreview.first_at)} · 时区：{String(summarySchedulePreview.original_timezone)}</p>}<p>每次最多 {summaryChoice.max_items} 条，最多生成 {summaryPreview.max_runs} 次。</p>{summaryPreview.validation_budget_id === null && <p>规则摘要不调用模型，不使用模型预算。</p>}<details><summary className="cursor-pointer">固定声明与原服务授权明细</summary><pre className="mt-2 max-w-full overflow-auto whitespace-pre-wrap break-all bg-muted/40 p-2 text-xs">{JSON.stringify(preview.review, null, 2)}</pre></details></section> : <>{preview.command.operation === "ai.automation.activate" && <RulePromise value={preview.review.promise}/>}<details><summary className="cursor-pointer text-muted-foreground">规则明细</summary><pre className="mt-2 max-w-full overflow-auto whitespace-pre-wrap break-all bg-muted/40 p-2 text-xs">{JSON.stringify(preview.review, null, 2)}</pre></details></>}<p>{preview.command.operation === "ai.automation.pause" ? "暂停只停止新运行；已受理工作的状态继续由原运行办理。" : automationRecord(preview.review.after) && automationRecord(preview.review.after.spec) && preview.review.after.spec.trigger_kind !== "manual" ? preview.review.after.spec.personal_summary ? "本人确认启用此固定摘要选择与频率。只按本人权限生成结构条目，不调用模型；暂停可停止新受理。" : preview.review.after.spec.template === STATUS_PUBLISH_TEMPLATE ? "确认后每周到点自动发布，不调用模型，不花预算；发出后可以撤回，随时可以暂停。" : "确认后到达触发条件就会自动运行，可能产生模型费用；随时可以暂停。" : "启用后仍需本人明确手动触发；本次确认不会发起模型调用。"}</p>{automationRecord(preview.review.service_authorization) && <section aria-label="本次固定服务授权" className="space-y-2"><h4 className="font-medium">本次实际服务授权</h4>{summaryPreview ? <p className="break-all">服务执行身份 {String(preview.review.service_authorization.service_principal_id)}<br/>委托人 {String(preview.review.service_authorization.delegator_id)}</p> : <pre className="max-w-full whitespace-pre-wrap break-all bg-muted/40 p-2 text-xs">{JSON.stringify(preview.review.service_authorization, null, 2)}</pre>}<p>授权由服务器准备并随本次确认绑定，不从表单选择或提交执行身份。</p></section>}<Button disabled={busy || !automationPreviewCurrent(preview)} onClick={confirm}>确认此次规则状态变更</Button>{!automationPreviewCurrent(preview) && <p>本次确认已过期，请返回重新预览。</p>}</section>}
    {pending && !preview && <section aria-label="原规则请求恢复" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm"><p>{pending.kind === "trigger" ? "原手动触发受理结果待核对" : pending.stage === "preview" ? "原状态变更预览待核对" : "原规则保存结果待核对"}。刷新和重新打开只读取，不会自动再次提交。</p><Button variant="outline" disabled={busy || broken || denied} onClick={() => void perform(stamp => send(pending, stamp))}>{pending.kind === "trigger" ? "再试一次" : pending.stage === "preview" ? "重试原状态预览" : "核对并重试原保存请求"}</Button></section>}
    {pending && (preview || pending.kind === "command" && pending.stage === "preview" || rejected) && <Button size="sm" variant="outline" disabled={busy} onClick={() => { if (rememberEvent({ ...currentLocal.current, pending: null })) { setError(""); setRejected(false); } }}>{rejected ? "放弃已明确拒绝的本机请求，返回修改" : "取消本次预览，返回修改"}</Button>}
    {broken && <p className="text-sm text-destructive">本机恢复记录未能安全读取或保存。请恢复本机存储后重新打开；当前不发起新请求。</p>}
  </section>;
}
