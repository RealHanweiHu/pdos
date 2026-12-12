"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { SourceLinePicker, useProductSources } from "@/components/ui/source-line-picker";
import type { QualitySource } from "@/lib/build-quality-loop-view";
import { makeCategoryCommand, makeCommand, previewCommand, submitPrepared, type PreparedCommand } from "@/lib/named-command";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import type { TeamView } from "@/lib/project-team";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import { NamedCommandReview } from "./named-command-review";

type Item = { kind: string; id: string; revision: number; title: string };
type Blocker = { kind: "restricted" }
  | { kind: "build"; id: string; title: string }
  | { kind: "test_run"; id: string; title: string; status: "planned" | "running"; build_id: string; request_id: string };
type Offer = { operation: string; payload: { title: string; lesson: string; sources: QualitySource[] } };
type Review = { category_revision: number; product_revision: number; revision: number; status: string; items: Item[]; blockers: Blocker[]; closure: { receipt_id: string; reason: string; dispositions: (Choice & Pick<Item, "kind" | "id">)[] } | null; knowledge_candidates: Offer[] };
type Choice = { action: string; reason: string; follow_up_owner_id?: string };
const labels: Record<string, string> = { task: "任务", wait: "外部等待", issue: "项目问题", quality_issue: "质量问题", capa: "CAPA", ecn: "工程变更" };

function Citations({ api, productId, label, chosen, onChange }: {
  api: WorkspaceTransport; productId: string; label: string; chosen: QualitySource[]; onChange: (next: QualitySource[]) => void;
}) {
  const documents = useProductSources(api, productId);
  return <>{documents.error && <p role="status">{documents.error}</p>}
    <SourceLinePicker label={label} sources={documents.sources} chosen={chosen} onChange={onChange} /></>;
}

