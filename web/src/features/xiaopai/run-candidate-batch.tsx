"use client";

/* 对话内一次核对多项候选（D710）。两项以上可直接预览的候选时出现；逐项预览、逐项保存、
   逐项列结果。需要编辑、本人签批或多步办理的候选仍在各自的卡片上办理。预览过期时保存前先
   重新核对一次（D715），内容没变就直接保存，变了才请本人再看。 */
import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { DomainCandidate } from "@/lib/domain-candidate";
import { statusNames, type PackageFailure, type PackagePreview, type PackageResult } from "@/features/my-work/lib/run-decisions";
import { batchCurrent, batchEligible, batchLabel, confirmBatch, lapsedItems, mergeRetry, previewBatch, refreshBatch, type BatchApi } from "./candidate-batch";
import { CandidateReviewBody, ReviewChangeList } from "./candidate-review";
import type { ReviewChange } from "./preview-refresh";

type Props = { api: BatchApi; categoryId: string; runId: string; items: DomainCandidate[]; disabled?: boolean; onChanged: () => void };
type Stage =
  | { kind: "previewing" }
  | { kind: "review"; previews: PackagePreview[]; failures: PackageFailure[]; changed?: Record<string, ReviewChange[]> }
  | { kind: "rechecking"; previews: PackagePreview[] }
  | { kind: "saving"; previews: PackagePreview[] }
  | { kind: "result"; result: PackageResult; unsaved: number };

const effect = (review: Record<string, unknown>) => typeof review.effect === "string" && review.effect.trim() ? review.effect : "";

