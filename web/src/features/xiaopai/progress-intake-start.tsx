"use client";

import { useRef, useState } from "react";
import { ClipboardText } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { FileUpload, type UploadedSource } from "@/features/xiaopai/file-upload";
import { intakeSkill, intakeSourceCommand, intakeStart, MAX_INTAKE_TEXT } from "@/lib/progress-intake";
import type { RunStartIntent, RequestedSkill } from "@/lib/run-start-intent";
import type { WorkspaceTransport } from "@/lib/workspace-api";

type Props = {
  api: WorkspaceTransport; principalId: string; categoryId: string; productId: string; projectId: string;
  disabled?: boolean; onStart: (intent: RunStartIntent) => void;
};
type ProjectRead = { project: { id: string; visibility: string }; product_revision: number };
type SkillRead = { items: { skill_key: string; skill_version?: string; skill_digest?: string; enabled: boolean; available: boolean }[] };

/** P149 “说情况”/“拖文件”: paste a message, or hand over a PDF, Excel or Word file.
 * Either way it is your own project source first; 小Pai then reads it in isolation. */
export function ProgressIntakeStart({ api, principalId, categoryId, productId, projectId, disabled, onStart }: Props) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"text" | "file">("text");
  const [text, setText] = useState("");
  const [file, setFile] = useState<UploadedSource | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const lock = useRef(false);

  async function skill(): Promise<RequestedSkill> {
    const skills = await api<SkillRead>("v1/agent-skills");
    const { skill: found, reason } = intakeSkill(Array.isArray(skills.items) ? skills.items : []);
    if (!found) throw new Error(reason);
    return found;
  }
  async function attempt(action: () => Promise<void>) {
    if (lock.current || disabled) return;
    lock.current = true; setBusy(true); setError("");
    try { await action(); } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法开始整理。");
    } finally { lock.current = false; setBusy(false); }
  }
  const startText = () => attempt(async () => {
    const [found, project] = await Promise.all([
      skill(), api<ProjectRead>(`v1/products/${productId}/projects/${projectId}`),
    ]);
    if (project.project?.id !== projectId || !Number.isSafeInteger(project.product_revision)) throw new Error("项目范围暂不可核对，请刷新后再试。");
    const receipt = await api<{ subject_id: string; subject_revision?: number }>(
      "v1/commands", intakeSourceCommand(categoryId, productId, project.product_revision, text, project.project.visibility),
    );
    if (!receipt.subject_id) throw new Error("原文登记结果尚未核对，请刷新后再试。");
    onStart(intakeStart(projectId, productId, { id: receipt.subject_id, revision: receipt.subject_revision || 1 }, found));
    setText(""); setOpen(false);
  });
  const startFile = () => attempt(async () => {
    if (!file) return;
    onStart(intakeStart(projectId, productId, { id: file.artifact_id, revision: file.expected_revision }, await skill()));
    setFile(null); setOpen(false);
  });

  if (!open) return <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => setOpen(true)}><ClipboardText size={14} aria-hidden="true"/>整理一段进展</Button>;
  return <section className="space-y-2 rounded-lg border p-3" aria-label="整理一段进展">
    <h3 className="font-medium">整理一段进展</h3>
    <p className="subtle text-sm">贴入群聊、邮件或会议纪要，或交一份 PDF、Excel、Word 文件。原文先作为你本人的项目资料登记，小Pai 再逐条拆出事实：能对上任务、外部等待、供方承诺或样件的，准备成候选等你确认；对不上的记为未核实观察。不会替别人确认他们的事。</p>
    <nav className="workspace-view-tabs" aria-label="原文来源">
      <button type="button" aria-pressed={mode === "text"} disabled={busy} onClick={() => setMode("text")}>贴一段文字</button>
      <button type="button" aria-pressed={mode === "file"} disabled={busy} onClick={() => setMode("file")}>交一份文件</button>
    </nav>
    {mode === "text" ? <textarea className="min-h-32 w-full rounded-md border p-2 text-sm" value={text} maxLength={MAX_INTAKE_TEXT} disabled={busy || disabled}
      aria-label="要整理的原文" placeholder="例如：王经理：外壳料改到下周三交，数量不变。" onChange={event => setText(event.target.value)}/>
      : <div className="space-y-2">
        <FileUpload api={api} scope={{ principalId, categoryId, productId, proposalId: null }} disabled={busy || disabled} label="上传 PDF、Excel 或 Word" onSourceReady={setFile}/>
        <p className="subtle text-xs">扫描件和照片目前只登记原件、不识别文字；表格按工作表和单元格、PDF 按页定位。</p>
        {file && <p role="status" className="text-sm">已就绪：{file.title} · {file.filename}</p>}
      </div>}
    {error && <p role="alert" className="break-words text-sm">{error}</p>}
    <div className="flex flex-wrap gap-2">
      {mode === "text"
        ? <Button type="button" size="sm" disabled={busy || disabled || !text.trim()} onClick={() => void startText()}>{busy ? "正在登记原文…" : "登记原文并交给小Pai整理"}</Button>
        : <Button type="button" size="sm" disabled={busy || disabled || !file} onClick={() => void startFile()}>{busy ? "正在开始…" : "交给小Pai整理这份文件"}</Button>}
      <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>收起</Button>
    </div>
  </section>;
}
