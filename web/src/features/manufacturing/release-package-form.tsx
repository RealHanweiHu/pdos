"use client";

import { useEffect, useState } from "react";
import { SourceLinePicker, SourcedTextList, type SourcedText } from "@/components/ui/source-line-picker";
import { mpRecord, mpRevision, mpUuid } from "@/features/manufacturing/preparation/manufacturing-preparation-contract";
import { validQualitySource, type QualitySource } from "@/lib/build-quality-loop-view";
import type { ConfigurationList } from "@/lib/build-preparation-view";
import type { DefinitionList, DefinitionSource } from "@/lib/product-view";
import type { ReleaseHeader } from "@/lib/releases";

/**
 * D850 M-4: a release package filled in field by field. Every choice is an actual saved record
 * of this product; the draft it writes is the same payload the server checks, so nothing here
 * decides what is allowed.
 */
type Api = <T>(path: string, body?: unknown) => Promise<T>;
type Ref = { id: string; revision: number };
type Option = Ref & { label: string };
type Residual = Option & { kind: "issue" | "change" };
type Choices = { definitions: Option[]; engineering: (Option & { definitionId: string })[]; processes: (Option & { engineeringId: string })[]; publications: Option[]; pilots: Option[]; exceptions: Option[]; testRuns: Option[] | null; residuals: Residual[] | null };

const ref = (value: unknown): value is Ref & Record<string, unknown> => mpRecord(value) && mpUuid(value.id) && mpRevision(value.revision);
const key = (value: unknown) => ref(value) ? `${value.id}:${value.revision}` : "";
const pickRef = (options: Option[], value: string): Ref | null => { const found = options.find(option => key(option) === value); return found ? { id: found.id, revision: found.revision } : null; };
const refs = (value: unknown): Ref[] => Array.isArray(value) ? value.filter(ref) : [];
export const sourcedRows = (value: unknown): SourcedText[] => Array.isArray(value) ? value.filter(mpRecord).map(row => ({ text: typeof row.text === "string" ? row.text : "", sources: Array.isArray(row.sources) ? row.sources.filter(validQualitySource) : [] })) : [];
export const qualitySources = (value: unknown): QualitySource[] => Array.isArray(value) ? value.filter(validQualitySource) : [];
const filled = (value: unknown) => typeof value === "string" && !!value.trim();
const completeRows = (value: unknown) => sourcedRows(value).every(row => row.text.trim() && row.sources.length);
/** What a form still lacks, in the reader's words; empty when the server can check it. */
export function formGaps(checks: [ok: boolean, missing: string][]): string[] { return checks.filter(([ok]) => !ok).map(([, missing]) => missing); }
export function Gaps({ items }: { items: string[] }) { return items.length ? <p role="status" className="text-sm text-muted-foreground">还差：{items.join("、")}</p> : null; }
export function packageGaps(draft: Record<string, unknown>) {
  const subject = mpRecord(draft.subject_config) ? draft.subject_config : {}, range = mpRecord(draft.release_scope) ? draft.release_scope : {};
  return formGaps([[filled(draft.purpose), "用途"], [ref(subject.definition), "产品定义"], [ref(subject.engineering_configuration), "工程配置"], [ref(subject.manufacturing_configuration), "制造配置"],
    [range.quantity == null || filled(range.unit), "数量的单位"], [completeRows(draft.limits), "每条限制的内容和原文"], [qualitySources(draft.sources).length > 0, "依据原文"], [filled(draft.reason), "理由"]]);
}

