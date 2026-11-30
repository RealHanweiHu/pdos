"use client";
// D689 (P149-4): one-sentence reply on a deterministic due prompt in “我的工作”,
// turning the person's reply into confirmable D687 (`progress_intake`) candidates.
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { intakeSkill, intakeSourceCommand, intakeStart, MAX_INTAKE_TEXT } from "@/lib/progress-intake";

type SkillRead = { items: { skill_key: string; skill_version?: string; skill_digest?: string; enabled: boolean; available: boolean }[] };
type ProjectRead = { project: { id: string; visibility: string }; product_revision: number };

export function DuePromptReply({
  api,
  categoryId,
  productId,
  projectId,
  title,
  onOpenRun,
  onFallbackAsk,
}: {
  api: typeof browserApi;
  categoryId: string;
  productId: string;
  projectId: string;
  title: string;
  onOpenRun: (runId: string, categoryId: string) => void;
  onFallbackAsk?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);

  async function submit() {
    if (lock.current || !text.trim()) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const scoped = categoryTransport(categoryId, api);
      const [skills, project] = await Promise.all([
        scoped<SkillRead>("v1/agent-skills"),
        scoped<ProjectRead>(`v1/products/${productId}/projects/${projectId}`),
      ]);
      const { skill, reason } = intakeSkill(Array.isArray(skills.items) ? skills.items : []);
      if (!skill) throw new Error(reason);
      if (project.project?.id !== projectId || !Number.isSafeInteger(project.product_revision)) {
        throw new Error("项目范围暂不可核对，请刷新后再试。");
      }
      const contextualText = `【回复到期事项：${title}】\n${text.trim()}`;
      const receipt = await scoped<{ subject_id: string; subject_revision?: number }>(
        "v1/commands",
        intakeSourceCommand(categoryId, productId, project.product_revision, contextualText, project.project.visibility),
      );
      if (!receipt.subject_id) throw new Error("没能确认原文是否登记成功，请重试。");
      const intent = intakeStart(projectId, productId, { id: receipt.subject_id, revision: receipt.subject_revision || 1 }, skill);
      const started = await scoped<{ run_id?: string }>(intent.path, intent.body);
      if (!started.run_id) throw new Error("未能取得小Pai整理运行编号，请重试。");
      setText(""); setOpen(false);
      onOpenRun(started.run_id, categoryId);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法提交进展整理。");
    } finally {
      lock.current = false; setBusy(false);
    }
  }

  if (!open) {
    return <Button type="button" size="xs" variant="outline" onClick={() => setOpen(true)}>一句话回复进展</Button>;
  }

  return <div className="mt-2 w-full space-y-2 rounded-md border border-border p-2.5 text-xs">
    <p className="font-medium">一句话回复「{title}」的最新情况</p>
    <p className="subtle">原文将作为你本人的项目资料登记，由小Pai拆成对应任务、外部等待或供方承诺的确认候选（未经本人确认不改写台账）。</p>
    <textarea
      aria-label={`回复「${title}」最新进展`}
      className="min-h-16 w-full rounded border border-border p-2 text-sm"
      maxLength={MAX_INTAKE_TEXT}
      value={text}
      disabled={busy}
      placeholder="例如：今天下午已实际开始打样 / 供方回复外壳改到本周五交 80 件 / 对方说明天上午给测试结论"
      onChange={event => setText(event.target.value)}
    />
    {error && <p role="alert" className="text-destructive [overflow-wrap:anywhere]">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <Button type="button" size="xs" disabled={busy || !text.trim()} onClick={() => void submit()}>
        {busy ? "正在登记并生成候选…" : "登记并生成确认候选"}
      </Button>
      {onFallbackAsk && <Button type="button" size="xs" variant="outline" disabled={busy} onClick={onFallbackAsk}>在小Pai侧栏打开</Button>}
      <Button type="button" size="xs" variant="ghost" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>收起</Button>
    </div>
  </div>;
}
