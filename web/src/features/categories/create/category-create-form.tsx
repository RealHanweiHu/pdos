"use client";

import { formatMoment } from "@/lib/format-time";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { PencilSimple } from "@phosphor-icons/react";
import { PaiComposer } from "@/features/xiaopai/composer";
import { adoptRecommendedTemplates, templateNotice } from "@/lib/default-process-template";
import { CategoryMetadataEditor } from "../category-metadata-editor";
import { cleanChanges } from "./draft-fields";
import { DraftMaterials, SourceList } from "./draft-materials";
import type { AgentSkill } from "@/lib/agent-skills";
import type { RequestedSkill } from "@/lib/run-start-intent";
import styles from "./draft-review.module.css";
import { Button } from "@/components/ui/button";
import { groupKeys, groupNames, personalApi, RequestRejected, selectedInput } from "./contracts";
import type { Api, CategoryCandidate, CategoryConfirmationDraft, CategoryCreateDTO, CategoryPreview, CreatedCategory, DraftChange, HumanEdits, WorkingCopy, Groups } from "./contracts";

/** The preview appears below a long draft; bring the confirm step into view once, when it mounts. */
const revealPreview = (node: HTMLElement | null) => { node?.scrollIntoView?.({ block: "nearest", behavior: "smooth" }); };

