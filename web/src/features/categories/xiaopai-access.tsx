"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import styles from "./category-home.module.css";

type Api = typeof browserApi;
export type XiaopaiAccess = {
  xiaopai_id: string | null; granted: boolean; can_write: boolean; expires_at: string | null;
  category_revision: number; can_manage: boolean;
};

/**
 * 小Pai 在本品类的授权（确认稿 P125）。授予与收回都是品类负责人本人的具名决定（T2），
 * 这里只在本人点第二次确认后提交；其他成员只看状态。
 */
export function XiaopaiAccessRow({ categoryId, api, onChange, initialData, deferFetch = false }: { categoryId: string; api: Api; onChange?: (access: XiaopaiAccess) => void; initialData?: XiaopaiAccess | null; deferFetch?: boolean }) {
  const [fetchedAccess, setAccess] = useState<XiaopaiAccess | null>(null);
  const [failed, setFailed] = useState("");
  const [confirmingRevoke, setConfirmingRevoke] = useState(false);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const access = fetchedAccess ?? (version === 0 ? initialData ?? null : null);
  useEffect(() => {
    if (version === 0) {
      if (initialData) { onChange?.(initialData); return; }
      if (deferFetch) return;
    }
    let live = true;
    api<XiaopaiAccess>(`v1/categories/${categoryId}/xiaopai-access`)
      .then(value => { if (live) { setAccess(value); setFailed(""); onChange?.(value); } })
      .catch(failure => { if (live) setFailed(failure instanceof Error ? failure.message : "小Pai 授权状态暂时读不回。"); });
    return () => { live = false; };
  }, [api, categoryId, version, onChange, initialData, deferFetch]);

  async function decide(grantNow: boolean) {
    if (!access?.xiaopai_id || busy) return;
    setBusy(true); setFailed("");
    const common = { principal_id: access.xiaopai_id, expected_revision: access.category_revision, idempotency_key: crypto.randomUUID(), decision: "批准" as const };
    try {
      if (!grantNow) await api(`v1/categories/${categoryId}/members/revoke`, common);
      else await api(`v1/categories/${categoryId}/members`, { ...common, can_write: true });
      setConfirmingRevoke(false); setVersion(value => value + 1);
    } catch (failure) { setFailed(failure instanceof Error ? failure.message : "未能办理，请刷新后重试。"); }
    finally { setBusy(false); }
  }

  if (!access) return failed ? <p className={styles.accessNote} role="status">{failed}</p> : null;
  const state = !access.xiaopai_id ? "还没有开通小Pai"
    : access.granted ? "已授权，可直接协助整理资料"
    : "尚未授权在本品类使用";
  return <div className={styles.accessRow} role="group" aria-label="小Pai 授权">
    <span className={styles.accessState}><i className="workspace-dot" data-tone={access.granted ? "success" : "neutral"} aria-hidden="true"/>{state}</span>
    {access.can_manage && access.xiaopai_id && (access.granted
      ? (confirmingRevoke ? <span className={styles.accessConfirm}>
          <span>收回后小Pai 不能在本品类运行，已有记录保留。</span>
          <span><Button size="xs" variant="outline" disabled={busy} onClick={() => void decide(false)}>{busy ? "正在收回…" : "确认收回"}</Button>
          <Button size="xs" variant="ghost" disabled={busy} onClick={() => setConfirmingRevoke(false)}>取消</Button></span>
        </span> : <button type="button" className={styles.inlineAction} onClick={() => setConfirmingRevoke(true)}>收回授权</button>)
      : <Button size="xs" disabled={busy} onClick={() => void decide(true)}>{busy ? "正在授权…" : "一键授权小Pai"}</Button>)}
    {failed && <span role="alert" className="text-destructive">{failed}</span>}
  </div>;
}