async function readChoices(api: Api, productId: string, projectId: string): Promise<Choices> {
  const settled = await Promise.allSettled([
    api<DefinitionList>(`v1/products/${productId}/definitions`),
    api<ConfigurationList>(`v1/products/${productId}/configurations`),
    api<unknown>(`v1/products/${productId}/manufacturing-publications?project_id=${projectId}`),
    api<unknown>(`v1/products/${productId}/pilots?project_id=${projectId}`),
    api<unknown>(`v1/products/${productId}/release-exceptions?project_id=${projectId}`),
    api<unknown>(`v1/products/${productId}/release-choices?project_id=${projectId}`),
  ]);
  const value = <T,>(index: number): T | null => settled[index].status === "fulfilled" ? (settled[index] as PromiseFulfilledResult<T>).value : null;
  const definitions = value<DefinitionList>(0), configurations = value<ConfigurationList>(1), publications = value<unknown>(2), pilots = value<unknown>(3), exceptions = value<unknown>(4), cited = value<unknown>(5);
  if (!definitions || !Array.isArray(definitions.items) || !configurations || !Array.isArray(configurations.engineering) || !Array.isArray(configurations.processes)) throw new Error("没能读取产品定义或配置，暂不能新建发布包。");
  return {
    definitions: definitions.items.map(item => ({ id: item.id, revision: item.revision, label: `${item.title} · 第 ${item.revision} 版 · ${item.status === "published" ? "已发布" : item.sealed ? "立项定版" : "草稿"}` })),
    engineering: configurations.engineering.map(item => ({ id: item.id, revision: item.revision, definitionId: item.definition_id, label: `${item.name} · 第 ${item.revision} 版` })),
    processes: configurations.processes.map(item => ({ id: item.id, revision: item.revision, engineeringId: item.engineering_configuration_id, label: `${item.name} · 第 ${item.revision} 版${item.site ? ` · ${item.site}` : ""}` })),
    publications: mpRecord(publications) && Array.isArray(publications.versions) ? publications.versions.filter(mpRecord).filter(ref).map(item => ({ id: item.id, revision: item.revision, label: `${String(item.purpose ?? "制造发布")} · 第 ${item.revision} 版${item.is_current ? " · 当前" : ""}` })) : [],
    pilots: mpRecord(pilots) && Array.isArray(pilots.items) ? pilots.items.filter(mpRecord).flatMap((item, index) => mpRecord(item.pilot) && ref(item.pilot) ? [{ id: item.pilot.id, revision: item.pilot.revision, label: `试产 ${index + 1} · ${mpRecord(item.pilot.details) ? String(item.pilot.details.purpose ?? "") : ""}` }] : []) : [],
    // D850 M-4: the project's current test runs and open issues/changes (null when unreadable).
    testRuns: mpRecord(cited) && Array.isArray(cited.test_runs) ? cited.test_runs.filter(mpRecord).filter(ref).map(item => ({ id: item.id, revision: item.revision, label: String(item.label ?? "测试") })) : null,
    residuals: mpRecord(cited) && Array.isArray(cited.residuals) ? cited.residuals.filter(mpRecord).filter(ref).filter(item => item.kind === "issue" || item.kind === "change").map(item => ({ id: item.id, revision: item.revision, kind: item.kind as Residual["kind"], label: String(item.label ?? "") })) : null,
    exceptions: mpRecord(exceptions) && Array.isArray(exceptions.items) ? exceptions.items.filter(mpRecord).filter(ref).filter(item => item.action !== "withdrawn").map(item => ({ id: item.id, revision: item.revision, label: `${String(item.purpose ?? "放行例外")} · ${item.discipline === "manufacturing" ? "制造" : "工程"}` })) : [],
  };
}

const residualKey = (value: unknown) => mpRecord(value) && typeof value.kind === "string" ? `${value.kind}:${key(value)}` : "";
function ResidualChecklist({ options, chosen, onChange }: { options: Residual[] | null; chosen: Record<string, unknown>[]; onChange: (next: Record<string, unknown>[]) => void }) {
  if (options === null) return <p className="text-sm"><span className="font-medium">遗留问题与变更</span><span className="text-xs text-muted-foreground">：没能读取，稍后刷新再选。</span></p>;
  if (!options.length) return <p className="text-sm"><span className="font-medium">遗留问题与变更</span><span className="text-xs text-muted-foreground">：本项目没有未关闭的问题或变更。</span></p>;
  return <fieldset className="min-w-0 space-y-1"><legend className="text-sm font-medium">遗留问题与变更<span className="text-xs text-muted-foreground">（选填，带着放行的未关闭项）</span></legend>
    {options.map(option => { const at = residualKey(option), on = chosen.some(row => residualKey(row) === at); return <label key={at} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={on} onChange={event => onChange(event.target.checked ? [...chosen, { kind: option.kind, id: option.id, revision: option.revision }] : chosen.filter(row => residualKey(row) !== at))}/>{option.label}</label>; })}
  </fieldset>;
}
function RefChecklist({ label, options, chosen, onChange }: { label: string; options: Option[]; chosen: Ref[]; onChange: (next: Ref[]) => void }) {
  if (!options.length) return <p className="text-sm"><span className="font-medium">{label}</span><span className="text-xs text-muted-foreground">：本项目还没有可选的记录。</span></p>;
  return <fieldset className="min-w-0 space-y-1"><legend className="text-sm font-medium">{label}<span className="text-xs text-muted-foreground">（选填）</span></legend>
    {options.map(option => { const on = chosen.some(row => key(row) === key(option)); return <label key={key(option)} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={on} onChange={event => onChange(event.target.checked ? [...chosen, { id: option.id, revision: option.revision }] : chosen.filter(row => key(row) !== key(option)))}/>{option.label}</label>; })}
  </fieldset>;
}

