"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import { policyChanges, policyRequest, riskNames, type PolicyReading, type PolicyRequest, type PolicySettings } from "./lib/category-policy-defaults";

const fieldClass = "w-full min-w-0 rounded-lg border border-input bg-background px-3 py-2 text-sm";
const switches: [keyof PolicySettings, string, string][] = [
  ["independent_verification", "需要独立验证", "验证须由未参与设计的人完成"],
  ["change_quality_signature", "变更须质量会签", "工程变更关闭前要有质量签核"],
  ["release_publication_required", "放行须正式发布", "量产放行前要有正式发布包"],
];

export function CategoryPolicyDefaults({ api, categoryId }: { api: WorkspaceTransport; categoryId: string }) {
  const [reading, setReading] = useState<PolicyReading | null>(null);
  const [draft, setDraft] = useState<PolicySettings | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<PolicyRequest | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [reload, setReload] = useState(0);
  const lock = useRef(false);
  useEffect(() => {
    let active = true;
    void api<PolicyReading>("v1/policy-defaults").then(value => {
      if (!active) return;
      setError("");
      setReading(value);
      setDraft(value.settings);
    }).catch(failure => {
      if (active) setError(failure instanceof Error ? failure.message : "默认政策暂不可读。");
    });
    return () => { active = false; };
  }, [api, categoryId, reload]);

  async function save() {
    if (!reading || !draft || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    const request = pending ?? policyRequest(reading, draft, reason);
    setPending(request);
    try {
      await api<{ id: string }>("v1/policy-defaults", request);
      setPending(null);
      setConfirming(false);
      setReason("");
      setNotice(reading.revision === 0 ? "已登记第一版默认政策" : `已更新为第 ${reading.revision + 1} 版`);
      setReload(n => n + 1);
    } catch (failure) {
      const status = (failure as { status?: number }).status;
      setError(failure instanceof Error ? failure.message : "保存失败，请重试。");
      if (status && status >= 400 && status < 500 && ![408, 429].includes(status)) { setPending(null); setConfirming(false); }
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  if (error && !reading) return <div role="alert" className="space-y-2"><p className="text-sm">{error}</p><Button size="sm" variant="outline" onClick={() => setReload(n => n + 1)}>重新读取</Button></div>;
  if (!reading || !draft) return <p role="status" className="text-sm text-muted-foreground">正在读取品类默认政策…</p>;
  const missing = reading.revision === 0;
  const changed = JSON.stringify(draft) !== JSON.stringify(reading.settings);
  return <section className="space-y-4 rounded-lg border border-border p-4" aria-label="品类默认政策">
    <header className="space-y-1">
      <h2 className="text-base font-medium">品类默认政策</h2>
      <p className="text-sm text-muted-foreground">
        {missing
          ? "本品类还没有登记默认政策。没有它，开工条件、变更办理和质量处理都无法判定。下面已按"
          : `当前第 ${reading.revision} 版，按`}
        “{reading.template_name ?? reading.template}”模板{missing ? "预填，核对后保存即生效。" : "建立。项目可在此基础上发布自己的政策。"}
      </p>
    </header>
    {missing && <p role="status" className="rounded-md bg-muted px-3 py-2 text-sm">尚未登记：保存后，已建项目的开工评估、变更政策和质量政策会按这里的设置判定。</p>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    {notice && <p role="status" className="text-sm">{notice}</p>}
    <form className="space-y-4" onSubmit={event => { event.preventDefault(); if (pending || confirming) void save(); else setConfirming(true); }}>
      <fieldset disabled={!reading.can_edit || busy || !!pending || confirming} className="grid gap-4 sm:grid-cols-2">
        <label className="block space-y-1.5 text-sm">
          <span className="font-medium">风险等级</span>
          <select className={fieldClass} value={draft.risk} onChange={event => setDraft({ ...draft, risk: event.target.value as PolicySettings["risk"] })}>
            {Object.entries(riskNames).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label className="block space-y-1.5 text-sm">
          <span className="font-medium">纠正措施最少记录数</span>
          <input className={fieldClass} type="number" min={1} max={1000} required value={draft.capa_minimum_records}
            onChange={event => setDraft({ ...draft, capa_minimum_records: Math.max(1, Math.min(1000, Number(event.target.value) || 1)) })}/>
        </label>
        {switches.map(([key, label, hint]) => <label key={key} className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={Boolean(draft[key])} onChange={event => setDraft({ ...draft, [key]: event.target.checked })}/>
          <span><span className="font-medium">{label}</span><span className="block text-xs text-muted-foreground">{hint}</span></span>
        </label>)}
      </fieldset>
      {reading.can_edit ? <>
        <label className="block space-y-1.5 text-sm">
          <span className="font-medium">{missing ? "登记说明" : "修改原因"}</span>
          <textarea className={fieldClass} rows={2} required maxLength={2000} value={reason} disabled={busy || !!pending || confirming}
            placeholder={missing ? "例如：按推荐模板登记本品类第一版默认政策" : "说明为什么调整（会写进政策历史）"}
            onChange={event => setReason(event.target.value)}/>
        </label>
        {confirming && !pending && <div role="group" aria-label="确认默认政策" className="space-y-2 rounded-md border border-border p-3 text-sm">
          <p className="font-medium">{missing ? "将登记第一版默认政策：" : `将更新为第 ${reading.revision + 1} 版，改动如下：`}</p>
          <ul className="list-disc space-y-1 pl-5">{policyChanges(reading.settings, draft, missing).map(row => <li key={row.label}>{row.label}：{row.before === null ? row.after : `${row.before} → ${row.after}`}</li>)}</ul>
          <p className="text-muted-foreground">确认后立即生效：已建项目的开工评估、变更政策和质量政策都按新设置判定。</p>
        </div>}
        <div className="flex gap-2">
          <Button size="sm" disabled={busy || !reason.trim() || (!missing && !changed && !pending)}>
            {busy ? "正在保存…" : pending ? "核对原保存请求" : confirming ? missing ? "确认登记" : "确认修改" : missing ? "登记默认政策" : "保存修改"}
          </Button>
          {confirming && !busy && !pending && <Button size="sm" variant="outline" type="button" onClick={() => setConfirming(false)}>返回修改</Button>}
          {changed && !busy && !confirming && <Button size="sm" variant="ghost" type="button" onClick={() => { setDraft(reading.settings); setPending(null); }}>还原</Button>}
        </div>
      </> : <p className="text-sm text-muted-foreground">只有品类负责人或租户管理员可以{missing ? "登记" : "修改"}默认政策。</p>}
    </form>
  </section>;
}
