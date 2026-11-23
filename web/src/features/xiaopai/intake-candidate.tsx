"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { CandidatePreview, CandidateReceipt, DomainCandidate } from "@/lib/domain-candidate";
import { assertionLabels, directIntake, intakeCommand, intakeLabels, intakeSummary, locatorLabel, type IntakeFact } from "@/lib/progress-intake";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import { detail, display } from "./candidate-review";

type Props = { api: WorkspaceTransport; categoryId: string; candidate: DomainCandidate; disabled?: boolean; onRefresh: () => void; onUnavailable?: () => void };

const failureText = (failure: unknown) => {
  const message = (failure as Error)?.message;
  return message && !/^(Failed to fetch|Load failed)$/.test(message) ? message : "连接中断。原请求可重新核对，同一请求不会重复登记。";
};

/** P149: one routed fact. The person sees the original line and records it themself. */
export function IntakeCandidate({ api, categoryId, candidate, disabled, onRefresh, onUnavailable }: Props) {
  const [preview, setPreview] = useState<CandidatePreview | null>(null);
  const [receipt, setReceipt] = useState<CandidateReceipt | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const lock = useRef(false);
  const facts = ((candidate as { facts?: IntakeFact[] }).facts ?? []).filter(fact => fact && typeof fact.quote === "string");
  const label = intakeLabels[candidate.operation ?? ""] ?? "进展候选";
  const valid = intakeCommand(candidate, categoryId);
  const command = valid ? candidate.command : null;

  async function attempt(action: () => Promise<void>) {
    if (lock.current || disabled) return;
    lock.current = true; setBusy(true); setError("");
    try { await action(); } catch (failure) {
      setError(failureText(failure));
      if ([401, 403].includes((failure as { status?: number }).status ?? 0)) { setPreview(null); onUnavailable?.(); }
    } finally { lock.current = false; setBusy(false); }
  }
  async function record(body: unknown) {
    const result = await api<CandidateReceipt>("v1/commands", body);
    if (!result.id || result.operation !== command?.operation) throw new Error("登记结果尚未核对，请刷新后查看回执。");
    setReceipt(result); setPreview(null); onRefresh();
  }
  const check = () => attempt(async () => {
    if (!command) return;
    if (directIntake(command.operation)) { await record(command); return; }
    const value = await api<CandidatePreview>("v1/commands/preview", command);
    if (value.command.command_id !== command.command_id || value.command.operation !== command.operation || !value.review) throw new Error("预览与原候选不一致，请刷新核对。");
    setPreview(value);
  });
  const state = receipt || candidate.state === "adopted" ? "已登记" : candidate.state === "cancelled" ? "所在运行已取消，不能再登记" : candidate.state === "pending" && command ? "小Pai 整理 · 待你确认" : "已不可用，请刷新核对";

  return <article className="min-w-0 space-y-2 rounded-lg border p-3" data-intake-candidate={candidate.operation ?? ""}>
    <header className="flex flex-wrap items-baseline justify-between gap-2"><h4 className="font-medium">{label}</h4><span className="subtle text-xs">{state}</span></header>
    {command && <p className="break-words">{intakeSummary(command)}</p>}
    {facts.map((fact, index) => <figure key={`${fact.artifact_id}:${fact.locator}:${index}`} className="space-y-1">
      {fact.assertion && <span className="inline-block rounded-full border px-2 text-xs">{assertionLabels[fact.assertion] ?? fact.assertion}</span>}
      <blockquote className="break-words border-l-2 pl-2 text-sm text-muted-foreground">{fact.quote}</blockquote>
      <figcaption className="subtle text-xs">{locatorLabel(fact.locator)}</figcaption>
    </figure>)}
    {(receipt || candidate.receipt) && <p role="status" className="subtle break-all text-xs">回执 {(receipt ?? candidate.receipt)!.id}</p>}
    {error && <p role="alert" className="break-words text-sm">{error}</p>}
    {candidate.state === "pending" && command && !receipt && !preview && <Button size="sm" variant="outline" disabled={disabled || busy} onClick={() => void check()}>{directIntake(command.operation) ? "核对后登记" : "核对这条"}</Button>}
    {preview && !receipt && <div className="space-y-2 rounded-md border p-2">
      {detail(display(preview.review))}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={disabled || busy || !proofClockCurrent("T1", preview.expires_at)} onClick={() => void attempt(() => record(preview.command))}>确认登记</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setPreview(null)}>先不登记</Button>
      </div>
      {!proofClockCurrent("T1", preview.expires_at) && <p className="subtle text-xs">预览已过期，请重新核对。</p>}
    </div>}
  </article>;
}