export function ReleasePackageForm({ api, productId, projectId, draft, packages, onChange, disabled = false }: {
  api: Api; productId: string; projectId: string; draft: Record<string, unknown>; packages: ReleaseHeader[];
  onChange: (next: Record<string, unknown>) => void; disabled?: boolean;
}) {
  const [choices, setChoices] = useState<Choices | null>(null), [error, setError] = useState(""), [sources, setSources] = useState<DefinitionSource[]>([]);
  useEffect(() => {
    let live = true;
    void Promise.all([readChoices(api, productId, projectId), api<{ sources?: DefinitionSource[] }>(`v1/products/${productId}/workspace`)]).then(([read, workspace]) => {
      if (!live) return; setChoices(read); setSources(Array.isArray(workspace?.sources) ? workspace.sources : []);
    }, failure => { if (live) setError(failure instanceof Error ? failure.message : "没能读取可选记录，请刷新。"); });
    return () => { live = false; };
  }, [api, productId, projectId]);
  const set = (patch: Record<string, unknown>) => onChange({ ...draft, ...patch });
  const subject = mpRecord(draft.subject_config) ? draft.subject_config : {};
  const setSubject = (name: string, value: Ref | null) => {
    const next = { definition: subject.definition ?? null, engineering_configuration: subject.engineering_configuration ?? null, manufacturing_configuration: subject.manufacturing_configuration ?? null, [name]: value };
    if (name === "definition") { next.engineering_configuration = null; next.manufacturing_configuration = null; }
    if (name === "engineering_configuration") next.manufacturing_configuration = null;
    set({ subject_config: next, verification_carryovers: undefined });
  };
  const range = mpRecord(draft.release_scope) ? draft.release_scope : {};
  const setRange = (patch: Record<string, unknown>) => set({ release_scope: { quantity: null, unit: null, lots: null, site: null, lines: null, regions: null, ...range, ...patch } });
  if (error) return <p role="alert">{error}</p>;
  if (!choices) return <p role="status" className="text-sm">正在读取可选的定义、配置与记录…</p>;
  const definition = mpRecord(subject.definition) ? subject.definition : null, engineering = mpRecord(subject.engineering_configuration) ? subject.engineering_configuration : null;
  const engineeringOptions = choices.engineering.filter(row => !definition || row.definitionId === definition.id);
  const processOptions = choices.processes.filter(row => !engineering || row.engineeringId === engineering.id);
  const regions = Array.isArray(range.regions) ? range.regions.join("、") : "";
  const kept = [Array.isArray(draft.documents) && draft.documents.length && `${draft.documents.length} 份文档`].filter(Boolean);
  const carryovers = Array.isArray(draft.verification_carryovers) ? draft.verification_carryovers.filter(ref) : [];
  function setCarryovers(values: (Ref & Record<string, unknown>)[], patch: Record<string, unknown> = {}) {
    set({ ...patch, verification_carryovers: values.length ? values : undefined });
  }
  const residuals = Array.isArray(draft.residuals) ? draft.residuals.filter(mpRecord) : [];
  return <fieldset className="min-w-0 space-y-4" disabled={disabled}>
    <label className="grid gap-1 text-sm">用途<input value={typeof draft.purpose === "string" ? draft.purpose : ""} placeholder="例如：P2 小批量试产放行" onChange={event => set({ purpose: event.target.value })}/></label>
    <div className="grid gap-3 sm:grid-cols-3">
      <label className="grid gap-1 text-sm">产品定义<select value={key(subject.definition)} onChange={event => setSubject("definition", pickRef(choices.definitions, event.target.value))}><option value="">选择定义版本</option>{choices.definitions.map(row => <option key={key(row)} value={key(row)}>{row.label}</option>)}</select></label>
      <label className="grid gap-1 text-sm">工程配置<select value={key(subject.engineering_configuration)} disabled={!definition} onChange={event => setSubject("engineering_configuration", pickRef(engineeringOptions, event.target.value))}><option value="">{definition ? engineeringOptions.length ? "选择工程配置" : "这个定义下还没有工程配置" : "先选定义"}</option>{engineeringOptions.map(row => <option key={key(row)} value={key(row)}>{row.label}</option>)}</select></label>
      <label className="grid gap-1 text-sm">制造配置<select value={key(subject.manufacturing_configuration)} disabled={!engineering} onChange={event => setSubject("manufacturing_configuration", pickRef(processOptions, event.target.value))}><option value="">{engineering ? processOptions.length ? "选择制造配置" : "这个工程配置下还没有制造配置" : "先选工程配置"}</option>{processOptions.map(row => <option key={key(row)} value={key(row)}>{row.label}</option>)}</select></label>
    </div>
    <fieldset className="min-w-0 space-y-2"><legend className="text-sm font-medium">放行范围<span className="text-xs text-muted-foreground">（不知道的留空，按“未知”处理）</span></legend>
      <div className="grid gap-3 sm:grid-cols-4">
        <label className="grid gap-1 text-sm">数量<input inputMode="decimal" value={range.quantity == null ? "" : String(range.quantity)} onChange={event => { const text = event.target.value.trim(); if (text && !/^\d+(\.\d+)?$/.test(text)) return; setRange({ quantity: text || null, unit: text ? range.unit ?? "台" : null }); }}/></label>
        <label className="grid gap-1 text-sm">单位<input value={typeof range.unit === "string" ? range.unit : ""} disabled={range.quantity == null} onChange={event => setRange({ unit: event.target.value || null })}/></label>
        <label className="grid gap-1 text-sm">场地<input value={typeof range.site === "string" ? range.site : ""} onChange={event => setRange({ site: event.target.value || null })}/></label>
        <label className="grid gap-1 text-sm">销售地区<input value={regions} placeholder="用顿号分隔" onChange={event => { const list = [...new Set(event.target.value.split(/[、,，\s]+/).map(text => text.trim()).filter(Boolean))]; setRange({ regions: list.length ? list : null }); }}/></label>
      </div>
      <p className="text-xs text-muted-foreground">批次和产线范围在制造发布和试产里已固定，这里不再单列。</p>
    </fieldset>
    <label className="grid gap-1 text-sm">制造发布<select value={key(draft.manufacturing_publication)} onChange={event => set({ manufacturing_publication: pickRef(choices.publications, event.target.value) })}><option value="">不引用（选填）</option>{choices.publications.map(row => <option key={key(row)} value={key(row)}>{row.label}</option>)}</select></label>
    <RefChecklist label="试产" options={choices.pilots} chosen={refs(draft.pilots)} onChange={next => set({ pilots: next })}/>
    <RefChecklist label="已签放行例外" options={choices.exceptions} chosen={refs(draft.exceptions)} onChange={next => set({ exceptions: next })}/>
    {choices.testRuns === null ? <p className="text-sm"><span className="font-medium">测试</span><span className="text-xs text-muted-foreground">：没能读取，稍后刷新再选。</span></p> : <RefChecklist label="测试" options={choices.testRuns} chosen={refs(draft.verifications)} onChange={next => setCarryovers(carryovers.filter(row => next.some(v => key(v) === key(row))), { verifications: next })}/>}
    {refs(draft.verifications).map(test => {
      const reason = carryovers.find(row => key(row) === key(test))?.reason;
      const label = choices.testRuns?.find(row => key(row) === key(test))?.label ?? "测试";
      return <label key={key(test)} className="grid gap-1 text-sm">{label} · 第 {test.revision} 版的沿用理由
        <textarea value={typeof reason === "string" ? reason : ""} maxLength={2000} placeholder="跨配置沿用时，说明差异及其对测试结论的影响"
          onChange={event => {
            const next = carryovers.filter(row => key(row) !== key(test));
            if (event.target.value) next.push({ ...test, reason: event.target.value });
            setCarryovers(next);
          }}/>
      </label>;
    })}
    <ResidualChecklist options={choices.residuals} chosen={residuals} onChange={next => set({ residuals: next })}/>
    {kept.length > 0 && <p className="text-xs text-muted-foreground">草稿里还带着 {kept.join("、")}，会一起提交；要改请用下方开发者入口。</p>}
    <SourcedTextList label="限制" rows={sourcedRows(draft.limits)} sources={sources} placeholder="例如：仅限华东两家门店销售" onChange={rows => set({ limits: rows })}/>
    <SourceLinePicker label="依据" sources={sources} chosen={qualitySources(draft.sources)} onChange={next => set({ sources: next })} hint="引用说明这次放行依据的原文行，至少一行。" empty="还没有依据。"/>
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="grid gap-1 text-sm">谁能看<select value={draft.visibility === "category" ? "category" : "private"} onChange={event => set({ visibility: event.target.value })}><option value="private">仅本人</option><option value="category">品类授权成员</option></select></label>
      <label className="grid gap-1 text-sm">接替哪一版<select value={key(draft.previous)} onChange={event => { const found = packages.find(row => key(row) === event.target.value); set({ previous: found ? { id: found.id, revision: found.revision } : null }); }}><option value="">这是第一版</option>{packages.map(row => <option key={key(row)} value={key(row)}>{row.purpose ?? "发布包"} · 第 {row.revision} 版</option>)}</select></label>
    </div>
    <label className="grid gap-1 text-sm">理由<textarea rows={3} value={typeof draft.reason === "string" ? draft.reason : ""} placeholder="为什么现在组这个发布包" onChange={event => set({ reason: event.target.value })}/></label>
    <Gaps items={packageGaps(draft)}/>
  </fieldset>;
}
