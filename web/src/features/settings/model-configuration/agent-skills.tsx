"use client";

import { useEffect, useRef, useState } from "react";
import { ConnectedSkillQualification } from "./skill-qualification";
import { Button } from "@/components/ui/button";
import { matchSkillReceipt, parseSkillPending, skillPendingKey, skillTitle, type AgentSkill, type PromptReading, type SkillCommand, type SkillPreview, type SkillReading, type SkillReceipt } from "@/lib/agent-skills";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { WorkspaceTransport } from "@/lib/workspace-api";

export function PromptAssetView({ prompt }: { prompt: PromptReading }) {
  return <section aria-label="当前主提示词" className="space-y-3 rounded-lg border border-border p-4 sm:p-5">
    <div><h2 className="font-semibold">当前主提示词</h2><p className="mt-1 text-sm text-muted-foreground">代码版本 {prompt.version} · 内容 {prompt.content_digest.slice(0, 12)} · 实际前缀 {prompt.system_digest.slice(0, 12)}</p></div>
    <p className="text-sm text-muted-foreground">提示词与技能正文是随代码评审的版本化资产；动态上下文仍由服务器按权限追加。修改须新建草稿、查看差异并完成同题评估，不在此页面直接覆盖已发布版本。</p>
    <details><summary className="cursor-pointer text-sm">查看主提示词正文与源文件</summary><div className="mt-3 space-y-2"><p className="break-all text-xs text-muted-foreground">{prompt.source}</p><pre tabIndex={0} role="region" aria-label="主提示词正文，可滚动" className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted p-3 text-xs">{prompt.content}</pre></div></details>
  </section>;
}

