"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useNamedAction } from "@/features/d47/use-named-action";
import { NamedCommandReview } from "@/features/projects/named-command-review";
import { makeCommand } from "@/lib/named-command";
import type { ProjectApi } from "@/lib/project-plan-view";
import type { FollowupData } from "./lib/build-quality-followup-view";

type Person = { id: string; name: string; can_write: boolean };
type Props = { api: ProjectApi; product: { id: string; revision: number }; data: FollowupData; onSaved: () => Promise<unknown> };

export function CapaDisposition({ api, product, data, onSaved }: Props) {
  const [selected, setSelected] = useState("");
  const [person, setPerson] = useState("");
  const [reason, setReason] = useState("");
  const [people, setPeople] = useState<Person[]>([]);
  const action = useNamedAction(api);
  const { setError } = action;
  const pending = data.actions.filter(a => !a.completion);
  const chosen = pending.find(a => a.action_id === selected);
  const projectId = data.issue.project_id;
  useEffect(() => {
    if (!selected || typeof projectId !== "string") return;
    let active = true;
    api<{ members: Person[] }>(`v1/products/${product.id}/project-work?project_id=${projectId}`)
      .then(value => { if (active) setPeople(value.members); })
      .catch(error => { if (active) setError((error as Error).message); });
    return () => { active = false; };
  }, [api, product.id, projectId, selected, setError]);
  return <details className="space-y-2 rounded-lg border border-border p-3 text-sm">
    <summary className="cursor-pointer">改派措施或无需措施关闭</summary>
    <fieldset className="space-y-2" disabled={action.busy || !!action.prepared}>
      <label>处置事项<select value={selected} onChange={e => { setSelected(e.target.value); setPerson(""); }}>
        <option value="">无需措施，关闭问题</option>
        {pending.map(a => <option key={a.action_id} value={a.action_id}>改派 · {a.label}</option>)}
      </select></label>
      {chosen && <label>新执行人<select value={person} onChange={e => setPerson(e.target.value)}>
        <option value="">选择成员</option>{people.filter(p => p.can_write && p.id !== chosen.executor_id &&
          (data.issue.visibility !== "private" || p.id === data.issue.owner_id))
          .map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select></label>}
      {!chosen && <p>关闭后保留历史措施和结论，由具名品质人员核对并签批。</p>}
      <label>理由<textarea maxLength={2000} value={reason} onChange={e => setReason(e.target.value)}/></label>
      <Button variant="outline" disabled={!reason.trim() || (!!chosen && !person)} onClick={() => void action.start(
        () => makeCommand(product, chosen ? "quality.capa.action.reassign" : "quality.issue.close_no_action", {
          issue_id: data.issue.issue_id, expected_issue_revision: data.issue.revision, reason: reason.trim(),
          ...(chosen ? { action_id: chosen.action_id, executor_id: person } : {}),
        }), chosen ? "T1" : "T2")}>核对处置</Button>
    </fieldset>
    {action.error && <p role="alert">{action.error}</p>}
    {action.notice && <p role="status">{action.notice}</p>}
    {action.prepared && <NamedCommandReview prepared={action.prepared} busy={action.busy}
      onCancel={action.cancel} onConfirm={() => void action.confirm("quality_issue", "问题处置已保存。", onSaved)}>
      <p>{chosen ? `将“${chosen.label}”改派给${people.find(p => p.id === person)?.name}` : "无需措施，关闭问题"} · {reason}</p>
    </NamedCommandReview>}
  </details>;
}
