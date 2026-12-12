"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useNamedAction } from "@/features/d47/use-named-action";
import { NamedCommandReview } from "@/features/projects/named-command-review";
import { makeCommand } from "@/lib/named-command";
import { formatMoment } from "@/lib/format-time";
import type { ProjectApi } from "@/lib/project-plan-view";

type Props = {
  api: ProjectApi; product: { id: string; revision: number }; projectId: string;
  kind: "release_package" | "release_decision" | "manufacturing_baseline" | "manufacturing_publication";
  id: string; revision: number; label: string; onSaved: () => Promise<unknown>;
};

export function terminalState(value: unknown) {
  return value === "retired" ? "已退役" : value === "withdrawn" ? "已撤回" : null;
}

export function DispositionNote({ value }: { value: unknown }) {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (!terminalState(record.state) || typeof record.reason !== "string" ||
      typeof record.actor_id !== "string" || typeof record.recorded_at !== "string") return null;
  return <p className="text-sm">{terminalState(record.state)} · {record.reason}<br/>
    {typeof record.actor_name === "string" && record.actor_name.trim() ? `办理人 ${record.actor_name.trim()}` : "已具名办理"} · <time dateTime={record.recorded_at}>{formatMoment(record.recorded_at, { form: "long" })}</time>
  </p>;
}

export function ReleaseDisposition({ api, product, projectId, kind, id, revision, label, onSaved }: Props) {
  const [reason, setReason] = useState("");
  const [choice, setChoice] = useState("withdraw");
  const action = useNamedAction(api);
  return <details className="space-y-2 text-sm">
    <summary className="cursor-pointer">撤回或退役{label}</summary>
    <fieldset className="space-y-2" disabled={action.busy || !!action.prepared}>
      {(kind === "release_decision" || kind === "manufacturing_publication") &&
        <p>由原签署人或具备该版本同专业签署资格的人员核对并签批。</p>}
      <label>处置方式<select value={choice} onChange={e => setChoice(e.target.value)}>
        <option value="withdraw">撤回</option><option value="retire">退役</option>
      </select></label>
      <label>处置理由<textarea maxLength={4000} value={reason} onChange={e => setReason(e.target.value)}/></label>
      <Button type="button" variant="outline" disabled={!reason.trim()} onClick={() => void action.start(
        () => makeCommand(product, "release.lifecycle.record", {
          project_id: projectId, kind, id, revision, action: choice, reason: reason.trim(),
        }), "T2")}>核对处置</Button>
    </fieldset>
    {action.error && <p role="alert">{action.error}</p>}
    {action.notice && <p role="status">{action.notice}</p>}
    {action.prepared && <NamedCommandReview prepared={action.prepared} busy={action.busy}
      onCancel={action.cancel} onConfirm={() => void action.confirm("release_disposition", "处置已保存。", onSaved)}>
      <p>{choice === "withdraw" ? "撤回" : "退役"}{label} · {reason.trim()}</p>
    </NamedCommandReview>}
  </details>;
}