const PILOT_RECOMMENDED_SKILLS = new Set([
  "category_framing", "competitor_comparison", "proposal_drafting", "public_research",
  "option_comparison", "gap_check", "price_band", "work_management", "progress_intake",
  "test_verification", "quality_issue", "change_control", "build_execution", "release_handover",
]);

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
  const pendingPilotSkills = reading?.items.filter(item => PILOT_RECOMMENDED_SKILLS.has(item.skill_key) && item.available && !item.enabled) ?? [];
  function enablePilotRecommended() {
    if (!pendingPilotSkills.length) return;
    void run(async current => {
      let enabledCount = 0;
      const snapshot = await load(current);
      if (!snapshot.can_edit) throw new Error("当前身份已无技能管理权限，请刷新核对。");
      const targets = snapshot.items.filter(row => PILOT_RECOMMENDED_SKILLS.has(row.skill_key) && row.available && !row.enabled);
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
  return <>{reading?.prompt && <PromptAssetView prompt={reading.prompt} />}<section aria-label="租户技能包" className="space-y-4 rounded-lg border border-border p-4 sm:p-5">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="font-semibold">租户技能包</h2><div className="flex flex-wrap items-center gap-2">{pendingPilotSkills.length > 0 && reading?.can_edit && <Button size="sm" disabled={disabled} onClick={enablePilotRecommended}>一键启用试点推荐技能（{pendingPilotSkills.length} 项）</Button>}<Button variant="outline" disabled={busy} onClick={() => void run(async current => { await load(current); })}>刷新技能状态</Button></div></div>
    <p className="text-sm text-muted-foreground">技能启用状态在当前租户所有品类共用，由管理员核对后一次确认。启用只开放该能力，不授予自动写入资格；实际调用仍核对当前权限、协议、资格和预算。</p>
    {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    {notice && <p ref={noticeFocus} tabIndex={-1} role="status" className="break-all text-sm">{notice}</p>}
    {busy && <p role="status" className="text-sm">正在读取技能状态和变更记录…</p>}
    {reading && !reading.can_edit && <p className="text-sm text-muted-foreground">当前可读取；启用或停用须由有当前品类写入权限的租户管理员办理。</p>}
    {reading && <ul className="grid gap-3 lg:grid-cols-2">{reading.items.map(item => <li key={item.skill_key} className="space-y-2 rounded-lg border border-border p-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2"><h3 className="break-all font-medium">{skillTitle(item.skill_key)}</h3><span>{item.enabled ? "已启用" : "未启用"}</span></div>
      <p className="break-words text-muted-foreground">{item.purpose}</p><p className="break-all">配置 {item.skill_version ?? "已移除"} · 状态第 {item.revision} 版</p>
      <p className="text-muted-foreground">{item.qualification_record === "recorded" ? "已有审阅记录，能否自动写入在每次运行时核对。" : item.qualification_record === "revoked" ? "自动写入资格已撤销。" : "还没有自动写入的审阅记录。"}</p>
      <details><summary className="cursor-pointer">查看允许的操作与变更记录</summary><div className="mt-2 space-y-1 break-all text-xs"><p>技能标识：{item.skill_key}</p>{item.operations.map(operation => <p key={operation}>{operation}</p>)}<p>最近记录编号：{item.receipt_id ?? "尚无变更记录"}</p></div></details>
      {item.content && <details><summary className="cursor-pointer">查看技能提示词正文</summary><pre tabIndex={0} role="region" aria-label={`${skillTitle(item.skill_key)}技能提示词正文，可滚动`} className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted p-3 text-xs">{item.content}</pre></details>}
      <Button variant={item.enabled ? "outline" : "default"} disabled={disabled || !item.available && !item.enabled} aria-label={`${item.enabled ? "停用" : "启用"}${skillTitle(item.skill_key)}`} onClick={() => toggle(item, !item.enabled)}>{item.enabled ? "停用" : "启用"}</Button>
    </li>)}</ul>}
    {preview && <section ref={reviewFocus} tabIndex={-1} aria-label="确认技能状态变更" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm">
      <h3 className="font-medium">确认{preview.review.enabled ? "启用" : "停用"}{skillTitle(preview.review.skill_key)}</h3>
      <p className="break-words">配置 {preview.review.skill_version ?? "已移除"} · 状态第 {preview.review.next_revision} 版。适用于当前租户的所有品类，既有审阅记录保持原样。</p>
      <div className="flex flex-wrap gap-2"><Button disabled={busy || !reading?.can_edit || !proofClockCurrent("T1", preview.expires_at)} onClick={() => void run(current => save(preview.command, current))}>确认{preview.review.enabled ? "启用" : "停用"}此技能</Button><Button variant="outline" disabled={busy} onClick={() => setPreview(null)}>返回</Button></div>
    </section>}
    {pending && <section ref={reviewFocus} tabIndex={-1} aria-label="恢复原技能请求" className="space-y-3 rounded-lg border border-primary/40 p-3 text-sm">
      <p className="font-medium">{skillTitle(pending.payload.skill_key)}的{pending.payload.enabled ? "启用" : "停用"}结果待核对</p><p>重新打开时先查看上一次的结果；仍没有结果时，按你已确认的内容再试一次。核对内容过期则重新核对。</p>
      <Button disabled={busy} onClick={() => void run(async current => {
        const result = await api<{ receipt: SkillReceipt | null }>("v1/agent-skills/recover", pending);
        if (result.receipt) { accept(pending, result.receipt, current); await load(current); }
        else { const value = await load(current); if (!value.can_edit) throw new Error("你现在没有技能变更权限，只能查看上一次操作的结果。"); await save(pending, current); }
      })}>核对并重试原技能请求</Button>
    </section>}
    {broken && <Button variant="outline" className="h-auto whitespace-normal" disabled={busy || !reading} onClick={() => { try { localStorage.removeItem(key); setBroken(false); setError(""); } catch { setError("本地恢复记录暂时无法移除。"); } }}>已核对当前状态，移除损坏的恢复记录</Button>}
  </section>
    {reading && <ConnectedSkillQualification api={api} principalId={principalId} categoryId={categoryId} catalog={reading} onUpdated={() => load(epoch.current)} />}
  </>;
}
