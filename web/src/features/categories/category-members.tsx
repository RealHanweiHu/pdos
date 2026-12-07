"use client";

import { formatDay } from "@/lib/format-time";
import { useEffect, useRef, useState } from "react";
import { UsersThree, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { avatarStyle } from "@/components/ui/list-rows";
import type { browserApi } from "@/lib/browser-api";
import styles from "./category-home.module.css";

type Api = typeof browserApi;
export type CategoryMember = {
  id: string; name: string; owner: boolean; can_write: boolean; product_manager: boolean; expires_at: string | null;
};
export type CategoryMembersReading = {
  category_revision: number; can_manage: boolean; members: CategoryMember[]; candidates: { id: string; name: string }[];
};
export type MemberImpact = { principal_id: string; shared_originals: string[]; projects: string[]; open_tasks: number };
type Decision =
  | { kind: "add"; id: string; name: string; canWrite: boolean; productManager: boolean }
  | { kind: "role"; member: CategoryMember; productManager: boolean }
  | { kind: "revoke"; member: CategoryMember }
  | { kind: "access"; member: CategoryMember; canWrite: boolean };

export function memberSummary(members: CategoryMember[]) {
  const managers = members.filter(item => item.product_manager).length;
  return `${members.length} 人 · ${managers} 人可管理产品`;
}
export function decisionText(decision: Decision) {
  if (decision.kind === "revoke") return `收回后，${decision.member.name} 不能再读取或编辑本品类，也会立即看不到本品类的项目和其中分派给本人的任务；已写入的记录保留。`;
  if (decision.kind === "access") return decision.canWrite
    ? `${decision.member.name} 将可以编辑本品类资料，并在项目里新建和办理任务。`
    : `${decision.member.name} 将改为只读：仍能查看本品类的项目、任务和资料并发表评论，但不能新建或办理任务、不能上传资料。产品管理权限另行调整。`;
  if (decision.kind === "role") return decision.productManager
    ? `${decision.member.name} 将可以发起并直接批准立项，也可参与他人立项书的立项评审。`
    : `${decision.member.name} 将不能再发起或批准立项，仍保留现有的读写权限。`;
  return `${decision.name} 将${decision.canWrite ? "可以读取和编辑" : "只能读取"}本品类${decision.productManager ? "，并可发起与批准立项" : ""}。`;
}

/** What the owner should know before removing someone (D674), in plain sentences. */
export function impactLines(name: string, impact: MemberImpact, change: "revoke" | "read" | "write" = "revoke") {
  const lines: string[] = [];
  const files = impact.shared_originals;
  // Scan receipts bind the requester's grant, so any change to it (removal or the write flag) stales them.
  if (files.length) lines.push(`${name} 请求扫描的 ${files.length} 份共享资料（${files.slice(0, 3).join("、")}${files.length > 3 ? " 等" : ""}）会对所有人暂时不能引用${change === "revoke" ? "，重新加入也不会自动恢复" : ""}；需要时请在项目“文件 → 上传与管理”里重新请求扫描。`);
  if (change === "revoke" && impact.projects.length) lines.push(`${name} 会立即看不到这些项目：${impact.projects.join("、")}。`);
  if (change === "revoke" && impact.open_tasks) lines.push(`有 ${impact.open_tasks} 项分派给 ${name}、尚未完成的任务，建议先改派或请其交接。`);
  if (change === "read" && impact.open_tasks) lines.push(`有 ${impact.open_tasks} 项分派给 ${name}、尚未完成的任务，改为只读后无法继续办理，建议先改派。`);
  if (!lines.length) lines.push(change === "revoke" ? "没有受影响的共享资料、项目或进行中的任务。" : "没有受影响的共享资料或进行中的任务。");
  return lines;
}

/**
 * 品类成员（确认稿 P136）。授权与收回都是品类负责人本人的具名决定（T2），
 * 每次只在本人点第二次确认后提交；其他成员只读名单。
 */
export function CategoryMembersRow({ categoryId, api, initialData, deferFetch = false }: { categoryId: string; api: Api; initialData?: CategoryMembersReading | null; deferFetch?: boolean }) {
  const [fetchedReading, setReading] = useState<CategoryMembersReading | null>(null);
  const [failed, setFailed] = useState("");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const reading = fetchedReading ?? (version === 0 ? initialData ?? null : null);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [person, setPerson] = useState("");
  const [canWrite, setCanWrite] = useState(true);
  const [productManager, setProductManager] = useState(false);
  const [impact, setImpact] = useState<{ id: string; value: MemberImpact | null; error: string } | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  // Removal and a write-flag change both need the impact read before the decision (D674, D673).
  const revoking = decision?.kind === "revoke" || decision?.kind === "access" ? decision.member.id : null;
  useEffect(() => {
    if (!revoking) return;
    let live = true;
    api<MemberImpact>(`v1/categories/${categoryId}/members/${revoking}/impact`)
      .then(value => { if (live) setImpact({ id: revoking, value, error: "" }); })
      .catch(failure => { if (live) setImpact({ id: revoking, value: null, error: failure instanceof Error ? failure.message : "影响暂时读不回。" }); });
    return () => { live = false; };
  }, [api, categoryId, revoking]);
  const shownImpact = impact && impact.id === revoking ? impact : null;
  useEffect(() => {
    if (open) dialog.current?.showModal();
    else dialog.current?.close();
  }, [open]);
  useEffect(() => {
    if (version === 0 && (initialData || deferFetch)) return;
    let live = true;
    api<CategoryMembersReading>(`v1/categories/${categoryId}/members`)
      .then(value => { if (live) { setReading(value); setFailed(""); } })
      .catch(failure => { if (live) setFailed(failure instanceof Error ? failure.message : "品类成员暂时读不回。"); });
    return () => { live = false; };
  }, [api, categoryId, version, initialData, deferFetch]);

  async function decide() {
    if (!reading || !decision || busy) return;
    setBusy(true); setFailed("");
    const common = { expected_revision: reading.category_revision, idempotency_key: crypto.randomUUID(), decision: "批准" as const };
    try {
      if (decision.kind === "revoke") await api(`v1/categories/${categoryId}/members/revoke`, { ...common, principal_id: decision.member.id });
      else if (decision.kind === "access") await api(`v1/categories/${categoryId}/members`, { ...common, principal_id: decision.member.id, can_write: decision.canWrite, expires_at: decision.member.expires_at, product_manager: decision.member.product_manager });
      else if (decision.kind === "role") await api(`v1/categories/${categoryId}/members`, { ...common, principal_id: decision.member.id, can_write: decision.member.can_write, expires_at: decision.member.expires_at, product_manager: decision.productManager });
      else await api(`v1/categories/${categoryId}/members`, { ...common, principal_id: decision.id, can_write: decision.canWrite, product_manager: decision.productManager });
      setDecision(null); setPerson(""); setCanWrite(true); setProductManager(false);
    } catch (failure) { setFailed(failure instanceof Error ? failure.message : "未能办理，请刷新后重试。"); }
    finally { setBusy(false); setVersion(value => value + 1); }
  }

  if (!reading) return failed ? <p className={styles.accessNote} role="status">{failed}</p> : null;
  const chosen = reading.candidates.find(item => item.id === person);
  return <div className={styles.memberRow} role="group" aria-label="品类成员">
    <span className={styles.avatars}>{reading.members.slice(0, 6).map(member => <i key={member.id} className="workspace-avatar" style={avatarStyle(member.name)} title={`${member.name}${member.owner ? "（负责人）" : ""}`}>{member.name.slice(0, 1)}</i>)}{reading.members.length > 6 && <i className={styles.avatarMore}>+{reading.members.length - 6}</i>}</span>
    <span className={styles.memberSummary}>{memberSummary(reading.members)}</span>
    <button type="button" className={styles.inlineAction} onClick={() => setOpen(true)}><UsersThree size={13} aria-hidden="true"/>{reading.can_manage ? "管理成员" : "查看成员"}</button>
    <dialog ref={dialog} className={`${styles.metadataDialog} ${styles.membersDialog}`} aria-label="品类成员" onClose={() => { setOpen(false); setDecision(null); }}>
      <header className={styles.membersHead}>
        <h2>品类成员</h2>
        <Button size="icon" variant="ghost" aria-label="关闭品类成员" title="关闭" onClick={() => setOpen(false)}><X size={16} aria-hidden="true"/></Button>
      </header>
      <p className={styles.membersNote}>成员可以加入本品类的项目团队，在项目里使用本品类资料，在“知识”里查看本品类的规则和核实答案；“只读”成员只能查看和评论。品类页本身（规划、竞品、立项书）只对有产品管理权限的成员开放，产品经理可以直接创建品类并自主批准立项。</p>
      <ul className={styles.membersList}>
        {reading.members.map(member => <li key={member.id}>
          <span className={styles.memberName}>{member.name}</span>
          <span className={styles.memberTags}>
            {member.owner && <span>负责人</span>}
            {member.product_manager && <span>产品管理</span>}
            <span>{member.can_write ? "可编辑" : "只读"}</span>
            {member.expires_at && <span title="到期后自动失效">有效至 {formatDay(member.expires_at, { form: "long" })}</span>}
          </span>
          {reading.can_manage && !member.owner && <span className={styles.memberActions}>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDecision({ kind: "role", member, productManager: !member.product_manager })}>{member.product_manager ? "取消产品管理" : "设为产品管理"}</Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDecision({ kind: "access", member, canWrite: !member.can_write })}>{member.can_write ? "改为只读" : "改为可编辑"}</Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDecision({ kind: "revoke", member })}>收回</Button>
          </span>}
        </li>)}
      </ul>
      {reading.can_manage && <section className={styles.memberAdd} aria-label="添加成员">
        <h3>添加成员</h3>
        {reading.candidates.length === 0
          ? <p className={styles.membersNote}>工作区里的其他成员都已在本品类。需要新同事加入时，请管理员先在「设置 → 账户与邀请」开通账户。</p>
          : <>
            <label className={styles.memberField}>成员
              <select aria-label="选择要添加的成员" value={person} disabled={busy} onChange={event => { setPerson(event.target.value); setDecision(null); }}>
                <option value="">选择成员</option>
                {reading.candidates.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label>
            <label className={styles.memberField}>资料权限
              <select aria-label="资料权限" value={canWrite ? "write" : "read"} disabled={busy} onChange={event => { setCanWrite(event.target.value === "write"); setDecision(null); }}>
                <option value="write">可编辑</option>
                <option value="read">只读</option>
              </select>
            </label>
            <label className={styles.memberCheck}><input type="checkbox" checked={productManager} disabled={busy} onChange={event => { setProductManager(event.target.checked); setDecision(null); }}/>产品管理权限（可发起并直接批准立项）</label>
            <Button size="sm" variant="outline" disabled={busy || !chosen} onClick={() => chosen && setDecision({ kind: "add", id: chosen.id, name: chosen.name, canWrite, productManager })}>添加</Button>
          </>}
      </section>}
      {decision && <div className={styles.memberConfirm} role="group" aria-label="确认成员授权">
        <p>{decisionText(decision)}这是你作为品类负责人做的决定，可随时调整。</p>
        {(decision.kind === "revoke" || decision.kind === "access") && (!shownImpact
          ? <p className={styles.membersNote} role="status">正在核对这次调整的影响…</p>
          : shownImpact.value
            ? <ul className={styles.membersNote} aria-label="这次调整的影响">{impactLines(decision.member.name, shownImpact.value, decision.kind === "revoke" ? "revoke" : decision.canWrite ? "write" : "read").map(line => <li key={line}>{line}</li>)}</ul>
            : <p className={styles.membersNote} role="status">影响暂时读不回（{shownImpact.error}）；仍可办理，但请先自行核对该成员的资料与任务。</p>)}
        <Button size="sm" disabled={busy || ((decision.kind === "revoke" || decision.kind === "access") && !shownImpact)} onClick={() => void decide()}>{busy ? "正在办理…" : decision.kind === "revoke" ? "确认收回" : decision.kind === "access" ? (decision.canWrite ? "确认改为可编辑" : "确认改为只读") : "确认授权"}</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDecision(null)}>取消</Button>
      </div>}
      {failed && <p role="alert" className="text-destructive text-sm">{failed}</p>}
    </dialog>
  </div>;
}
