"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { NamedCommandReview } from "@/features/projects/named-command-review";
import { makeCommand, previewCommand, submitPrepared, type PreparedCommand } from "@/lib/named-command";
import type { WorkspaceTransport } from "@/lib/workspace-api";

type Home = { project_id: string | null; items: { id: string; kind: string; title?: string; reason?: string; follow_up_owner_id?: string; follow_up_owner_name?: string }[] };
const names: Record<string,string> = { task:"任务", wait:"等待", issue:"项目问题", quality_issue:"质量问题", capa:"CAPA", ecn:"工程变更", feedback:"现场反馈" };

export function Sustaining({ api, product, feedback }: { api: WorkspaceTransport; product: { id: string; revision: number }; feedback?: { id: string; revision: number; title: string } }) {
  const [home,setHome] = useState<Home>(), [reason,setReason] = useState("");
  const [prepared,setPrepared] = useState<PreparedCommand>(), [busy,setBusy] = useState(false), [message,setMessage] = useState("");
  const root = `v1/products/${product.id}`;
  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setMessage("");
    try { await action(); } catch (e) { setMessage((e as Error).message); } finally { setBusy(false); }
  };
  const load = async () => setHome(await api<Home>(root + "/sustaining"));
  const preview = async () => {
    const command = feedback && home?.project_id ? makeCommand(product,"quality.issue.from_feedback",{
      feedback:{ id:feedback.id, revision:feedback.revision }, reason,
    }) : makeCommand(product,"project.sustaining.open",{reason});
    if (command.operation === "quality.issue.from_feedback") {
      const material= await api<{required_source_read_set: typeof command.source_read_set}>(root+"/field-feedback/inputs",command);
      command.source_read_set=material.required_source_read_set;
    }
    setPrepared(await previewCommand(api,command,"T1"));
  };
  return <details onToggle={e => { if(e.currentTarget.open) void run(load); }}>
    <summary>型号持续工程与售后</summary>
    {message && <p role="status">{message}</p>}
    {home && <div className="space-y-2 py-2 text-sm">
      {home.project_id && (home.items.length ? <ul>{home.items.map(item => <li key={item.kind+item.id}>{names[item.kind]} · {item.title || item.id}{item.follow_up_owner_id && ` · 跟进人 ${item.follow_up_owner_name || item.follow_up_owner_id}`}{item.reason && ` · ${item.reason}`}</li>)}</ul> : <p>当前没有待跟进事项。</p>)}
      {!prepared && (!home.project_id || feedback) && <div>
        <label>办理理由 <input value={reason} onChange={e => setReason(e.target.value)}/></label>
        <Button size="sm" variant="outline" disabled={busy || !reason.trim()} onClick={() => void run(preview)}>
          {home.project_id ? "将选中反馈立为质量问题" : "开启型号持续工程"}
        </Button>
      </div>}
      {prepared && <NamedCommandReview prepared={prepared} busy={busy} onCancel={() => setPrepared(undefined)} onConfirm={() => void run(async () => {
        const kind=prepared.command.operation === "quality.issue.from_feedback" ? "quality_issue" : "project";
        const receipt=await submitPrepared(api,prepared,kind);
        setPrepared(undefined); await load(); setMessage(`已办理，回执 ${receipt.id}`);
      })}><p>{prepared.command.operation === "quality.issue.from_feedback" ? feedback?.title : "开启型号持续工程"}</p></NamedCommandReview>}
    </div>}
  </details>;
}
