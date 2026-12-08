"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/browser-api";
import styles from "./platform-settings.module.css";

type Role = { key?: string; name: string; active: boolean };
type Catalog = { revision: number; can_publish: boolean; roles: Role[] };
type Request = { expected_revision: number; request_key: string; roles: Role[] };
const path = "v1/role-catalog";
const PILOT_INFLATOR_EXCLUDED = new Set(["battery_safety"]);

export function RoleCatalogSettings() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [draft, setDraft] = useState<Role[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const active = useRef(false);
  const writing = useRef(false);

  useEffect(() => {
    active.current = true;
    let current = true;
    void browserApi<Catalog>(path).then(value => {
      if (current) { setCatalog(value); setError(""); }
    }).catch(failure => {
      if (current) { setError((failure as Error).message); setCatalog(null); }
    });
    return () => { current = false; active.current = false; };
  }, [attempt]);

  function edit(index: number, values: Partial<Role>) {
    setDraft(rows => rows?.map((row, position) => index === position ? {...row, ...values} : row) ?? null);
  }
  async function publishRoles(roles: Role[], successMessage?: string) {
    if (!catalog || writing.current) return;
    writing.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    const request: Request = { expected_revision: catalog.revision, request_key: crypto.randomUUID(), roles };
    try {
      const saved = await browserApi<Catalog>(path, request);
      if (active.current) {
        setCatalog(saved); setDraft(null);
        setNotice(successMessage ?? `已保存角色目录 v${saved.revision}`);
      }
    } catch (failure) {
      if (active.current) {
        setError((failure as Error).message);
        const status = (failure as Error & { status?: number }).status;
        if (status === 403) { setCatalog(null); setDraft(null); }
      }
    } finally {
      writing.current = false;
      if (active.current) setBusy(false);
    }
  }

  const hasPilotExtraRoles = !!catalog?.roles.some(row => row.active && row.key && PILOT_INFLATOR_EXCLUDED.has(row.key));
  const activeRoles = catalog ? catalog.roles.filter(row => row.active) : [];
  const inactiveRoles = catalog ? catalog.roles.filter(row => !row.active) : [];
  function applyInflatorPilotPack() {
    if (!catalog) return;
    const next = catalog.roles.map(row => ({
      ...row,
      active: row.key && PILOT_INFLATOR_EXCLUDED.has(row.key) ? false : row.active,
    }));
    void publishRoles(next, "已按充气泵试点收敛角色目录。");
  }

  return <section className="space-y-4 pt-4" aria-label="项目角色目录">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div><h2 className="font-semibold">项目角色目录</h2>{catalog && <p className={styles.note}>{catalog.revision ? `已发布 v${catalog.revision}` : "工作区默认目录"}</p>}</div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => {setDraft(null); setAttempt(value => value + 1);}}>刷新目录</Button>
        {catalog?.can_publish && !draft && hasPilotExtraRoles && <Button size="sm" variant="outline" disabled={busy} onClick={applyInflatorPilotPack}>按充气泵试点收敛</Button>}
        {catalog?.can_publish && !draft && <Button size="sm" variant="outline" disabled={busy} onClick={() => setDraft(catalog.roles.map(row => ({...row})))}>编辑角色</Button>}
      </div>
    </header>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!catalog && !error && <p role="status">正在读取角色目录…</p>}
    {catalog && (draft ? <div className={styles.tableScroll}><table className={styles.table}>
      <thead><tr><th>角色名称</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>{draft.map((role, index) => <tr key={role.key ?? `new-${index}`}>
        <td><input aria-label={`角色 ${index + 1} 名称`} value={role.name} maxLength={40} disabled={busy} onChange={event => edit(index, {name: event.target.value})}/></td>
        <td><label className="flex items-center gap-2"><input type="checkbox" checked={role.active} disabled={busy} onChange={event => edit(index, {active: event.target.checked})}/>启用</label></td>
        <td><Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => setDraft(draft.filter((_, position) => index !== position))}>删除</Button></td>
      </tr>)}</tbody>
    </table></div> : <div className="space-y-3">
      <div className={styles.tableScroll}><table className={styles.table}>
        <thead><tr><th>角色名称</th><th>状态</th></tr></thead>
        <tbody>{activeRoles.map((role, index) => <tr key={role.key ?? `active-${index}`}>
          <td>{role.name}</td>
          <td>启用</td>
        </tr>)}</tbody>
      </table></div>
      {inactiveRoles.length > 0 && <details className="rounded-lg border border-border p-3 text-sm">
        <summary className="cursor-pointer text-xs font-medium text-muted-foreground">已停用角色（{inactiveRoles.length} 项）</summary>
        <ul className="mt-2 space-y-1 text-xs text-muted-foreground">{inactiveRoles.map((role, index) => <li key={role.key ?? `inactive-${index}`}>{role.name} · 已停用</li>)}</ul>
      </details>}
    </div>)}
    {draft && catalog && <div className="flex flex-wrap gap-2">
      <Button size="sm" variant="outline" disabled={busy || draft.length >= 100} onClick={() => setDraft([...draft, {name:"", active:true}])}>添加角色</Button>
      <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDraft(null)}>取消</Button>
      <Button size="sm" disabled={busy || !draft.length || draft.some(row => !row.name.trim())}
        onClick={() => void publishRoles(draft)}>{busy ? "正在保存…" : "保存角色目录"}</Button>
    </div>}
  </section>;
}