export function RunCandidateBatch({ api, categoryId, runId, items, disabled, onChanged }: Props) {
  const [stage, setStage] = useState<Stage | null>(null);
  const [error, setError] = useState("");
  const [labels, setLabels] = useState<Record<string, string>>({});
  const eligible = batchEligible(items, categoryId, runId);
  const busy = stage?.kind === "previewing" || stage?.kind === "rechecking" || stage?.kind === "saving";

  async function review() {
    if (busy || disabled) return;
    setError(""); setStage({ kind: "previewing" });
    setLabels(Object.fromEntries(eligible.map(item => [item.event_id, batchLabel(item)])));
    try { setStage({ kind: "review", ...(await previewBatch(api, categoryId, runId, eligible)) }); }
    catch (failure) { setStage(null); setError((failure as Error).message); }
  }
  async function save(previews: PackagePreview[], failures: PackageFailure[]) {
    if (busy || disabled) return;
    setError("");
    let ready = previews;
    if (!batchCurrent(ready)) {
      setStage({ kind: "rechecking", previews: ready });
      try {
        const refreshed = await refreshBatch(api, categoryId, runId, items, ready);
        if (Object.keys(refreshed.changed).length || refreshed.failures.length) {
          setStage({ kind: "review", previews: refreshed.previews, failures: [...failures, ...refreshed.failures], changed: refreshed.changed });
          return;
        }
        ready = refreshed.previews;
      } catch (failure) { setStage(null); setError((failure as Error).message); return; }
    }
    setStage({ kind: "saving", previews: ready });
    try {
      let result = await confirmBatch(api, runId, ready), unsaved = 0;
      // The server found some confirmations past their window: nothing of those was written, so check them once more.
      const lapsed = lapsedItems(result);
      if (lapsed.length) {
        const refreshed = await refreshBatch(api, categoryId, runId, items, ready.filter(preview => lapsed.includes(preview.eventId)));
        const same = refreshed.previews.filter(preview => !refreshed.changed[preview.eventId]);
        unsaved = lapsed.length - same.length;
        if (same.length) result = mergeRetry(result, await confirmBatch(api, runId, same));
      }
      setStage({ kind: "result", result, unsaved });
    } catch (failure) {
      setStage(null); setError(`${(failure as Error).message} 已保存的候选以下方各卡片为准。`);
    }
    onChanged();
  }
  if (!stage && !error && eligible.length < 2) return null;
  const name = (eventId: string) => labels[eventId] ?? "候选";
  const changedCount = stage?.kind === "review" ? Object.keys(stage.changed ?? {}).length : 0;
  return <section className="space-y-3 rounded-lg border border-primary/30 bg-primary/5 p-4" aria-label="一次核对多项候选" data-candidate-batch={stage?.kind ?? "idle"}>
    {!stage && eligible.length >= 2 && <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-sm font-medium">有 {eligible.length} 项待你确认，可以一次核对后一起保存。</p>
      <Button size="sm" disabled={disabled} onClick={() => void review()}>一次核对 {eligible.length} 项</Button>
    </div>}
    {error && <p role="alert" className="break-words text-sm">{error}</p>}
    {stage?.kind === "previewing" && <p role="status" className="subtle">正在逐项生成预览…</p>}
    {stage?.kind === "review" && <>
      {stage.previews.length > 0 && <ol className="space-y-2">{stage.previews.map(preview => <li key={preview.eventId} className="min-w-0 space-y-1 rounded-lg bg-background p-3 ring-1 ring-border/60">
        <strong className="break-words font-medium">{name(preview.eventId)}</strong>
        {effect(preview.review) && <p className="subtle break-words text-sm">{effect(preview.review)}</p>}
        {stage.changed?.[preview.eventId] && <ReviewChangeList changes={stage.changed[preview.eventId]}/>}
        <details open={stage.previews.length <= 3 || undefined}><summary className="cursor-pointer text-sm">原值、新值与来源</summary><div className="mt-2"><CandidateReviewBody preview={{ command: preview.command, review: preview.review, expires_at: preview.expiresAt ?? "" }}/></div></details>
      </li>)}</ol>}
      {stage.failures.length > 0 && <div role="alert" className="space-y-1 text-sm"><p>以下 {stage.failures.length} 项未能生成预览，不在本次保存内，可在各自的卡片上办理：</p><ul className="list-disc pl-5">{stage.failures.map(failure => <li key={failure.eventId} className="break-words">{name(failure.eventId)}：{failure.message}</li>)}</ul></div>}
      <p className="subtle text-xs">每项各自保存、各有记录；某一项未保存不影响其他项。预览 10 分钟内有效，过期后保存时会先重新核对，内容没变就直接保存。</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={disabled || !stage.previews.length} onClick={() => void save(stage.previews, stage.failures)}>{changedCount ? `看过变化，确认保存 ${stage.previews.length} 项` : `确认保存 ${stage.previews.length} 项`}</Button>
        <Button size="sm" variant="ghost" onClick={() => setStage(null)}>先不保存</Button>
      </div>
    </>}
    {stage?.kind === "rechecking" && <p role="status" className="subtle">预览已过期，正在重新核对 {stage.previews.length} 项…</p>}
    {stage?.kind === "saving" && <p role="status" className="subtle">正在逐项保存 {stage.previews.length} 项…</p>}
    {stage?.kind === "result" && <>
      <p role="status">已保存 {stage.result.adopted} 项{stage.result.items.length > stage.result.adopted ? `，另有 ${stage.result.items.length - stage.result.adopted} 项未保存` : ""}。</p>
      {stage.unsaved > 0 && <p className="text-sm">其中 {stage.unsaved} 项在保存时确认已过期，重新核对后内容有变化，没有保存，请在下方卡片上重新核对。</p>}
      {stage.result.items.length > stage.result.adopted && <ul className="list-disc space-y-1 pl-5 text-sm">{stage.result.items.filter(entry => entry.status !== "adopted").map(entry => <li key={entry.event_id} className="break-words">{name(entry.event_id)}：{statusNames[entry.status]}{entry.error ? `，${entry.error.message}` : ""}</li>)}</ul>}
      <Button size="sm" variant="ghost" onClick={() => setStage(null)}>收起</Button>
    </>}
  </section>;
}
