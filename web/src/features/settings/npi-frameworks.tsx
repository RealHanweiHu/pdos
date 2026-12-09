"use client";

import { useEffect, useRef, useState } from "react";
import { Plus, Trash } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { frameworkDiffLabel, type FrameworkDiff, type ProjectApi } from "@/lib/project-plan-view";
import {
  FALLBACK_ROLES,
  allConditionAttributes,
  nextUniqueKey,
  normalizeFramework,
  removeBlueprintCascade,
  removeOutcomeCascade,
  removeStageCascade,
  serializeFramework,
  type AttributeOption,
  type FrameworkDoc,
  type FrameworkPreset,
  type RoleOption,
} from "./lib/npi-framework-model";
import styles from "./platform-settings.module.css";

type Kind = "new_product" | "derivative";
type Revision = {
  id: string; revision: number; state: "draft" | "published" | "retired"; reason: string;
  author_id: string; receipt_id: string; created_at: string; framework: Partial<FrameworkDoc>;
};
type Reading = {
  category_revision: number;
  can_manage: boolean;
  items: Revision[];
  starter?: Partial<FrameworkDoc> | null;
  presets?: FrameworkPreset[];
  builtin_attributes?: AttributeOption[];
  roles?: RoleOption[];
  recommended?: { key: string; name: string; reason: string; matched: string[] } | null;
};
const kindNames: Record<Kind, string> = { new_product: "新品", derivative: "派生" };
type Command = {
  command_id: string; idempotency_key: string; operation: "work.framework.draft" | "work.framework.publish";
  category_id: string; product_id: null; expected_revision: number; source_read_set: [];
  payload: Record<string, unknown>;
};
type Pending = { stage: "preview" | "execute"; command: Command };
type Prepared = {
  command: Command;
  review: {
    operation: string;
    state: Revision["state"];
    next_revision: number;
    framework: Partial<FrameworkDoc>;
    changes: FrameworkDiff[];
    reason: string;
  };
};
const stateNames = { draft: "草稿", published: "已发布", retired: "已停用" };

