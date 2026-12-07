"use client";

import { useEffect, useRef, useState } from "react";
import { ConnectedSkillQualification } from "./skill-qualification";
import { Button } from "@/components/ui/button";
import { matchSkillReceipt, parseSkillPending, skillPendingKey, skillTitle, type AgentSkill, type PromptReading, type SkillCommand, type SkillPreview, type SkillReading, type SkillReceipt } from "@/lib/agent-skills";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { WorkspaceTransport } from "@/lib/workspace-api";

export function PromptAssetView({ prompt }: { prompt: PromptReading }) {
  return <details className="rounded-lg border border-border p-3 text-sm">
    <summary className="cursor-pointer font-medium">当前主提示词（高级技术信息）</summary>
    <div className="mt-3 space-y-2">
      <p className="text-xs text-muted-foreground">代码版本 {prompt.version} · 内容 {prompt.content_digest.slice(0, 12)} · 实际前缀 {prompt.system_digest.slice(0, 12)}</p>
      <p className="text-xs text-muted-foreground">提示词与技能正文随代码版本管理，修改须新建草稿、查看差异并完成同题评估，不在此页面直接覆盖已发布版本。</p>
      <p className="break-all text-xs text-muted-foreground">{prompt.source}</p>
      <pre tabIndex={0} role="region" aria-label="主提示词正文，可滚动" className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted p-3 text-xs">{prompt.content}</pre>
    </div>
  </details>;
}

/** The server names its suggested set (P250); this copy only covers an older API. */
const PILOT_RECOMMENDED_SKILLS = new Set([
  "category_framing", "competitor_comparison", "proposal_drafting", "public_research",
  "option_comparison", "gap_check", "price_band", "work_management", "progress_intake",
  "test_verification", "quality_issue", "change_control", "build_execution", "release_handover",
]);
const isRecommended = (item: AgentSkill) => item.recommended ?? PILOT_RECOMMENDED_SKILLS.has(item.skill_key);

const SKILL_DOMAINS: { title: string; keys: Set<string> }[] = [
  { title: "立项与品类", keys: new Set(["category_framing", "competitor_comparison", "proposal_drafting", "option_comparison", "gap_check", "price_band"]) },
  { title: "项目与计划", keys: new Set(["work_management", "progress_intake", "npi_planning"]) },
  { title: "试制、质量与发布", keys: new Set(["test_verification", "quality_issue", "change_control", "build_execution", "release_handover"]) },
];

function groupSkillsByDomain(items: AgentSkill[]) {
  const assigned = new Set<string>();
  const groups: { title: string; items: AgentSkill[] }[] = [];
  for (const domain of SKILL_DOMAINS) {
    const matched = items.filter(item => domain.keys.has(item.skill_key));
    if (matched.length) {
      groups.push({ title: domain.title, items: matched });
      matched.forEach(item => assigned.add(item.skill_key));
    }
  }
  const rest = items.filter(item => !assigned.has(item.skill_key));
  if (rest.length) groups.push({ title: "调研与通用", items: rest });
  return groups;
}

