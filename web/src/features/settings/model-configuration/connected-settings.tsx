"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import type { ConfigurationReading, ModelConnection, ModelMetadata, SaveConfiguration } from "./contracts";
import { ConnectionEditor } from "./connection-editor";
import { ModelConfigurationSettings } from "./settings";

type Reading = { configuration: ConfigurationReading | null; category_revision?: number; task_models?: Partial<Record<"fast" | "reasoning", string | null>> | null; can_edit: boolean; managed_by?: "tenant" | "platform" };
type Preview = { command: Record<string, unknown>; expires_at: string; review: { next_revision: number; enabled: boolean; credential_status: string; metadata: ModelMetadata } };

export function ConnectedModelSettings({ api, tenantWide = false }: { api: WorkspaceTransport; tenantWide?: boolean }) {
  const [reading, setReading] = useState<Reading | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [pending, setPending] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [connections, setConnections] = useState<ModelConnection[]>([]);
  const [connectionError, setConnectionError] = useState("");
  const [adding, setAdding] = useState(false);
  const active = useRef(true);
  const locked = useRef(false);
  const readGeneration = useRef(0);
  const load = useCallback(async () => {
    const generation = ++readGeneration.current;
    const [current, saved] = await Promise.allSettled([
      api<Reading>("v1/model-configuration"),
      api<{ connections: ModelConnection[] }>("v1/model-connections"),
    ]);
    if (!active.current || generation !== readGeneration.current) return;
    if (current.status === "rejected") throw current.reason;
    setReading(current.value);
    if (saved.status === "fulfilled") { setConnections(saved.value.connections); setConnectionError(""); }
    else { setConnections([]); setConnectionError("服务商列表暂不可用，请核对管理员权限及服务器安全存储。"); }
  }, [api]);
  useEffect(() => {
    active.current = true;
    const timer = setTimeout(() => { void load().catch(failure => { if (active.current) setError((failure as Error).message); }); }, 0);
    return () => { clearTimeout(timer); active.current = false; };
  }, [load]);

  async function prepare(request: SaveConfiguration) {
    if (!reading || locked.current || pending) return;
    locked.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const value = await api<Preview>(tenantWide ? "v1/model-configuration/preview" : "v1/commands/preview", {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
        operation: "model.configuration.save", product_id: null,
        expected_revision: tenantWide ? request.expected_revision : reading.category_revision, source_read_set: [], payload: request,
      });
      if (active.current) setPreview(value);
    } catch (failure) {
      if (active.current) setError((failure as Error).message);
      throw failure;
    } finally { locked.current = false; if (active.current) setBusy(false); }
  }

  async function switchConnection(connection: ModelConnection) {
    if (!reading || locked.current || pending) return;
    const request: SaveConfiguration = { expected_revision: reading.configuration?.revision ?? 0, metadata: connection.metadata, enabled: true };
    const command = {
      command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(),
      operation: "model.configuration.save", product_id: null,
      expected_revision: tenantWide ? request.expected_revision : reading.category_revision, source_read_set: [], payload: request,
    };
    locked.current = true; setBusy(true); setError(""); setNotice("");
    try {
      await api(tenantWide ? "v1/model-configuration" : "v1/commands", command);
      if (active.current) setNotice(`已切换默认模型为「${connection.name}」。`);
      await load();
    } catch (failure) {
      if (active.current) setError((failure as Error).message);
    } finally { locked.current = false; if (active.current) setBusy(false); }
  }

  async function save(original: Preview) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError("");
    try {
      await api(tenantWide ? "v1/model-configuration" : "v1/commands", original.command);
    } catch (failure) {
      if (active.current) {
        setError((failure as Error).message);
        // Retain the exact confirmed request only while its outcome is unknown.
        const status = (failure as { status?: number }).status;
        setPending(status === undefined || status >= 500 ? original : null);
        if (status !== undefined && status < 500) setPreview(null);
      }
      locked.current = false; if (active.current) setBusy(false);
      return;
    }
    if (active.current) {
      setPending(null); setPreview(null);
      setNotice("模型配置已保存，新的小Pai 对话将立即使用。");
    }
    try { await load(); }
    catch (failure) { if (active.current) setError(`保存已完成；当前配置读取失败：${(failure as Error).message}`); }
    finally { locked.current = false; if (active.current) setBusy(false); }
  }

  return <div className="space-y-4">
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {!reading && !error && <p role="status" className="text-sm text-muted-foreground">正在读取模型…</p>}
    {reading?.managed_by === "platform" && <section className="space-y-1 rounded-lg border border-border bg-card p-4" aria-label="平台配置的模型">
      <h2 className="text-base font-semibold">模型由平台自动配置</h2>
      <p className="text-sm">小Pai 按任务难度自动选用模型，不需要在这里确认或切换。</p>
      {reading.configuration && !reading.configuration.enabled && <p role="status" className="text-sm text-destructive">平台已暂停本工作区的小Pai 模型，恢复前小Pai 不会运行。</p>}
      {reading.configuration && reading.configuration.credential_status !== "bound" && <p role="status" className="text-sm text-destructive">平台模型凭据：{reading.configuration.credential_display}，请联系平台运维。</p>}
      <p className="text-sm text-muted-foreground">日常与常规任务：{reading.configuration?.metadata.model ?? "未知"}{reading.task_models?.reasoning ? ` · 困难任务：${reading.task_models.reasoning}` : ""}{reading.task_models?.fast ? ` · 快速问答：${reading.task_models.fast}` : ""}</p>
    </section>}
    <section hidden={!reading || reading.managed_by === "platform"} className="space-y-3 rounded-lg border border-border bg-card p-4" aria-label="已保存的模型服务商">
      <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-base font-semibold">默认模型</h2><p className="mt-0.5 text-xs text-muted-foreground">日常对话与常规业务任务默认使用此模型，点一下即可切换。</p></div><div className="flex items-center gap-2"><Button size="sm" variant="ghost" disabled={busy} onClick={() => { setError(""); void load().catch(failure => setError((failure as Error).message)); }}>刷新</Button><Button size="sm" variant={connections.length === 0 ? "default" : "outline"} disabled={!reading?.can_edit || busy || !!pending || !!preview || adding} onClick={() => setAdding(true)}>添加服务商</Button></div></div>
      {connectionError && <p role="status" className="text-sm text-muted-foreground">{connectionError}</p>}
      {reading && !connectionError && connections.length === 0 && <p className="text-sm text-muted-foreground">还没有可选模型。点击「添加服务商」保存第一个模型连接。</p>}
      <ul className="divide-y divide-border">{connections.map((connection, index) => {
        const current = reading?.configuration;
        const selected = !!current?.enabled && (connection.id ? current.metadata.connection_id === connection.id : !current.metadata.connection_id && current.metadata.protocol === connection.metadata.protocol && current.metadata.base_url.replace(/\/$/, "") === connection.metadata.base_url.replace(/\/$/, "") && current.metadata.model === connection.metadata.model && current.metadata.model_version === connection.metadata.model_version);
        return <li key={connection.id ?? `host-${index}`} className="flex min-w-0 flex-wrap items-center justify-between gap-3 py-3"><div className="min-w-0 flex-1"><p className="text-sm font-medium">{connection.name}{selected && <span className="ml-2 rounded-full bg-emerald-50 px-2 py-0.5 text-xs text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">当前使用</span>}</p><p className="break-all text-xs text-muted-foreground">{connection.metadata.model} · {connection.credential_display} · {connection.pricing_configured ? "已填写计费资料" : "计费资料待填写"}</p><details className="mt-1 text-xs text-muted-foreground"><summary className="cursor-pointer">高级与审计</summary><p className="mt-1 break-all">服务端点：{connection.metadata.base_url}</p></details></div><Button size="sm" variant={selected ? "ghost" : "outline"} disabled={selected || !reading?.can_edit || busy || !!pending || !!preview || adding} onClick={() => void switchConnection(connection)}>{selected ? "使用中" : "切换使用"}</Button></li>;
      })}</ul>
    </section>
    {adding && <ConnectionEditor api={api} onSaved={() => { setAdding(false); setNotice("服务商已保存，点击「切换使用」即可启用。"); void load().catch(() => setError("已保存，列表读取失败，请刷新核对。")); }} onCancel={() => { setAdding(false); void load().catch(() => {}); }}/>}
    {reading && <div hidden={adding || !!preview || !!pending || reading.managed_by === "platform"}><ModelConfigurationSettings reading={reading.configuration} canEdit={reading.can_edit} taskModels={reading.task_models}
      readiness={{ state: "unavailable", code: !reading.configuration ? "MODEL_NOT_CONFIGURED" : !reading.configuration.enabled ? "MODEL_DISABLED" : "RUN_CHECK_REQUIRED" }}
      onPreview={prepare} pending={busy || !!pending || !!preview || adding} /></div>}
    {preview && !pending && <section className="rounded-lg border p-4 space-y-3" aria-label="确认模型设置">
      <p className="font-medium">保存为第 {preview.review.next_revision} 版，{preview.review.enabled ? "启用" : "停用"}此配置</p>
      <p className="break-all text-sm">{preview.review.metadata.model} · {preview.review.metadata.base_url}</p>
      <p className="text-xs text-muted-foreground">凭据：{preview.review.credential_status === "bound" ? "已绑定" : "尚不可用"} · 成员预算不受影响，正在进行的对话不会被中断。</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={busy || !proofClockCurrent("T1", preview.expires_at)} onClick={() => void save(preview)}>确认保存并使用</Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => setPreview(null)}>返回修改</Button>
      </div>
    </section>}
    {pending && <section className="rounded-lg border p-4 space-y-3"><p>原保存请求的结果尚未确认，请核对同一请求。</p><Button disabled={busy} onClick={() => void save(pending)}>核对原保存请求</Button></section>}
  </div>;
}
