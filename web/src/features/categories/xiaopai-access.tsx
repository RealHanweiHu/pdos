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
export function XiaopaiAccessRow({ categoryId, api }: { categoryId: string; api: Api }) {
  const [access, setAccess] = useState<XiaopaiAccess | null>(null);
  const [failed, setFailed] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    api<XiaopaiAccess>(`v1/categories/${categoryId}/xiaopai-access`)
      .then(value => { if (live) { setAccess(value); setFailed(""); } })
      .catch(failure => { if (live) setFailed(failure instanceof Error ? failure.message : "小Pai 授权状态暂时读不回。"); });
    return () => { live = false; };
  }, [api, categoryId, version]);

  async function decide() {
    if (!access?.xiaopai_id || busy) return;
    setBusy(true); setFailed("");
    const common = { principal_id: access.xiaopai_id, expected_revision: access.category_revision, idempotency_key: crypto.randomUUID(), decision: "批准" as const };
    try {
      if (access.granted) await api(`v1/categories/${categoryId}/members/revoke`, common);
      else await api(`v1/categories/${categoryId}/members`, { ...common, can_write: true });
      setConfirming(false); setVersion(value => value + 1);
    } catch (failure) { setFailed(failure instanceof Error ? failure.message : "未能办理，请刷新后重试。"); }
    finally { setBusy(false); }
  }

  if (!access) return failed ? <p className={styles.accessNote} role="status">{failed}</p> : null;
  const state = !access.xiaopai_id ? "还没有开通小Pai"
    : access.granted ? "已授权：可读取本品类资料，起草和整理内容"
    : "未授权：在本品类不能使用小Pai";
  return <div className={styles.accessRow} role="group" aria-label="小Pai 授权">
    <span className={styles.accessState}><i className="workspace-dot" data-tone={access.granted ? "success" : "neutral"} aria-hidden="true"/>{state}</span>
    {access.can_manage && (confirming ? <span className={styles.accessConfirm}>
      <span>{access.granted ? "收回后，小Pai 在本品类的运行会被拒绝，已写入的记录保留。" : "这是你作为品类负责人的授权，可随时收回。"}</span>
      <span><Button size="xs" variant={access.granted ? "outline" : "default"} disabled={busy} onClick={() => void decide()}>{busy ? "正在办理…" : access.granted ? "确认收回" : "确认授权"}</Button>
      <Button size="xs" variant="ghost" disabled={busy} onClick={() => setConfirming(false)}>取消</Button></span>
    </span> : <button type="button" className={styles.inlineAction} onClick={() => setConfirming(true)}>{access.granted ? "收回授权" : "授权小Pai"}</button>)}
    {failed && <span role="alert" className="text-destructive">{failed}</span>}
  </div>;
}