export function CategoryCreateForm({ candidate, runId, disabled = false, api = personalApi, onCreated, onResearch, chat, onSavedEdits, archived = false, principalId, draft, onDraftChange }: {
  candidate: CategoryCandidate; runId: string; disabled?: boolean; api?: Api;
  onCreated: (category: CreatedCategory) => void;
  onResearch?: (edits: HumanEdits, skills: RequestedSkill[]) => Promise<void>;
  archived?: boolean; onSavedEdits?: (copy: WorkingCopy) => void; principalId?: string;
  chat?: { target: HTMLElement; value: string; onChange: (value: string) => void; onStop?: () => void;
    onSend: (message: string, edits: HumanEdits, skills: RequestedSkill[]) => Promise<void> };
  draft?: CategoryConfirmationDraft; onDraftChange?: (draft: CategoryConfirmationDraft | null) => void;
}) {
  const restored = !archived && draft?.request.prepared_by_run_id === runId && draft?.request.candidate_digest === candidate.candidate_digest ? draft : undefined;
  const storageKey = principalId ? `pdos:category-edits:${principalId}:${runId}:${candidate.candidate_digest}` : null;
  const [savedCopy, setSavedCopy] = useState(candidate.working_copy);
  const [initialEdits] = useState(() => {
    if (restored) return restored.request.human_edits;
    if (!storageKey) return candidate.working_copy?.edits;
    try {
      const local = JSON.parse(sessionStorage.getItem(storageKey) ?? "null") as (HumanEdits & { revision?: number }) | null;
      if (local && (local.revision ?? 0) === (candidate.working_copy?.revision ?? 0) && typeof local.name === "string" && typeof local.purpose === "string" &&
        Array.isArray(local.changes) && local.changes.every(c => c && ["knowledge","parameters"].includes(c.group) &&
          Number.isInteger(c.index) && typeof c.field === "string" && (c.value === null || typeof c.value === "string" ||
          Array.isArray(c.value) && c.value.every(v => typeof v === "string")))) return local;
    } catch { /* The draft is still editable without browser storage. */ }
    return candidate.working_copy?.edits;
  });
  const [name, setName] = useState(initialEdits?.name ?? candidate.input.name);
  const [purpose, setPurpose] = useState(initialEdits?.purpose ?? candidate.input.purpose);
  const [changes, setChanges] = useState<DraftChange[]>(initialEdits?.changes ?? []);
  const [editing, setEditing] = useState(false);
  const [edited, setEdited] = useState(false);
  const [chatError, setChatError] = useState("");
  function remember(edits: HumanEdits) {
    setEdited(false);
    if (storageKey) try { sessionStorage.setItem(storageKey, JSON.stringify({ ...edits, revision: savedCopy?.revision ?? 0 })); } catch { /* In-memory editing remains available. */ }
  }
  function updateField(change: DraftChange) {
    const next = [...changes.filter(c => !(c.group === change.group && c.index === change.index && c.field === change.field)), change];
    setChanges(next); remember({ name, purpose, changes: next });
  }
  function humanEdits(forCreation: boolean): HumanEdits {
    const normalized = cleanChanges(changes, candidate.input.groups).filter(c => !forCreation || selected[c.group]);
    return { name: name.trim(), purpose: purpose.trim(), ...(normalized.length ? { changes: normalized } : {}) };
  }
  const [selected, setSelected] = useState<Record<keyof Groups, boolean>>(() => ({
    knowledge: restored ? restored.request.groups.knowledge.length > 0 : candidate.input.groups.knowledge.length > 0,
    parameters: restored ? restored.request.groups.parameters.length > 0 : candidate.input.groups.parameters.length > 0,
    snapshot_refs: restored ? restored.request.groups.snapshot_refs.length > 0 : candidate.input.groups.snapshot_refs.length > 0,
  }));
  const [deidentified, setDeidentified] = useState(!!restored);
  const [allowXiaopai, setAllowXiaopai] = useState(restored?.request.allow_xiaopai === true);
  const [preview, setPreview] = useState<CategoryPreview | null>(restored?.preview ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [attempted, setAttempted] = useState(restored?.attempted ?? false);
  const [hasRequest, setHasRequest] = useState(!!restored);
  const [rejected, setRejected] = useState(restored?.rejected ?? false);
  const [created, setCreated] = useState<CreatedCategory | null>(null);
  const request = useRef<CategoryCreateDTO | null>(restored?.request ?? null);
  const lock = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const frozen = busy || hasRequest;

  async function saveDraft() {
    if (lock.current || frozen || disabled) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const copy = await api<WorkingCopy>(`v1/personal/agent-runs/${runId}/category-draft-edits`, {
        candidate_digest: candidate.candidate_digest, expected_revision: savedCopy?.revision ?? 0, human_edits: humanEdits(false),
      });
      if (!copy.edits || !Number.isSafeInteger(copy.revision)) throw new Error("草案保存结果尚未核对，请重试。");
      if (active.current) {
        setSavedCopy(copy); onSavedEdits?.(copy); setEdited(true); setEditing(false);
        if (storageKey) try { sessionStorage.removeItem(storageKey); } catch { /* Saved on the server. */ }
      }
    } catch (failure) { if (active.current) setError(failure instanceof Error ? failure.message : "修改尚未保存。"); }
    finally { lock.current = false; if (active.current) setBusy(false); }
  }

  async function review() {
    if (lock.current || disabled || archived || !deidentified) return;
    lock.current = true; setBusy(true); setError("");
    try {
      if (!request.current) {
        const edits = humanEdits(true);
        request.current = { ...selectedInput(candidate, selected), deidentified_confirmed: true,
          ...(allowXiaopai ? { allow_xiaopai: true } : {}), idempotency_key: crypto.randomUUID(),
          prepared_by_run_id: runId, candidate_digest: candidate.candidate_digest,
          ...((edits.changes || edits.name !== candidate.input.name || edits.purpose !== candidate.input.purpose) ? { human_edits: edits } : {}) };
        setHasRequest(true);
        onDraftChange?.({ request: request.current, preview: null, attempted: false, rejected: false });
      }
      const result = await api<CategoryPreview>("v1/categories/preview", request.current);
      if (!active.current) return;
      if (!result.confirmation_token || !result.payload || !result.expires_at) throw new Error("服务器未返回完整确认预览，请重试。");
      request.current = { ...request.current, confirmation_token: result.confirmation_token };
      setPreview(result);
      onDraftChange?.({ request: request.current, preview: result, attempted: false, rejected: false });
    } catch (failure) { setError(failure instanceof Error ? failure.message : "预览暂不可用。"); }
    finally { lock.current = false; setBusy(false); }
  }

  async function create() {
    if (lock.current || disabled || archived || !preview || !request.current?.confirmation_token) return;
    lock.current = true; setBusy(true); setError(""); setAttempted(true); setRejected(false);
    onDraftChange?.({ request: request.current, preview, attempted: true, rejected: false });
    try {
      const result = await api<{ subject_id: string; id?: string; continuation_state?: string }>("v1/categories", request.current);
      if (!active.current) return;
      if (!result.subject_id) throw new Error("没能确认是否创建成功，请再试一次，不会重复创建。");
      const category = { id: result.subject_id, name: request.current.human_edits?.name ?? request.current.name, purpose: request.current.human_edits?.purpose ?? request.current.purpose,
        ...(result.id ? { receiptId: result.id } : {}), ...(result.continuation_state ? { continuationState: result.continuation_state } : {}) };
      // P254: the recommended process template comes with the category; best effort, the
      // administrators' reminder covers a miss.
      const notice = await adoptRecommendedTemplates(api, category.id).then(templateNotice, () => "研发流程模板没有启用成功，可在设置 → 研发流程模板里一键启用。");
      if (!active.current) return;
      Object.assign(category, { templateNotice: notice });
      setCreated(category);
      if (storageKey) try { sessionStorage.removeItem(storageKey); } catch { /* Category is already saved. */ }
      onDraftChange?.(null);
      onCreated(category);
    } catch (failure) {
      setRejected(failure instanceof RequestRejected);
      setError(failure instanceof Error ? failure.message : "创建没有完成，请再试一次，不会重复创建。");
      if (active.current && request.current) onDraftChange?.({ request: request.current, preview, attempted: true, rejected: failure instanceof RequestRejected });
    }
    finally { lock.current = false; setBusy(false); }
  }

  async function askPai(action: "chat" | "research") {
    if (lock.current || disabled || (action === "research" && frozen) || (action === "chat" && !chat?.value.trim())) return;
    lock.current = true; setBusy(true); setError("");
    setChatError("");
    try {
      const { items } = await api<{ items: AgentSkill[] }>("v1/personal/agent-skills");
      const keys = action === "research" || candidate.snapshots.length ? ["category_framing", "public_research"] : ["category_framing"];
      const skills = keys.flatMap(key => {
        const skill = items.find(item => item.skill_key === key && item.available && item.enabled);
        if (!skill?.skill_version || !skill.skill_digest) {
          if (action === "research") throw new Error("当前所需的小Pai技能尚未启用，请管理员核对。");
          return [];
        }
        return [{ key, version: skill.skill_version, digest: skill.skill_digest }];
      });
      if (!active.current) return;
      if (action === "chat") await chat?.onSend(chat.value.trim(), humanEdits(false), skills);
      else await onResearch?.(humanEdits(false), skills);
    } catch (failure) {
      if (active.current) (action === "chat" ? setChatError : setError)(failure instanceof Error ? failure.message : "消息未能发送，请重试。");
    }
    finally { lock.current = false; if (active.current) setBusy(false); }
  }

  if (created) return <section className="panel space-y-3">
    <p role="status">品类「{created.name}」已创建。{created.continuationState === "awaiting_delivery" ? "品类已创建，小Pai 的后续通知稍后送达。" : ""}{created.templateNotice ? ` ${created.templateNotice}` : ""}</p>
    <CategoryMetadataEditor key={created.id} categoryId={created.id} api={api} embedded/>
    {created.receiptId && <details className="text-xs text-muted-foreground"><summary>创建记录</summary><p className="break-all">{created.receiptId}</p></details>}
    <Button asChild variant="outline"><a href={`/?area=category&category=${created.id}`}>进入已创建品类</a></Button>
  </section>;

  const sources = candidate.snapshots.map(snapshot => ({
    ...snapshot,
    ...candidate.public_sources?.find(source => source.read_call_id === snapshot.read_call_id),
    ...preview?.candidate?.sources.find(source => source.read_call_id === snapshot.read_call_id),
  }));
  const skill = candidate.source.skill as { version?: string; digest?: string } | undefined;
  return <section className={styles.review} aria-label="请确认这条品类草案">
    <div className={styles.editTools}>
      {editing
        ? <Button type="button" size="sm" disabled={frozen || disabled || !name.trim() || !purpose.trim()} onClick={() => void saveDraft()}>保存草案修改</Button>
        : <Button type="button" size="icon" variant="ghost" aria-label="编辑草案" title="编辑草案" disabled={frozen || disabled}
            onClick={() => { setEdited(false); setEditing(true); }}><PencilSimple aria-hidden="true" /></Button>}
      {!editing && !frozen && (name !== (savedCopy?.edits.name ?? candidate.input.name) || purpose !== (savedCopy?.edits.purpose ?? candidate.input.purpose)) &&
        <Button type="button" size="sm" variant="outline" disabled={disabled || !name.trim() || !purpose.trim()} onClick={() => void saveDraft()}>保存草案修改</Button>}
    </div>
    {edited && !editing && !frozen && <p role="status" className={styles.muted}>草案修改已保存。</p>}
    {chat && createPortal(<PaiComposer recovery={chatError && <p role="alert">{chatError}</p>} value={chat.value} onChange={chat.onChange} onSubmit={() => void askPai("chat")}
      placeholder="询问这份草案，或告诉小Pai想改哪里…" disabled={disabled || busy} sendDisabled={!name.trim() || !purpose.trim()}
      tools={chat.onStop && <Button type="button" size="sm" variant="ghost" disabled={disabled || busy} onClick={chat.onStop}>停止当前运行</Button>} />, chat.target)}
    <fieldset disabled={frozen || disabled} className={styles.fields}>
      <label>品类名称<input required maxLength={160} value={name} onChange={event => { setName(event.target.value); remember({name:event.target.value, purpose, changes}); }}/></label>
      <label>主要场景<textarea required rows={2} value={purpose} onChange={event => { setPurpose(event.target.value); remember({name, purpose:event.target.value, changes}); }}/></label>
    </fieldset>
    <DraftMaterials candidate={candidate} sources={sources} disabled={disabled || frozen} editing={editing && !frozen} changes={changes} onChange={updateField} onResearch={onResearch ? () => void askPai("research") : undefined}/>
    {archived ? <p className={styles.muted}>原运行已结束。你可以保存草案修改，也可以让小Pai据此起草新的待确认版本。</p> : <div className={styles.save}><fieldset disabled={frozen || disabled}><legend>随品类一起保存</legend>
      <div className={styles.choices}>{groupKeys.map(group => <label key={group} className={styles.check}>
        <input type="checkbox" checked={selected[group]} disabled={!candidate.input.groups[group].length}
          onChange={e => setSelected(old => ({ ...old, [group]: e.target.checked }))}/>
        {groupNames[group]}（{candidate.input.groups[group].length}）</label>)}</div>
    </fieldset>
    <div className={styles.permissions}>
      <label className={styles.check}><input type="checkbox" checked={deidentified} disabled={frozen || disabled}
        onChange={e => setDeidentified(e.target.checked)} />我已核对内容，已去除客户和个人身份信息，可以分享给品类成员。</label>
      <label className={styles.check}><input type="checkbox" checked={allowXiaopai} disabled={frozen || disabled}
        onChange={e => setAllowXiaopai(e.target.checked)} />允许小Pai读取和维护品类资料。需要确认的操作仍由我决定，授权可随时收回。</label>
    </div></div>}
    {error && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}
    {disabled && <p role="status" className={styles.muted}>当前暂不能采用，请核对所选运行状态。</p>}
    {!archived && preview && <section className={styles.preview} ref={revealPreview}><h3>确认创建内容</h3>
      <h4>{preview.payload.name}</h4><p>{preview.payload.purpose}</p>
      <p>{groupKeys.map(group => groupNames[group] + " " + preview.groups[group].selected_count + " 项").join(" · ")}</p>
      <p>你的权限：创建后你是品类负责人，可管理本品类的型号与立项提案，并为同事授权。</p>
      <p>小Pai权限：{preview.allow_xiaopai ? "随创建一并授予（可随时收回）" : "不授予"}</p>
      {preview.candidate && preview.candidate.sources.length > 0 && <><h4>随草案保存的来源</h4><SourceList sources={preview.candidate.sources}/></>}
      <p className={styles.muted}>确认后会同时启用小Pai 按品类推荐的研发流程模板（新品与派生，需租户管理员身份），之后可在设置里更换。</p>
      <p className={styles.muted}>请在 {formatMoment(preview.expires_at)} 前确认。</p>
    </section>}
    {!archived && <div className={styles.actions}>{preview
      ? <Button type="button" disabled={busy || disabled} onClick={() => void create()}>{busy ? "正在创建…" : attempted ? "再试一次" : "确认创建品类"}</Button>
      : <Button type="button" disabled={busy || disabled || !deidentified || !name.trim() || !purpose.trim()}
        onClick={() => void review()}>{busy ? "正在核对…" : hasRequest ? "再试一次" : "预览并创建"}</Button>}
      {hasRequest && !busy && (!attempted || rejected) && <Button type="button" variant="ghost" onClick={() => {
        request.current = null; setHasRequest(false); setPreview(null); setError(""); setAttempted(false); setRejected(false);
        onDraftChange?.(null);
      }}>返回修改</Button>}
    </div>}
    <details className={styles.record}><summary>查看起草记录</summary><dl className={styles.facts}>
      <div><dt>起草人</dt><dd>小Pai</dd></div>
      <div><dt>运行编号</dt><dd>{runId}</dd></div><div><dt>草案校验码</dt><dd>{candidate.candidate_digest}</dd></div>
      {typeof candidate.source.model_call_id === "string" && <div><dt>起草编号</dt><dd>{candidate.source.model_call_id}</dd></div>}
      {skill?.digest && <div><dt>版本校验码</dt><dd>{skill.digest}</dd></div>}
      {sources.map((source, i) => <div key={i}><dt>来源记录 {i + 1}</dt><dd>{String(source.read_call_id ?? "")}</dd></div>)}
    </dl></details>
  </section>;
}