export function NpiFrameworkSettings({ api, categoryId, principalId }: {
  api: ProjectApi; categoryId: string; principalId: string;
}) {
  const [kind, setKind] = useState<Kind>("new_product");
  const [reading, setReading] = useState<Reading | null>(null);
  const [doc, setDoc] = useState<FrameworkDoc>(() => normalizeFramework(null));
  const [rawJson, setRawJson] = useState("");
  const [editorMode, setEditorMode] = useState<"visual" | "json">("visual");
  const [selectedStage, setSelectedStage] = useState<string>("");
  const [newAttrKey, setNewAttrKey] = useState("");
  const [newAttrName, setNewAttrName] = useState("");
  const [newAttrFullPath, setNewAttrFullPath] = useState(false);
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
  const roleOptions = reading?.roles?.length ? reading.roles : FALLBACK_ROLES;
  const roleLabels = Object.fromEntries(roleOptions.map(role => [role.key, role.name]));
  const conditionOptions = allConditionAttributes(reading?.builtin_attributes, doc.custom_attributes);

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

  function loadEditor(raw: Partial<FrameworkDoc> | null | undefined, suggestedReason?: string) {
    const normalized = normalizeFramework(raw);
    setDoc(normalized);
    setRawJson(JSON.stringify(serializeFramework(normalized), null, 2));
    setSelectedStage(normalized.stages[0]?.key ?? "");
    setEditorMode("visual");
    setEditing(true);
    setError("");
    if (suggestedReason && !reason.trim()) setReason(suggestedReason);
  }

  function updateDoc(next: FrameworkDoc) {
    setDoc(next);
    setRawJson(JSON.stringify(serializeFramework(next), null, 2));
    if (next.stages.length && !next.stages.some(stage => stage.key === selectedStage)) {
      setSelectedStage(next.stages[0].key);
    }
  }

  function switchMode(nextMode: "visual" | "json") {
    if (nextMode === editorMode) return;
    if (nextMode === "visual") {
      try {
        const parsed = JSON.parse(rawJson) as Partial<FrameworkDoc>;
        const normalized = normalizeFramework(parsed);
        setDoc(normalized);
        if (!normalized.stages.some(stage => stage.key === selectedStage)) {
          setSelectedStage(normalized.stages[0]?.key ?? "");
        }
        setError("");
      } catch (failure) {
        setError(`JSON 格式有误，请修正后再切换回可视化编排：${(failure as Error).message}`);
        return;
      }
    } else {
      setRawJson(JSON.stringify(serializeFramework(doc), null, 2));
    }
    setEditorMode(nextMode);
  }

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
          throw new Error("返回的核对内容与这次操作对不上，请重新核对。");
        }
        if (alive.current) { retain(null); setPrepared(result); }
      } else {
        const receipt = await api<{ id: string; subject_type: string; subject_revision: number }>("v1/commands", value.command);
        if (!receipt.id || receipt.subject_type !== "npi_framework_revision") throw new Error("没能确认是否保存成功，请再试一次，不会重复保存。");
        saved = true;
        if (alive.current) {
          retain(null); setPrepared(null); setEditing(false); setReason("");
          setNotice(`框架 v${receipt.subject_revision} 已保存，记录 ${receipt.id}`);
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
  async function publishPresetNow(preset: FrameworkPreset) {
    if (!reading || disabled || !reading.can_manage || locked.current) return;
    locked.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const normalized = serializeFramework(normalizeFramework(preset.framework));
      const draftReason = reason.trim() || `套用推荐预设「${preset.name}」`;
      const draftReceipt = await api<{ id: string; subject_id: string; subject_type: string; subject_revision: number }>("v1/commands", {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
        operation: "work.framework.draft",
        category_id: categoryId, product_id: null, expected_revision: reading.category_revision,
        source_read_set: [],
        payload: { project_type: kind, expected_framework_revision: latest?.revision ?? 0, reason: draftReason, framework: normalized },
      });
      const publishReceipt = await api<{ id: string; subject_type: string; subject_revision: number }>("v1/commands", {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
        operation: "work.framework.publish",
        category_id: categoryId, product_id: null, expected_revision: reading.category_revision,
        source_read_set: [],
        payload: {
          project_type: kind,
          expected_framework_revision: draftReceipt.subject_revision,
          action: "publish",
          framework_id: draftReceipt.subject_id,
          reason: draftReason,
        },
      });
      if (alive.current) {
        setEditing(false); setReason("");
        setNotice(`已发布「${preset.name}」流程（v${publishReceipt.subject_revision}），后续立项项目将自动套用。`);
        setAttempt(count => count + 1);
      }
    } catch (failure) {
      if (alive.current) setError((failure as Error).message || "发布失败，请重试。");
    } finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  function prepare(action: "draft" | "publish" | "retire") {
    if (!reading || disabled || !reading.can_manage) return;
    try {
      const defaultReason = action === "draft" ? `保存${kindNames[kind]}框架草稿` : action === "publish" ? `发布${kindNames[kind]}框架` : `停用${kindNames[kind]}框架`;
      const finalReason = reason.trim() || defaultReason;
      const frameworkPayload = action === "draft"
        ? (editorMode === "json" ? JSON.parse(rawJson) as Record<string, unknown> : serializeFramework(doc))
        : undefined;
      const payload = {
        project_type: kind, expected_framework_revision: latest?.revision ?? 0, reason: finalReason,
        ...(action === "draft" ? { framework: frameworkPayload }
          : { action, framework_id: action === "publish" ? latest?.id : active?.id }),
      };
      const command: Command = {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
        operation: action === "draft" ? "work.framework.draft" : "work.framework.publish",
        category_id: categoryId, product_id: null, expected_revision: reading.category_revision,
        source_read_set: [], payload,
      };
      // P241/P242: direct single-step execution without forcing mandatory reason or preview ceremony.
      void run({ stage: "execute", command });
    } catch (failure) { setError((failure as Error).message); }
  }
  async function older() {
    const last = reading?.items.at(-1);
    if (!last || last.revision <= 1 || disabled) return;
    setBusy(true); setError("");
    try {
      const rows = await api<Revision[]>(`v1/npi-frameworks/${kind}?before_revision=${last.revision}`);
      if (alive.current) setReading(value => value ? { ...value, items: [...value.items, ...rows.filter(row => !value.items.some(item => item.id === row.id))] } : null);
    } catch (failure) {
      if (alive.current) setError((failure as Error).message);
    } finally { if (alive.current) setBusy(false); }
  }

  const currentStage = doc.stages.find(s => s.key === selectedStage) ?? doc.stages[0];
  const stageRank = new Map(doc.stages.map((s, idx) => [s.key, idx]));
  const stageOutcomes = currentStage ? doc.outcomes.filter(o => o.stage === currentStage.key) : [];
  const stageMetrics = currentStage ? doc.metrics.filter(m => m.stage === currentStage.key) : [];
  const stageFreezePoints = currentStage ? doc.freeze_points.filter(fp => fp.stage === currentStage.key) : [];
  const stageBlueprints = currentStage ? doc.task_blueprints.filter(bp => bp.stage === currentStage.key) : [];
  const presets = reading?.presets ?? [];
  // P254: the server's rule picks the preset from this category's own name and purpose.
  const recommendedPreset = presets.find(p => p.key === reading?.recommended?.key) ?? presets[0] ?? null;
  const otherPresets = recommendedPreset ? presets.filter(p => p.key !== recommendedPreset.key) : [];

  return <section className="space-y-4 pt-4" aria-label="研发流程模板设置">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 className="font-semibold">本品类研发流程模板</h2>
        <p className="text-xs text-muted-foreground">按品类定义阶段门禁、条件裁剪特征、红线成果与标准任务工期蓝图；立项后按框架自动排出计划，计划里的每一项都是任务；按门禁推进时，后续阶段的任务过门禁后才能开始。</p>
      </div>
      <Button size="sm" variant="ghost" disabled={disabled} onClick={() => { setError(""); setAttempt(v => v + 1); }}>刷新框架</Button>
    </header>
    <div className={styles.scope}><label>项目类型<select disabled={disabled} value={kind} onChange={event => {
      setKind(event.target.value as Kind); setReading(null); setEditing(false); setError("");
    }}><option value="new_product">新品</option><option value="derivative">派生</option></select></label></div>
    {error && <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 p-2.5 text-xs text-destructive">{error}</p>}
    {notice && <p role="status" className="rounded-md border border-border bg-muted/40 p-2.5 text-xs">{notice}</p>}
    {!reading && !error && <p role="status">正在读取框架版本…</p>}
    {pending && <div className="space-y-2">
      <p>可以再试一次确认结果，不会重复保存。</p>
      <Button size="sm" disabled={busy} onClick={() => void run(pending)}>再试一次</Button>
      {pending.stage === "preview" && <Button size="sm" variant="outline" onClick={() => retain(null)}>返回编辑</Button>}
    </div>}
    {reading && <>
      <p className="font-medium">
        {active?.state === "published"
          ? `当前发布 v${active.revision}${active.framework.activation_mode === "stage_gated" ? " · 按阶段门禁逐级开工" : ""} · ${(active.framework.task_blueprints ?? []).length} 项标准任务蓝图`
          : active ? "框架已停用" : "尚未发布框架"}
      </p>
      {active?.state !== "published" && <p className={styles.note} role="status">没有已发布的{kindNames[kind]}框架时，立项批准后的{kindNames[kind]}项目不会固定框架，小Pai 也不会为它生成计划。请先选择下方品类预设并发布一版，再批准立项。</p>}
      {reading.can_manage && <div className="space-y-4">
        {recommendedPreset && <div className="space-y-3" aria-label="品类标准预设模板">
          <div className="rounded-lg border border-primary/40 bg-primary/5 p-4 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="text-[11px] font-medium text-primary">推荐流程</span>
                <h3 className="text-sm font-semibold">{recommendedPreset.name}</h3>
              </div>
              <span className="text-xs text-muted-foreground">
                {(recommendedPreset.framework.stages ?? []).length} 阶段 · {(recommendedPreset.framework.task_blueprints ?? []).length} 任务
              </span>
            </div>
            <p className="text-[13px] leading-relaxed text-muted-foreground">{recommendedPreset.description}</p>
            {reading.recommended?.key === recommendedPreset.key && <p className="text-xs text-muted-foreground">小Pai 推荐：{reading.recommended.reason}</p>}
            <div className="flex flex-wrap gap-2 pt-1">
              <Button size="sm" disabled={disabled} onClick={() => void publishPresetNow(recommendedPreset)}>
                {busy ? "正在发布…" : "发布这个流程"}
              </Button>
              <Button size="sm" variant="outline" disabled={disabled} onClick={() => loadEditor(recommendedPreset.framework, `套用「${recommendedPreset.name}」`)}>
                自定义阶段与任务
              </Button>
            </div>
          </div>
          {otherPresets.length > 0 && <details className="rounded-lg border border-border p-3">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground">更多行业预设（{otherPresets.length} 套）</summary>
            <div className="mt-3 grid gap-2 sm:grid-cols-2">
              {otherPresets.map(preset => <div key={preset.key} className="rounded-lg bg-muted/50 p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <strong className="text-sm">{preset.name}</strong>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {(preset.framework.stages ?? []).length} 阶段 · {(preset.framework.task_blueprints ?? []).length} 任务
                  </span>
                </div>
                <p className="text-xs leading-relaxed text-muted-foreground">{preset.description}</p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" disabled={disabled} onClick={() => void publishPresetNow(preset)}>发布这个流程</Button>
                  <Button size="sm" variant="ghost" disabled={disabled} onClick={() => loadEditor(preset.framework, `套用「${preset.name}」`)}>编辑</Button>
                </div>
              </div>)}
            </div>
          </details>}
        </div>}

        {!editing ? <div className="flex flex-wrap gap-2">
          {reading.starter && <Button size="sm" variant="outline" disabled={disabled} onClick={() => loadEditor(reading.starter, `采用标准${kindNames[kind]}框架作为首版`)}>从标准{kindNames[kind]}框架开始</Button>}
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => loadEditor(latest?.framework ?? reading.starter ?? { stages: [{ key: "planning", name: "产品策划", node: "规格与计划冻结" }], outcomes: [], metrics: [] })}>
            {reading.starter ? "自定义起草" : "基于当前版本修订流程"}
          </Button>
        </div> : <div className="space-y-4 rounded-lg border border-border p-4" aria-label="流程可视化编辑器">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
            <div className={styles.subnav} style={{ marginBottom: 0 }}>
              <button type="button" aria-pressed={editorMode === "visual"} onClick={() => switchMode("visual")}>可视化编排</button>
              <button type="button" aria-pressed={editorMode === "json"} onClick={() => switchMode("json")}>JSON 源码</button>
            </div>
            <Button size="sm" variant="ghost" disabled={disabled} onClick={() => setEditing(false)}>收起编辑</Button>
          </div>

          {editorMode === "json" ? (
            <label className="block">框架内容 JSON<textarea className="mt-2 min-h-72 w-full rounded-md border p-3 font-mono text-xs" value={rawJson} disabled={disabled} onChange={event => setRawJson(event.target.value)}/></label>
          ) : (
            <div className="space-y-5">
              {/* 1. 确定性执行与品类特征策略 */}
              <section className="space-y-3 rounded-lg bg-muted/30 p-3">
                <h3 className="font-medium">1. 执行策略与本品类规格特征</h3>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block">
                    阶段任务解锁方式
                    <select
                      className="mt-1 block w-full rounded-md border px-2 py-1.5"
                      disabled={disabled}
                      value={doc.activation_mode}
                      onChange={e => updateDoc({ ...doc, activation_mode: e.target.value === "stage_gated" ? "stage_gated" : "all" })}
                    >
                      <option value="stage_gated">按阶段门禁逐级开工（任务一次建好，后续阶段的任务过门禁后才能开始）</option>
                      <option value="all">计划采用时一次性创建全阶段执行任务</option>
                    </select>
                  </label>
                  <div>
                    <span className="block text-xs font-medium">G1 规格冻结必审专业角色</span>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {roleOptions.map(role => {
                        const activeRole = doc.definition_review_roles.includes(role.key);
                        return <button
                          key={role.key}
                          type="button"
                          disabled={disabled}
                          aria-pressed={activeRole}
                          onClick={() => updateDoc({
                            ...doc,
                            definition_review_roles: activeRole
                              ? doc.definition_review_roles.filter(k => k !== role.key)
                              : [...doc.definition_review_roles, role.key],
                          })}
                          className={`rounded-full border px-2.5 py-0.5 text-[11px] ${activeRole ? "border-primary bg-primary/10 text-foreground" : "border-border text-muted-foreground"}`}
                        >{role.name}</button>;
                      })}
                    </div>
                  </div>
                </div>

                <div className="space-y-2 border-t border-border pt-3">
                  <span className="block text-xs font-medium">本品类自定义条件特征（在产品定义 `specs` 勾选为 true 时自动激活对应阶段成果与任务）</span>
                  {!!doc.custom_attributes.length && <div className="flex flex-wrap gap-1.5">
                    {doc.custom_attributes.map(attr => <span key={attr.key} className="inline-flex items-center gap-1.5 rounded-full border border-primary/40 bg-primary/5 px-2.5 py-0.5 text-[11px]">
                      <strong>{attr.name}</strong>
                      <code className="text-[10px] text-muted-foreground">{attr.key}</code>
                      {attr.affects_full_path && <span className="text-[10px] text-primary">触发完整路径</span>}
                      <button type="button" aria-label={`移除特征 ${attr.name}`} disabled={disabled} onClick={() => updateDoc({
                        ...doc,
                        custom_attributes: doc.custom_attributes.filter(item => item.key !== attr.key),
                        outcomes: doc.outcomes.map(o => ({ ...o, when_any: o.when_any.filter(k => k !== attr.key) })),
                        freeze_points: doc.freeze_points.map(fp => ({ ...fp, when_any: fp.when_any.filter(k => k !== attr.key) })),
                        task_blueprints: doc.task_blueprints.map(bp => ({ ...bp, when_any: bp.when_any.filter(k => k !== attr.key) })),
                      })}>×</button>
                    </span>)}
                  </div>}
                  <div className="flex flex-wrap items-end gap-2">
                    <label className="!mb-0">特征标识 key<input className="mt-1 block w-36 rounded-md border px-2 py-1" placeholder="如 has_laser_radar" value={newAttrKey} disabled={disabled} onChange={e => setNewAttrKey(e.target.value)}/></label>
                    <label className="!mb-0">特征名称<input className="mt-1 block w-44 rounded-md border px-2 py-1" placeholder="如 含激光雷达模组" value={newAttrName} disabled={disabled} onChange={e => setNewAttrName(e.target.value)}/></label>
                    <label className="!mb-0 flex items-center gap-1.5 py-1"><input type="checkbox" className="!m-0 !w-auto" checked={newAttrFullPath} disabled={disabled} onChange={e => setNewAttrFullPath(e.target.checked)}/><span>为真时强制走完整路径</span></label>
                    <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => {
                      const cleanKey = newAttrKey.trim();
                      const cleanName = newAttrName.trim();
                      if (!/^[a-z][a-z0-9_]{1,63}$/.test(cleanKey) || !cleanName) {
                        setError("品类特征标识须为小写字母开头、含字母数字下划线（如 has_laser_radar），并填写中文名称。");
                        return;
                      }
                      if (conditionOptions.some(item => item.key === cleanKey)) {
                        setError(`特征标识 ${cleanKey} 已存在。`);
                        return;
                      }
                      setError("");
                      updateDoc({ ...doc, custom_attributes: [...doc.custom_attributes, { key: cleanKey, name: cleanName, affects_full_path: newAttrFullPath }] });
                      setNewAttrKey(""); setNewAttrName(""); setNewAttrFullPath(false);
                    }}><Plus/>添加品类特征</Button>
                  </div>
                </div>
              </section>

              {/* 2. 阶段泳道切换与管理 */}
              <section className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-medium">2. 阶段门禁泳道（共 {doc.stages.length} 个阶段）</h3>
                  <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => {
                    const key = nextUniqueKey("custom_stage", doc.stages.map(s => s.key));
                    const next = { ...doc, stages: [...doc.stages, { key, name: "新阶段", node: "阶段评审" }] };
                    updateDoc(next);
                    setSelectedStage(key);
                  }}><Plus/>新增阶段</Button>
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {doc.stages.map((stage, index) => <button
                    key={stage.key}
                    type="button"
                    aria-pressed={currentStage?.key === stage.key}
                    onClick={() => setSelectedStage(stage.key)}
                    className={`rounded-md border px-3 py-1.5 text-left text-xs ${currentStage?.key === stage.key ? "border-primary bg-primary/10 font-medium" : "border-border hover:bg-muted/50"}`}
                  >
                    <span>G{index + 1} · {stage.name}</span>
                    <small className="block text-[10px] text-muted-foreground">
                      {doc.outcomes.filter(o => o.stage === stage.key).length} 成果 · {doc.task_blueprints.filter(bp => bp.stage === stage.key).length} 任务
                    </small>
                  </button>)}
                </div>

                {currentStage && <div className="space-y-4 rounded-lg border border-border p-3">
                  <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
                    <label className="!mb-0">阶段名称<input className="mt-1 block w-full rounded-md border px-2 py-1" value={currentStage.name} disabled={disabled} onChange={e => updateDoc({
                      ...doc,
                      stages: doc.stages.map(s => s.key === currentStage.key ? { ...s, name: e.target.value } : s),
                    })}/></label>
                    <label className="!mb-0">出口评审门禁名称<input className="mt-1 block w-full rounded-md border px-2 py-1" value={currentStage.node} disabled={disabled} onChange={e => updateDoc({
                      ...doc,
                      stages: doc.stages.map(s => s.key === currentStage.key ? { ...s, node: e.target.value } : s),
                    })}/></label>
                    {doc.stages.length > 1 && <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => updateDoc(removeStageCascade(doc, currentStage.key))}><Trash/>移除本阶段</Button>}
                  </div>

                  {/* 2A. 门禁必交成果 */}
                  <div className="space-y-2 border-t border-border pt-3">
                    <div className="flex items-center justify-between gap-2">
                      <h4 className="text-xs font-semibold">本阶段门禁必交成果（{stageOutcomes.length} 项）</h4>
                      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => {
                        const key = nextUniqueKey(`${currentStage.key}_outcome`, doc.outcomes.map(o => o.key));
                        updateDoc({
                          ...doc,
                          outcomes: [...doc.outcomes, {
                            key, name: "新门禁成果", stage: currentStage.key, role: roleOptions[0]?.key ?? "project_manager",
                            redline: false, waivable: false, collaborator_roles: [], when_any: [],
                          }],
                        });
                      }}><Plus/>新增门禁成果</Button>
                    </div>
                    {stageOutcomes.map(outcome => <div key={outcome.key} className="space-y-2 rounded-md border border-border p-2.5">
                      <div className="grid gap-2 sm:grid-cols-[1.4fr_1fr_auto_auto_auto] sm:items-center">
                        <input aria-label="成果名称" className="rounded-md border px-2 py-1" value={outcome.name} disabled={disabled} onChange={e => updateDoc({
                          ...doc, outcomes: doc.outcomes.map(o => o.key === outcome.key ? { ...o, name: e.target.value } : o),
                        })}/>
                        <select aria-label="主责角色" className="rounded-md border px-2 py-1" value={outcome.role} disabled={disabled} onChange={e => updateDoc({
                          ...doc, outcomes: doc.outcomes.map(o => o.key === outcome.key ? { ...o, role: e.target.value } : o),
                        })}>{roleOptions.map(role => <option key={role.key} value={role.key}>{role.name}</option>)}</select>
                        <label className="!mb-0 flex items-center gap-1"><input type="checkbox" className="!m-0 !w-auto" checked={outcome.redline} disabled={disabled} onChange={e => updateDoc({
                          ...doc, outcomes: doc.outcomes.map(o => o.key === outcome.key ? { ...o, redline: e.target.checked, waivable: e.target.checked ? false : o.waivable } : o),
                        })}/><span>红线必达</span></label>
                        <label className="!mb-0 flex items-center gap-1"><input type="checkbox" className="!m-0 !w-auto" checked={outcome.waivable} disabled={disabled || outcome.redline} onChange={e => updateDoc({
                          ...doc, outcomes: doc.outcomes.map(o => o.key === outcome.key ? { ...o, waivable: e.target.checked, when_any: e.target.checked && !o.when_any.length ? [conditionOptions[0].key] : o.when_any } : o),
                        })}/><span>允许负责人豁免</span></label>
                        <Button type="button" size="sm" variant="ghost" aria-label={`移除成果 ${outcome.name}`} disabled={disabled} onClick={() => updateDoc(removeOutcomeCascade(doc, outcome.key))}><Trash/></Button>
                      </div>
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-[11px] text-muted-foreground">按规格特征条件触发（不选则全项目必交）：</span>
                        {conditionOptions.map(cond => {
                          const selected = outcome.when_any.includes(cond.key);
                          return <button
                            key={cond.key}
                            type="button"
                            disabled={disabled}
                            aria-pressed={selected}
                            onClick={() => updateDoc({
                              ...doc,
                              outcomes: doc.outcomes.map(o => o.key === outcome.key ? {
                                ...o,
                                when_any: selected ? o.when_any.filter(k => k !== cond.key) : [...o.when_any, cond.key],
                              } : o),
                            })}
                            className={`rounded-full border px-2 py-0.5 text-[10px] ${selected ? "border-primary bg-primary/10 text-foreground" : "border-border text-muted-foreground"}`}
                          >{cond.name}</button>;
                        })}
                      </div>
                    </div>)}
                  </div>

                  {/* 2B. 阶段量化指标 */}
                  <div className="space-y-2 border-t border-border pt-3">
                    <div className="flex items-center justify-between gap-2">
                      <h4 className="text-xs font-semibold">本阶段门禁量化指标（{stageMetrics.length} 项）</h4>
                      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => {
                        const key = nextUniqueKey(`${currentStage.key}_metric`, doc.metrics.map(m => m.key));
                        updateDoc({ ...doc, metrics: [...doc.metrics, { key, name: "试产直通良率", stage: currentStage.key, minimum_percent: 95 }] });
                      }}><Plus/>新增量化指标</Button>
                    </div>
                    {stageMetrics.map(metric => <div key={metric.key} className="grid gap-2 sm:grid-cols-[1fr_140px_auto] sm:items-center">
                      <input aria-label="指标名称" className="rounded-md border px-2 py-1" value={metric.name} disabled={disabled} onChange={e => updateDoc({
                        ...doc, metrics: doc.metrics.map(m => m.key === metric.key ? { ...m, name: e.target.value } : m),
                      })}/>
                      <label className="!mb-0 flex items-center gap-1">≥<input type="number" min={0} max={100} className="w-20 rounded-md border px-2 py-1" value={metric.minimum_percent} disabled={disabled} onChange={e => updateDoc({
                        ...doc, metrics: doc.metrics.map(m => m.key === metric.key ? { ...m, minimum_percent: Number(e.target.value || 0) } : m),
                      })}/>%</label>
                      <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => updateDoc({
                        ...doc, metrics: doc.metrics.filter(m => m.key !== metric.key),
                      })}><Trash/></Button>
                    </div>)}
                  </div>

                  {/* 2B-Freeze. 阶段显式冻结点 */}
                  <div className="space-y-2 border-t border-border pt-3">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <h4 className="text-xs font-semibold">本阶段显式冻结点（{stageFreezePoints.length} 项）</h4>
                        <p className="text-[11px] text-muted-foreground">声明本阶段门禁过关时同步冻结的技术状态或制造基线范围，进入评审前检查清单。</p>
                      </div>
                      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => {
                        const key = nextUniqueKey(`${currentStage.key}_freeze`, doc.freeze_points.map(fp => fp.key));
                        updateDoc({
                          ...doc,
                          freeze_points: [...doc.freeze_points, {
                            key,
                            name: `${currentStage.name}基线冻结`,
                            stage: currentStage.key,
                            scope: "明确冻结范围与变更受控口径",
                            when_any: [],
                          }],
                        });
                      }}><Plus/>新增冻结点</Button>
                    </div>
                    {stageFreezePoints.map(fp => <div key={fp.key} className="space-y-2 rounded-md border border-border p-2.5">
                      <div className="grid gap-2 sm:grid-cols-[1fr_1.6fr_auto] sm:items-center">
                        <input aria-label="冻结点名称" className="rounded-md border px-2 py-1" placeholder="如 模具分型面与关键公差冻结" value={fp.name} disabled={disabled} onChange={e => updateDoc({
                          ...doc, freeze_points: doc.freeze_points.map(item => item.key === fp.key ? { ...item, name: e.target.value } : item),
                        })}/>
                        <input aria-label="冻结范围说明" className="rounded-md border px-2 py-1" placeholder="说明冻结的图纸、BOM 或固件基线范围" value={fp.scope} disabled={disabled} onChange={e => updateDoc({
                          ...doc, freeze_points: doc.freeze_points.map(item => item.key === fp.key ? { ...item, scope: e.target.value } : item),
                        })}/>
                        <Button type="button" size="sm" variant="ghost" aria-label={`移除冻结点 ${fp.name}`} disabled={disabled} onClick={() => updateDoc({
                          ...doc, freeze_points: doc.freeze_points.filter(item => item.key !== fp.key),
                        })}><Trash/></Button>
                      </div>
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-[11px] text-muted-foreground">按规格特征条件触发（不选则全项目适用）：</span>
                        {conditionOptions.map(cond => {
                          const selected = fp.when_any.includes(cond.key);
                          return <button
                            key={cond.key}
                            type="button"
                            disabled={disabled}
                            aria-pressed={selected}
                            onClick={() => updateDoc({
                              ...doc,
                              freeze_points: doc.freeze_points.map(item => item.key === fp.key ? {
                                ...item,
                                when_any: selected ? item.when_any.filter(k => k !== cond.key) : [...item.when_any, cond.key],
                              } : item),
                            })}
                            className={`rounded-full border px-2 py-0.5 text-[10px] ${selected ? "border-primary bg-primary/10 text-foreground" : "border-border text-muted-foreground"}`}
                          >{cond.name}</button>;
                        })}
                      </div>
                    </div>)}
                  </div>

                  {/* 2C. 标准确定性任务与依赖蓝图 */}
                  <div className="space-y-2 border-t border-border pt-3">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <h4 className="text-xs font-semibold">本阶段标准任务蓝图（{stageBlueprints.length} 项）</h4>
                        <p className="text-[11px] text-muted-foreground">用于不经模型、按规则排出完整项目计划；历史样本不够时采用这里核准的标准工期区间。</p>
                      </div>
                      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => {
                        const key = nextUniqueKey(`${currentStage.key}_task`, doc.task_blueprints.map(bp => bp.key));
                        const defaultOutcome = stageOutcomes[0];
                        updateDoc({
                          ...doc,
                          task_blueprints: [...doc.task_blueprints, {
                            key,
                            title: defaultOutcome ? `${defaultOutcome.name}执行` : `${currentStage.name}标准任务`,
                            stage: currentStage.key,
                            discipline: "npi",
                            role: defaultOutcome?.role ?? roleOptions[0]?.key ?? "project_manager",
                            deliverable: defaultOutcome ? `完成并提交${defaultOutcome.name}` : `完成${currentStage.name}任务交付`,
                            outcome_keys: defaultOutcome ? [defaultOutcome.key] : [],
                            depends_on: [],
                            min_days: 2,
                            max_days: 5,
                            when_any: defaultOutcome ? [...defaultOutcome.when_any] : [],
                          }],
                        });
                      }}><Plus/>新增标准任务</Button>
                    </div>
                    {stageBlueprints.map(bp => {
                      const curRank = stageRank.get(currentStage.key) ?? 0;
                      const candidatePreds = doc.task_blueprints.filter(
                        other => other.key !== bp.key && (stageRank.get(other.stage) ?? 0) <= curRank
                      );
                      return <div key={bp.key} className="space-y-2 rounded-md border border-border p-2.5">
                        <div className="grid gap-2 sm:grid-cols-[1.4fr_0.9fr_0.8fr_0.9fr_auto] sm:items-center">
                          <input aria-label="任务标题" className="rounded-md border px-2 py-1" value={bp.title} disabled={disabled} onChange={e => updateDoc({
                            ...doc, task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? { ...item, title: e.target.value } : item),
                          })}/>
                          <select aria-label="负责角色" className="rounded-md border px-2 py-1" value={bp.role} disabled={disabled} onChange={e => updateDoc({
                            ...doc, task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? { ...item, role: e.target.value } : item),
                          })}>{roleOptions.map(role => <option key={role.key} value={role.key}>{role.name}</option>)}</select>
                          <select aria-label="工作包" className="rounded-md border px-2 py-1" value={bp.discipline} disabled={disabled} onChange={e => updateDoc({
                            ...doc, task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? { ...item, discipline: e.target.value === "engineering" ? "engineering" : "npi" } : item),
                          })}><option value="engineering">工程包</option><option value="npi">NPI 包</option></select>
                          <div className="flex items-center gap-1 text-[11px]">
                            <input aria-label="最短天数" type="number" min={1} max={365} className="w-14 rounded-md border px-1.5 py-1" value={bp.min_days} disabled={disabled} onChange={e => {
                              const minD = Math.max(1, Number(e.target.value || 1));
                              updateDoc({
                                ...doc, task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? { ...item, min_days: minD, max_days: Math.max(minD, item.max_days) } : item),
                              });
                            }}/>
                            <span>～</span>
                            <input aria-label="最长天数" type="number" min={1} max={365} className="w-14 rounded-md border px-1.5 py-1" value={bp.max_days} disabled={disabled} onChange={e => {
                              const maxD = Math.max(bp.min_days, Number(e.target.value || bp.min_days));
                              updateDoc({
                                ...doc, task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? { ...item, max_days: maxD } : item),
                              });
                            }}/>
                            <span>工作日</span>
                          </div>
                          <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => updateDoc(removeBlueprintCascade(doc, bp.key))}><Trash/></Button>
                        </div>
                        <input aria-label="交付物说明" className="block w-full rounded-md border px-2 py-1" placeholder="交付物验收说明" value={bp.deliverable} disabled={disabled} onChange={e => updateDoc({
                          ...doc, task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? { ...item, deliverable: e.target.value } : item),
                        })}/>
                        {!!stageOutcomes.length && <div className="flex flex-wrap items-center gap-1">
                          <span className="text-[11px] text-muted-foreground">承载门禁成果：</span>
                          {stageOutcomes.map(outcome => {
                            const linked = bp.outcome_keys.includes(outcome.key);
                            return <button
                              key={outcome.key}
                              type="button"
                              disabled={disabled}
                              aria-pressed={linked}
                              onClick={() => updateDoc({
                                ...doc,
                                task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? {
                                  ...item,
                                  outcome_keys: linked ? item.outcome_keys.filter(k => k !== outcome.key) : [...item.outcome_keys, outcome.key],
                                } : item),
                              })}
                              className={`rounded-full border px-2 py-0.5 text-[10px] ${linked ? "border-primary bg-primary/10 text-foreground" : "border-border text-muted-foreground"}`}
                            >{outcome.name}</button>;
                          })}
                        </div>}
                        {!!candidatePreds.length && <div className="flex flex-wrap items-center gap-1">
                          <span className="text-[11px] text-muted-foreground">前置依赖任务：</span>
                          {candidatePreds.map(pred => {
                            const dep = bp.depends_on.includes(pred.key);
                            return <button
                              key={pred.key}
                              type="button"
                              disabled={disabled}
                              aria-pressed={dep}
                              onClick={() => updateDoc({
                                ...doc,
                                task_blueprints: doc.task_blueprints.map(item => item.key === bp.key ? {
                                  ...item,
                                  depends_on: dep ? item.depends_on.filter(k => k !== pred.key) : [...item.depends_on, pred.key],
                                } : item),
                              })}
                              className={`rounded-full border px-2 py-0.5 text-[10px] ${dep ? "border-primary bg-primary/10 text-foreground" : "border-border text-muted-foreground"}`}
                            >{pred.title}</button>;
                          })}
                        </div>}
                      </div>;
                    })}
                  </div>
                </div>}
              </section>
            </div>
          )}

          <div className="pt-2">
            <Button size="sm" disabled={disabled} onClick={() => prepare("draft")}>保存草稿</Button>
          </div>
        </div>}

        <details className="rounded-lg border border-border p-3">
          <summary className="cursor-pointer text-xs text-muted-foreground">备注说明（选填）</summary>
          <textarea className="mt-2 block w-full rounded-md border p-2 text-sm" value={reason} disabled={disabled} maxLength={2000} placeholder="可选：补充本次调整流程的说明" onChange={event => setReason(event.target.value)}/>
        </details>
        <div className="flex gap-2">
          {latest?.state === "draft" && <Button size="sm" disabled={disabled} onClick={() => prepare("publish")}>发布这个流程</Button>}
          {active?.state === "published" && <Button size="sm" variant="outline" disabled={disabled} onClick={() => prepare("retire")}>停用流程</Button>}
        </div>
      </div>}

      {reading.items.length > 0 && <details className="rounded-lg border border-border p-3">
        <summary className="cursor-pointer text-sm font-medium">历史版本（{reading.items.length}）</summary>
        <div className="mt-3 space-y-2">{reading.items.map(item => <details key={item.id} className="rounded-lg border border-border/70 p-3">
          <summary className="cursor-pointer text-sm font-medium">
            {stateNames[item.state]}
            {item.framework.activation_mode === "stage_gated" ? " · 按门禁逐级开工" : ""}
            {!!(item.framework.task_blueprints ?? []).length && ` · ${(item.framework.task_blueprints ?? []).length} 项标准任务`}
            <span className="ml-2 text-xs font-normal text-muted-foreground">v{item.revision}</span>
          </summary>
          <p className={styles.note}>{item.reason}</p>
          {!!(item.framework.custom_attributes ?? []).length && <p className="text-xs text-muted-foreground">
            品类专属特征：{(item.framework.custom_attributes ?? []).map(attr => attr.name).join("、")}
          </p>}
          {(item.framework.stages ?? []).map(stage => <section className="mt-3" key={stage.key}>
            <h3 className="font-medium">{stage.name} · {stage.node}</h3>
            <ul className="mt-1 space-y-1 text-sm">{(item.framework.outcomes ?? []).filter(outcome => outcome.stage === stage.key).map(outcome =>
              <li key={outcome.key}>{outcome.name} · {roleLabels[outcome.role] ?? outcome.role}{outcome.redline && " · 红线"}{!!outcome.when_any?.length && ` · 条件 ${outcome.when_any.join("、")}`}</li>)}</ul>
            {(item.framework.metrics ?? []).filter(metric => metric.stage === stage.key).map(metric => <p className={styles.note} key={metric.key}>{metric.name} ≥ {metric.minimum_percent}%</p>)}
            {!!(item.framework.task_blueprints ?? []).filter(bp => bp.stage === stage.key).length && <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">
              {(item.framework.task_blueprints ?? []).filter(bp => bp.stage === stage.key).map(bp =>
                <li key={bp.key}>标准任务：{bp.title}（{roleLabels[bp.role] ?? bp.role} · {bp.min_days}–{bp.max_days} 工作日）</li>)}
            </ul>}
          </section>)}
          <details className="mt-3"><summary className="cursor-pointer text-xs text-muted-foreground">技术详情与 JSON</summary><p className="mt-1 break-all text-xs text-muted-foreground">签批人 {item.author_id} · {item.created_at} · 记录 {item.receipt_id}</p><pre className="mt-2 overflow-x-auto text-xs">{JSON.stringify(item.framework, null, 2)}</pre></details>
        </details>)}
        {(reading.items.at(-1)?.revision ?? 0) > 1 && <Button size="sm" variant="outline" disabled={disabled} onClick={() => void older()}>读取更早版本</Button>}
        </div>
      </details>}
    </>}
    {prepared && <DetailSheet title={prepared.review.state === "draft" ? "保存流程草稿" : prepared.review.state === "published" ? "发布这个流程" : "停用流程"} onClose={() => { if (!busy) setPrepared(null); }}>
      <div className="space-y-4">
        <p>{stateNames[prepared.review.state]} · {prepared.review.reason}</p>
        <ul>{prepared.review.changes.map(change => <li key={`${change.section}:${change.key}`}>{change.before ? change.after ? "修改" : "移除" : "新增"}{change.after?.redline ? "红线" : ""} · {frameworkDiffLabel(change)}</li>)}</ul>
        <p className={styles.note}>已立项项目继续沿用各自版本，可在项目里按需升级。</p>
        <details><summary className="cursor-pointer text-xs text-muted-foreground">查看完整配置（JSON）</summary><pre className="mt-2 overflow-x-auto text-xs">{JSON.stringify(prepared.review.framework, null, 2)}</pre></details>
        {error && <p role="alert">{error}</p>}
        <div className="flex gap-2"><Button variant="outline" disabled={busy} onClick={() => setPrepared(null)}>返回编辑</Button><Button disabled={busy} onClick={() => void run({ stage: "execute", command: prepared.command })}>{prepared.review.state === "draft" ? "保存草稿" : prepared.review.state === "published" ? "发布这个流程" : "停用流程"}</Button></div>
      </div>
    </DetailSheet>}
  </section>;
}