export function ProjectCloseReview({ api, categoryId, productId, team, canManage, onSaved }: {
  api: WorkspaceTransport; categoryId: string; productId: string; team: TeamView; canManage: boolean; onSaved: () => Promise<void>;
}) {
  const [review, setReview] = useState<Review>();
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [owner, setOwner] = useState(""), [reason, setReason] = useState("");
  const [prepared, setPrepared] = useState<PreparedCommand>();
  const [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const [adopted, setAdopted] = useState<string[]>([]);
  const [lesson, setLesson] = useState("");
  const [lessonSources, setLessonSources] = useState<QualitySource[]>([]);
  const [offerSources, setOfferSources] = useState<Record<number,QualitySource[]>>({});
  const project = team.project;
  const people = [...team.members.filter(x => x.active_person), ...(team.candidates || [])]
    .filter((x, i, all) => x.grant === "write" && all.findIndex(y => y.principal_id === x.principal_id) === i);
  const load = async () => {
    const data = await api<Review>(`v1/products/${productId}/projects/${project.id}/close-review`);
    setReview(data); setChoices({}); setPrepared(undefined);
  };
  const run = async (job: () => Promise<void>, refreshCloseOnConflict = false) => {
    if (busy) return;
    setBusy(true); setMessage("");
    try { await job(); } catch (error) {
      setMessage((error as Error).message);
      if (refreshCloseOnConflict && (error as { status?: number }).status === 409) {
        setPrepared(undefined);
        try { await load(); } catch { setReview(undefined); }
      }
    }
    finally { setBusy(false); }
  };
  const prepare = async (operation: string) => {
    if (!review) return;
    const base = { project_id: project.id, expected_project_revision: review.revision, reason };
    const payload = operation === "project.owner.transfer" ? { ...base, new_owner_id: owner }
      : { ...base, lessons: lesson.trim() ? [lesson.trim()] : [], lesson_sources: lesson.trim() ? lessonSources : [], dispositions: review.items.map(({ kind, id, revision }) => {
        const choice = choices[kind + id];
        return { kind, id, revision, ...choice, reason: choice.reason.trim() || undefined };
      }) };
    setPrepared(await previewCommand(api, makeCommand({ id: productId, revision: review.product_revision }, operation, payload, operation === "project.close" && lesson.trim() ? lessonSources.map(ref => ({artifact_id:ref.id, expected_revision:ref.revision})) : []), "T2"));
  };
  return <details onToggle={e => { if (e.currentTarget.open) void run(load); }}>
    <summary>项目移交与关闭</summary>
    {message && <p role="status">{message}</p>}
    {review && <div className="space-y-3 py-3 text-sm">
      <p>{review.status === "closed" ? "项目已关闭" : `待逐项处置的工作有 ${review.items.length} 项`}</p>
      {review.blockers.length > 0 && <section aria-label="关闭前须结束的试制与测试">
        <p>项目暂不能关闭，请先办理以下试制或测试。</p>
        <ul>{review.blockers.map(row => {
          if (row.kind === "restricted") return <li key="restricted">还有不可见的试制或测试，请联系相关负责人结束试制、完成或作废测试。</li>;
          const isBuild = row.kind === "build";
          const href = projectWorkspaceHref(categoryId, productId, project.id, "builds", isBuild ? "start" : "launch");
          const target = new URLSearchParams({ build: isBuild ? row.id : row.build_id });
          if (!isBuild) { target.set("request", row.request_id); target.set("run", row.id); }
          const sameRequestRuns = !isBuild ? review.blockers.filter(b => b.kind === "test_run" && b.request_id === row.request_id) : [];
          const runOrdinal = sameRequestRuns.length > 1 ? sameRequestRuns.findIndex(b => b.kind === "test_run" && b.id === row.id) + 1 : 0;
          return <li key={row.kind + row.id}>
            {isBuild ? "试制" : row.status === "planned" ? "待开始测试" : "进行中测试"} · {row.title}
            {runOrdinal > 0 && `（运行 ${runOrdinal}）`}{" · "}
            <a className="text-primary underline" href={`${href}&${target}`}>{isBuild ? "结束试制" : "作废测试"}</a>
          </li>;
        })}</ul>
      </section>}
      {review.closure && <div>
        <p>关闭理由 · {review.closure.reason}</p>
        <ul>{review.closure.dispositions.map(d => <li key={d.kind+d.id}>
          {labels[d.kind]} · {review.items.find(i => i.kind === d.kind && i.id === d.id)?.title || "已处置工作项"}
          {" · "}{d.action === "cancel" ? "已取消" : d.action === "sustaining" ? "已转持续工程" : "跟进人 " + (people.find(p => p.principal_id === d.follow_up_owner_id)?.name || "指定成员")}
          {d.reason && ` · ${d.reason}`}
        </li>)}</ul>
      </div>}
      {review.status !== "closed" && !canManage && !!review.items.length && <ul>
        {review.items.map(item => <li key={item.kind+item.id}>{labels[item.kind]} · {item.title}</li>)}
      </ul>}
      {review.status !== "closed" && canManage && !prepared && <fieldset disabled={busy} className="space-y-3">
        <label>办理理由 <input value={reason} onChange={e => setReason(e.target.value)} /></label>
        <div><label>新负责人 <select value={owner} onChange={e => setOwner(e.target.value)}><option value="">选择成员</option>
          {people.filter(x => x.principal_id !== project.owner_id).map(x => <option key={x.principal_id} value={x.principal_id}>{x.name}</option>)}
        </select></label> <Button size="sm" variant="outline" disabled={!owner || !reason.trim()} onClick={() => void run(() => prepare("project.owner.transfer"))}>核对移交</Button></div>
        {review.items.map(item => {
          const key = item.kind + item.id, choice = choices[key] ?? { action: "", reason: "" };
          const change = (delta: Partial<Choice>) => setChoices(old => ({ ...old, [key]: { ...choice, ...delta } }));
          return <fieldset key={key} className="space-y-1 rounded border p-2">
            <legend>{labels[item.kind]} · {item.title}</legend>
            <label>处置 <select value={choice.action} onChange={e => change({ action: e.target.value, follow_up_owner_id: undefined })}>
              <option value="">选择处置</option><option value="sustaining">转持续工程</option><option value="follow_up">具名跟进</option><option value="cancel">取消</option>
            </select></label>
            {choice.action === "follow_up" && <label>跟进人 <select value={choice.follow_up_owner_id ?? ""} onChange={e => change({ follow_up_owner_id: e.target.value })}><option value="">选择成员</option>{people.map(x => <option key={x.principal_id} value={x.principal_id}>{x.name}</option>)}</select></label>}
            <label>{choice.action === "cancel" ? "取消理由" : "处置说明（可选）"} <input value={choice.reason} onChange={e => change({ reason: e.target.value })}/></label>
          </fieldset>;
        })}
        <label>结项经验（可选） <textarea value={lesson} onChange={e => setLesson(e.target.value)} /></label>
        {lesson.trim() && <Citations api={api} productId={productId} label="结项经验原文" chosen={lessonSources} onChange={setLessonSources}/>}
        <Button size="sm" disabled={review.blockers.length > 0 || !!lesson.trim() && !lessonSources.length || !reason.trim() || review.items.some(x => {
          const c = choices[x.kind+x.id]; return !c?.action || (c.action === "cancel" && !c.reason.trim()) || (c.action === "follow_up" && !c.follow_up_owner_id);
        })} onClick={() => void run(() => prepare("project.close"), true)}>核对项目关闭</Button>
      </fieldset>}
      {prepared && <NamedCommandReview prepared={prepared} busy={busy} onCancel={() => setPrepared(undefined)} onConfirm={() => void run(async () => {
        await submitPrepared(api, prepared, "project"); await load(); await onSaved(); setMessage("已办理。");
      }, prepared.command.operation === "project.close")}><p>{prepared.command.operation === "project.close" ? "关闭项目并暂停项目自动化" : "移交项目负责人"} · {reason}</p></NamedCommandReview>}
      {review.knowledge_candidates.map((offer, index) => <div key={index}><strong>{offer.payload.title}</strong><p>{offer.payload.lesson}</p>
        {offer.payload.sources.length === 0 && <Citations api={api} productId={productId} label="为这条经验选择依据原文" chosen={offerSources[index] || []} onChange={next => setOfferSources(old => ({...old,[index]:next}))}/>}
        <Button size="sm" variant="outline" disabled={busy || adopted.includes(String(index)) || !(offer.payload.sources.length || offerSources[index]?.length)} onClick={() => void run(async () => {
          const input = makeCategoryCommand({ id: categoryId, revision: review.category_revision }, offer.operation, {...offer.payload, sources: offer.payload.sources.length ? offer.payload.sources : offerSources[index]});
          const fixed = await api<{required_source_read_set: typeof input.source_read_set}>("v1/experience/inputs", input);
          await api<{id:string}>("v1/commands", { ...input, source_read_set: fixed.required_source_read_set });
          setAdopted(old => [...old,String(index)]); setMessage("已保存知识候选。");
        })}>保存为知识候选</Button></div>)}
    </div>}
  </details>;
}
