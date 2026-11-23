"use client";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { ProjectWorkApi, WorkScope, WorkSource } from "@/lib/project-work";
import styles from "./project-work.module.css";

type Source = { id: string; revision: number; title: string; content: string; status: string; original_id: string | null };

async function sha256Hex(text: string): Promise<string> {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes), v => v.toString(16).padStart(2, "0")).join("");
}

export function WorkSourcePicker({ api, scope, value, onChange, disabled, projectVisibility }: { api: ProjectWorkApi; scope: WorkScope; value: WorkSource[]; onChange: (sources: WorkSource[]) => void; disabled: boolean; projectVisibility?: string }) {
  const [open, setOpen] = useState(false), [items, setItems] = useState<Source[]>([]), [held, setHeld] = useState(0), [selected, setSelected] = useState(""), [error, setError] = useState(""), [query, setQuery] = useState("");
  const [productRev, setProductRev] = useState<number>(1), [quickOpen, setQuickOpen] = useState(false), [quickTitle, setQuickTitle] = useState(""), [quickBody, setQuickBody] = useState(""), [registering, setRegistering] = useState(false);
  const { categoryId, productId } = scope;
  const epoch = useRef(0);
  useEffect(() => {
    const counter = epoch;
    const turn = ++counter.current;
    let active = true;
    if (open) {
      void api<{ product: { id: string; revision?: number }; sources: Source[] }>(`v1/categories/${categoryId}/products/${productId}/workspace`)
        .then(page => {
          if (page.product.id !== productId) throw new Error("资料范围已变化，请重新选择。");
          if (active && epoch.current === turn) {
            if (typeof page.product.revision === "number" && page.product.revision > 0) setProductRev(page.product.revision);
            setItems(page.sources.filter(row => row.status === "active"));
            setHeld(page.sources.filter(row => row.original_id && row.status !== "active").length);
            setError("");
          }
        })
        .catch(failure => {
          if (active) { setItems([]); setSelected(""); setError((failure as Error).message); }
        });
    }
    return () => { active = false; ++counter.current; };
  }, [api, categoryId, productId, open]);
  const source = items.find(row => row.id === selected);
  const lines = source?.content.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/) ?? [];
  async function choose(line: string, index: number) {
    if (disabled || !source) return;
    const turn = epoch.current;
    const hash = await sha256Hex(line);
    if (turn !== epoch.current) return;
    onChange([...value.filter(row => row.id !== source.id), { kind: "artifact", id: source.id, revision: source.revision, position: `line:${index + 1};quote_sha256:${hash}` }]);
    setSelected("");
  }
  async function registerNativeSource() {
    const title = quickTitle.trim() || "现场/会议任务依据";
    const body = quickBody.trim();
    if (disabled || registering || !body) return;
    const firstLine = body.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/).find(line => line.trim()) ?? body;
    setRegistering(true); setError("");
    const turn = epoch.current;
    try {
      const visibility = projectVisibility === "category" ? "category" : "private";
      const receipt = await api<{ subject_id: string; subject_revision: number }>(`v1/categories/${categoryId}/commands`, {
        command_id: crypto.randomUUID(),
        idempotency_key: crypto.randomUUID(),
        category_id: categoryId,
        product_id: productId,
        expected_revision: productRev,
        operation: "evidence.artifact.register",
        source_read_set: [],
        payload: { title: title.slice(0, 200), content: body, source_label: "项目任务现场依据", visibility },
      });
      const hash = await sha256Hex(firstLine);
      if (turn !== epoch.current) return;
      const created: Source = { id: receipt.subject_id, revision: receipt.subject_revision || 1, title: title.slice(0, 200), content: body, status: "active", original_id: null };
      setItems(prev => [...prev.filter(row => row.id !== created.id), created]);
      setProductRev(prev => prev + 1);
      onChange([...value.filter(row => row.id !== created.id), { kind: "artifact", id: created.id, revision: created.revision, position: `line:1;quote_sha256:${hash}` }]);
      setQuickTitle(""); setQuickBody(""); setQuickOpen(false);
    } catch (failure) {
      if (turn === epoch.current) setError((failure as Error).message);
    } finally {
      if (turn === epoch.current) setRegistering(false);
    }
  }
  return <div className={styles.sourcePicker}>
    <div className={styles.heading}>
      <strong>任务依据{value.length ? ` · ${value.length}` : ""}</strong>
      <div className={styles.actions}>
        <Button type="button" size="xs" variant="ghost" disabled={disabled} onClick={() => { setOpen(true); setQuickOpen(v => !v); }}>{quickOpen ? "收起快速登记" : "直接登记依据"}</Button>
        <Button type="button" size="xs" variant="ghost" disabled={disabled} onClick={() => setOpen(current => !current)}>{open ? "收起" : "选择资料"}</Button>
      </div>
    </div>
    {value.map(row => <div className={styles.sourceRow} key={`${row.id}:${row.position}`}><span>{items.find(item => item.id === row.id)?.title ?? "已选资料"} · v{row.revision}</span><small>{/^line:(\d+);/.exec(row.position)?.[1] ? `第 ${/^line:(\d+);/.exec(row.position)![1]} 行` : "已选引用"}</small><Button type="button" size="xs" variant="ghost" disabled={disabled} onClick={() => onChange(value.filter(item => item !== row))}>移除</Button></div>)}
    {open && <>
      {quickOpen && <div className={styles.sourceExcerpt}>
        <label>依据标题（选填）<input placeholder="例如：11/22 EVT 评审纪要" value={quickTitle} disabled={disabled || registering} onChange={e => setQuickTitle(e.target.value)}/></label>
        <label>现场/会议事实摘录<textarea placeholder="输入一句决策或现场观察，将登记为原生可追溯文本依据并自动引用首行" value={quickBody} disabled={disabled || registering} onChange={e => setQuickBody(e.target.value)}/></label>
        <Button type="button" size="xs" variant="outline" disabled={disabled || registering || !quickBody.trim()} onClick={() => void registerNativeSource()}>{registering ? "正在登记…" : "登记并引用"}</Button>
      </div>}
      <input type="search" aria-label="搜索任务依据" placeholder="搜索项目资料或已登记文本依据" value={query} onChange={event => setQuery(event.target.value)}/>
      {error && <p role="alert">{error}</p>}
      <div className={styles.sourceOptions}>{items.filter(row => row.title.toLocaleLowerCase().includes(query.toLocaleLowerCase())).map(row => <button type="button" key={row.id} disabled={disabled} aria-pressed={selected === row.id} onClick={() => setSelected(row.id)}><span>{row.title}</span><small>{row.original_id ? "原件摘录" : "原生登记"}</small></button>)}</div>
      {source && <div className={styles.sourceExcerpt}><h4>{source.title} · 选择作为依据的一行</h4><div>{lines.map((line, index) => line.trim() ? <button type="button" key={index} disabled={disabled} onClick={() => void choose(line, index)}><small>{index + 1}</small><span>{line}</span></button> : null)}</div></div>}
      {!items.length && !error && <p className={styles.note}>{held ? `有 ${held} 份已登记的资料暂不能引用（扫描依据失效或权限变化）。可点击“直接登记依据”，或到“文件 → 上传与管理”重新请求扫描。` : "暂无已上传资料，可直接点击上方“直接登记依据”输入现场/会议事实。"}</p>}
    </>}
  </div>;
}