export function ConnectedAgentSkills({ api, principalId, categoryId }: { api: WorkspaceTransport; principalId: string; categoryId: string }) {
  const epoch = useRef(0), locked = useRef(false), key = skillPendingKey(principalId, categoryId);
  const reviewFocus = useRef<HTMLElement>(null);
  const noticeFocus = useRef<HTMLParagraphElement>(null);
  const [reading, setReading] = useState<SkillReading | null>(null);
  const [preview, setPreview] = useState<SkillPreview | null>(null);
  const [pending, setPending] = useState<SkillCommand | null>(null);
  const [busy, setBusy] = useState(true), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [broken, setBroken] = useState(false);
  useEffect(() => { if (preview || pending) reviewFocus.current?.focus(); }, [preview, pending]);
  useEffect(() => { if (notice) noticeFocus.current?.focus(); }, [notice]);

  async function load(current: number) {
    const value = await api<SkillReading>("v1/agent-skills");
    if (epoch.current === current) setReading(value);
    return value;
  }
  function accept(original: SkillCommand, receipt: SkillReceipt, current: number) {
    if (!matchSkillReceipt(receipt, original, principalId, categoryId)) throw new Error("返回的结果与这次技能操作对不上，请再试一次。");
    if (epoch.current !== current) return;
    setPending(null); setPreview(null);
    setNotice(`${skillTitle(original.payload.skill_key)}已${original.payload.enabled ? "启用" : "停用"} · 第 ${receipt.subject_revision} 版 · 记录 ${receipt.id}`);
    try { localStorage.removeItem(key); }
    catch { setError("已办理成功。浏览器里暂存的操作记录还没清掉，重新打开时会再查看一次结果。"); }
  }
  useEffect(() => {
    const current = ++epoch.current;
    locked.current = true;
    async function open() {
      try {
        const raw = localStorage.getItem(key);
        if (raw) {
          let original: SkillCommand;
          try { original = parseSkillPending(raw, categoryId); }
          catch (failure) { setBroken(true); throw failure; }
          if (epoch.current !== current) return;
          setPending(original);
          const result = await api<{ receipt: SkillReceipt | null }>("v1/agent-skills/recover", original);
          if (result.receipt) accept(original, result.receipt, current);
        }
      } catch (failure) { if (epoch.current === current) setError((failure as Error).message); }
      try { await load(current); }
      catch (failure) { if (epoch.current === current) setError((failure as Error).message); }
      finally { if (epoch.current === current) { locked.current = false; setBusy(false); } }
    }
    void open();
    return () => { epoch.current = current + 1; };
    // A scope-owned component remounts on person/category changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, categoryId]);

  async function run(action: (current: number) => Promise<void>) {
    if (locked.current) return;
    const current = epoch.current;
    locked.current = true; setBusy(true); setError("");
    try { await action(current); }
    catch (failure) { if (epoch.current === current) setError((failure as Error).message); }
    finally { if (epoch.current === current) { locked.current = false; setBusy(false); } }
  }
  function toggle(item: AgentSkill, enabled: boolean) {
    void run(async current => {
      const value = await load(current), actual = value.items.find(row => row.skill_key === item.skill_key);
      if (!value.can_edit || !actual) throw new Error("当前身份或技能配置已变化，请刷新核对。");
      if (actual.enabled === enabled) { if (epoch.current === current) setNotice("当前已是所选状态，无需重复办理。"); return; }
      const command: SkillCommand = {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId,
        product_id: null, operation: "ai.skill.enable", expected_revision: value.category_revision,
        source_read_set: [], payload: { skill_key: actual.skill_key, expected_revision: actual.revision,
          enabled, skill_version: actual.skill_version, skill_digest: actual.skill_digest },
      };
      await save(command, current);
    });
  }
  async function save(original: SkillCommand, current: number) {
    localStorage.setItem(key, JSON.stringify(original));
    if (epoch.current === current) { setPending(original); setPreview(null); }
    let receipt: SkillReceipt;
    try { receipt = await api<SkillReceipt>("v1/commands", original); }
    catch (failure) {
      const status = (failure as { status?: number }).status;
      if (epoch.current === current && status !== undefined && status >= 400 && status < 500) {
        localStorage.removeItem(key); setPending(null);
      }
      throw failure;
    }
    accept(original, receipt, current);
    try { await load(current); }
    catch { if (epoch.current === current) setError("技能变更已保存；列表没有读出来，请刷新。"); }
  }
  const disabled = busy || !reading?.can_edit || !!preview || !!pending || broken;
  const pendingPilotSkills = reading?.items.filter(item => isRecommended(item) && item.available && !item.enabled) ?? [];
  function enablePilotRecommended() {
    if (!pendingPilotSkills.length) return;
    void run(async current => {
      let enabledCount = 0;
      const snapshot = await load(current);
      if (!snapshot.can_edit) throw new Error("当前身份已无技能管理权限，请刷新核对。");
      const targets = snapshot.items.filter(row => isRecommended(row) && row.available && !row.enabled);
      for (const actual of targets) {
        if (epoch.current !== current) return;
        const command: SkillCommand = {
          command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId,
          product_id: null, operation: "ai.skill.enable", expected_revision: snapshot.category_revision,
          source_read_set: [], payload: { skill_key: actual.skill_key, expected_revision: actual.revision,
            enabled: true, skill_version: actual.skill_version, skill_digest: actual.skill_digest },
        };
        const receipt = await api<SkillReceipt>("v1/commands", command);
        if (!matchSkillReceipt(receipt, command, principalId, categoryId)) {
          throw new Error(`「${skillTitle(actual.skill_key)}」的启用回执与请求不一致，已停止后续操作。`);
        }
        enabledCount += 1;
      }
      await load(current);
      if (epoch.current === current) setNotice(`已批量启用 ${enabledCount} 项试点推荐技能。`);
    });
  }
  const primarySkills = reading?.items.filter(item => item.enabled || isRecommended(item)) ?? [];
  const otherSkills = reading?.items.filter(item => !item.enabled && !isRecommended(item)) ?? [];
  const skillStatus = (item: AgentSkill) => !item.available
    ? { label: "暂不可用", cls: "bg-muted text-muted-foreground" }
    : item.enabled
      ? { label: "已开启", cls: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" }
      : isRecommended(item)
        ? { label: "建议开启", cls: "bg-primary/10 text-primary" }
        : { label: "已关闭", cls: "bg-muted text-muted-foreground" };
  const renderSkillRow = (item: AgentSkill) => {
    const status = skillStatus(item);
    return <li key={item.skill_key} className="flex flex-wrap items-start justify-between gap-3 py-3 text-sm">
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-medium">{skillTitle(item.skill_key)}</h3>
          <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${status.cls}`}>{status.label}</span>
        </div>
        <p className="break-words text-xs text-muted-foreground">{item.purpose}</p>
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer hover:text-foreground">高级与审计</summary>
          <div className="mt-2 space-y-1.5 break-all rounded-md bg-muted/40 p-2.5">
            <p>技能标识：{item.skill_key} · 版本 {item.skill_version ?? "已移除"} · 状态第 {item.revision} 版</p>
            <p>{item.qualification_record === "recorded" ? "已有自动写入审阅记录，每次运行时核对。" : item.qualification_record === "revoked" ? "自动写入资格已撤销。" : "尚无自动写入审阅记录（需人工确认）。"}</p>
            {item.operations.length > 0 && <p>允许操作：{item.operations.join("、")}</p>}
            <p>最近记录：{item.receipt_id ?? "暂无"}</p>
            {item.content && <details><summary className="cursor-pointer">技能提示词正文</summary><pre tabIndex={0} role="region" aria-label={`${skillTitle(item.skill_key)}技能提示词正文，可滚动`} className="mt-1.5 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted p-2 text-xs">{item.content}</pre></details>}
          </div>
        </details>
      </div>
      <Button size="sm" variant={item.enabled ? "ghost" : "outline"} disabled={disabled || !item.available && !item.enabled} aria-label={`${item.enabled ? "关闭" : "开启"}${skillTitle(item.skill_key)}`} onClick={() => toggle(item, !item.enabled)}>{item.enabled ? "关闭" : "开启"}</Button>
    </li>;
  };
  return <div className="space-y-4"><section aria-label="小Pai 技能" className="space-y-3 rounded-lg border border-border p-4 sm:p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="font-semibold">小Pai 技能</h2><p className="mt-0.5 text-xs text-muted-foreground">全工作区共用，按需开启或关闭。</p></div>
      <div className="flex flex-wrap items-center gap-2">
        {pendingPilotSkills.length > 0 && reading?.can_edit && <Button size="sm" disabled={disabled} onClick={enablePilotRecommended}>一键开启建议技能（{pendingPilotSkills.length} 项）</Button>}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(async current => { await load(current); })}>刷新</Button>
      </div>
    </div>
    <details className="text-xs text-muted-foreground"><summary className="cursor-pointer hover:text-foreground">说明</summary><p className="mt-1.5">开启技能后，小Pai 才能在对话中使用该能力；开启不等于自动写入，业务数据仍按权限、预算和确认规则核对。</p></details>
    {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    {notice && <p ref={noticeFocus} tabIndex={-1} role="status" className="break-all text-sm">{notice}</p>}
    {busy && <p role="status" className="text-sm text-muted-foreground">正在读取技能…</p>}
    {reading && !reading.can_edit && <p className="text-xs text-muted-foreground">仅工作区管理员可开启或关闭技能。</p>}
    {reading && <div className="space-y-4">{groupSkillsByDomain(primarySkills).map(group => <div key={group.title} className="space-y-1"><h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{group.title}</h3><ul className="divide-y divide-border">{group.items.map(renderSkillRow)}</ul></div>)}</div>}
    {reading && otherSkills.length > 0 && <details className="border-t border-border pt-3">
      <summary className="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">已关闭的其他技能（{otherSkills.length} 项）</summary>
      <ul className="mt-2 divide-y divide-border">{otherSkills.map(renderSkillRow)}</ul>
    </details>}
    {preview && <section ref={reviewFocus} tabIndex={-1} aria-label="确认技能变更" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm">
      <h3 className="font-medium">确认{preview.review.enabled ? "开启" : "关闭"}{skillTitle(preview.review.skill_key)}</h3>
      <p className="text-xs text-muted-foreground">将应用到整个工作区，原有审阅记录保持不变。</p>
      <div className="flex flex-wrap gap-2"><Button size="sm" disabled={busy || !reading?.can_edit || !proofClockCurrent("T1", preview.expires_at)} onClick={() => void run(current => save(preview.command, current))}>确认{preview.review.enabled ? "开启" : "关闭"}</Button><Button size="sm" variant="outline" disabled={busy} onClick={() => setPreview(null)}>返回</Button></div>
    </section>}
    {pending && <section ref={reviewFocus} tabIndex={-1} aria-label="恢复上次技能操作" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm">
      <p className="font-medium">{skillTitle(pending.payload.skill_key)}上次操作未确认结果</p>
      <Button size="sm" variant="outline" disabled={busy} onClick={() => void run(async current => {
        const result = await api<{ receipt: SkillReceipt | null }>("v1/agent-skills/recover", pending);
        if (result.receipt) { accept(pending, result.receipt, current); await load(current); }
        else { const value = await load(current); if (!value.can_edit) throw new Error("当前没有技能管理权限，只能查看上次结果。"); await save(pending, current); }
      })}>再试一次</Button>
    </section>}
    {broken && <Button variant="outline" className="h-auto whitespace-normal" disabled={busy || !reading} onClick={() => { try { localStorage.removeItem(key); setBroken(false); setError(""); } catch { setError("本地恢复记录暂时无法移除。"); } }}>清除损坏的本地记录</Button>}
  </section>
    {reading && <details className="rounded-lg border border-border p-3 text-sm">
      <summary className="cursor-pointer font-medium">高级：自动写入资格与案例审阅</summary>
      <div className="mt-3"><ConnectedSkillQualification api={api} principalId={principalId} categoryId={categoryId} catalog={reading} onUpdated={() => load(epoch.current)} /></div>
    </details>}
    {reading?.prompt && <PromptAssetView prompt={reading.prompt} />}
  </div>;
}
