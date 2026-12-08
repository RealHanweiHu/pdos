"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { formatMoment } from "@/lib/format-time";
import { COOLDOWN_RANGE, WINDOW_RANGE, defaultsBody, defaultsDraft, defaultsProblems, type DefaultsDraft, type NotificationDefaults } from "./lib/notification-defaults";
import styles from "./work-calendar.module.css";

type Api = <T>(path: string, body?: unknown) => Promise<T>;
const PATH = "v1/notification-defaults";

/** 通知缺省 (D391, P41-9): every member reads; only a tenant administrator saves, never 小Pai. */
export function NotificationDefaultsSettings({ api }: { api: Api }) {
  const [value, setValue] = useState<NotificationDefaults | null>(null);
  const [draft, setDraft] = useState<DefaultsDraft | null>(null), [requestKey, setRequestKey] = useState("");
  const [error, setError] = useState(""), [notice, setNotice] = useState(""), [busy, setBusy] = useState(false);
  const read = useCallback(async () => {
    try { setValue(await api<NotificationDefaults>(PATH)); setError(""); } catch (failure) { setError((failure as Error).message); }
  }, [api]);
  useEffect(() => { void Promise.resolve().then(read); }, [read]);
  const problems = value && draft ? defaultsProblems(draft, value) : [];

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!value || !draft || busy || problems.length) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const saved = await api<NotificationDefaults>(PATH, defaultsBody(draft, value.revision, requestKey));
      setValue(saved); setDraft(null); setNotice(`已保存为第 ${saved.revision} 版。`);
    } catch (failure) {
      // A retry keeps the request key, so an unknown outcome is never saved twice.
      const failed = failure as Error & { code?: string };
      setError(failed.code === "VERSION_CONFLICT" ? `${failed.message} 你填写的数值还在下面。` : failed.message);
    } finally { setBusy(false); }
  }

  return <section className={styles.section} aria-label="通知缺省">
    <div className={styles.head}><div>
      <h2>通知缺省</h2>
      <p>同一事项在合并窗口内的变化合成一条通知；小Pai 主动提及同一个人同一件事，冷却期内只提一次。{value?.cooldown_basis}。</p>
    </div></div>
    {error && <p role="alert" className={styles.alert}>{error}{!value && <Button size="sm" variant="outline" onClick={() => void read()}>重新读取</Button>}</p>}
    {notice && <p role="status" className={styles.muted}>{notice}</p>}
    {!value ? (!error && <p role="status" className={styles.muted}>正在读取通知缺省值…</p>)
      : draft ? <form className={styles.tryIt} onSubmit={save} aria-label="修改通知缺省">
        <label>合并窗口<input type="number" min={WINDOW_RANGE[0]} max={WINDOW_RANGE[1]} required value={draft.window} onChange={event => setDraft({ ...draft, window: event.target.value })}/>分钟</label>
        <label>提及冷却<input type="number" min={COOLDOWN_RANGE[0]} max={COOLDOWN_RANGE[1]} required value={draft.days} onChange={event => setDraft({ ...draft, days: event.target.value })}/>个工作日</label>
        <label>修改原因<input type="text" maxLength={200} required value={draft.reason} onChange={event => setDraft({ ...draft, reason: event.target.value })}/></label>
        <Button type="submit" size="sm" disabled={busy || problems.length > 0}>{busy ? "正在保存…" : "保存"}</Button>
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { setDraft(null); setError(""); }}>取消</Button>
        {problems.length > 0 && <small className={styles.zone}>{problems.join(" ")}</small>}
      </form>
        : <div className={styles.tryIt}>
          <span>合并窗口 {value.merge_window_minutes} 分钟 · 提及冷却 {value.mention_cooldown_days} 个工作日</span>
          <small className={styles.zone}>{value.is_default ? "系统缺省值，尚未修改" : `第 ${value.revision} 版 · ${value.updated_by?.name ?? "已停用成员"} · ${value.updated_at ? formatMoment(value.updated_at, { form: "long" }) : ""}${value.reason ? ` · ${value.reason}` : ""}`}</small>
          {value.can_manage && <Button size="sm" variant="outline" onClick={() => { setNotice(""); setDraft(defaultsDraft(value)); setRequestKey(crypto.randomUUID()); }}>修改</Button>}
        </div>}
  </section>;
}
