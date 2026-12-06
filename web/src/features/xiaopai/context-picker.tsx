"use client";

import { useEffect, useRef, useState } from "react";
import { CaretDown, Plus } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/browser-api";
import { readProjectIndex, type ProjectIndexEntry } from "@/lib/portfolio-reads";
import styles from "./context-picker.module.css";

export type SelectedPaiContext = { categoryId: string; categoryName: string; productId: string; projectId: string; projectName: string };

/** Explicitly selecting a project changes only this panel's next-work scope. */
export function ContextPicker({ linked, projectId, onChange }: {
  linked: boolean; projectId?: string;
  onChange: (value: SelectedPaiContext | null) => void;
}) {
  const [items, setItems] = useState<ProjectIndexEntry[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const generation = useRef(0), panel = useRef<HTMLDetailsElement | null>(null);
  useEffect(() => {
    const counter = generation;
    const dismiss = (event: PointerEvent) => {
      if (panel.current?.open && (!(event.target instanceof Node) || !panel.current.contains(event.target))) {
        panel.current.open = false;
      }
    };
    if (typeof document !== "undefined") document.addEventListener("pointerdown", dismiss);
    return () => {
      counter.current++;
      if (typeof document !== "undefined") document.removeEventListener("pointerdown", dismiss);
    };
  }, []);
  async function refresh() {
    const own = ++generation.current;
    setItems(null); setBusy(true); setError("");
    try {
      const portfolio = await readProjectIndex(browserApi, "pai");
      if (own !== generation.current) return;
      setItems(portfolio.projects);
      if (portfolio.readErrors.length) setError(portfolio.readErrors.map(item => item.message).join("；"));
    } catch (failure) { if (own === generation.current) setError(failure instanceof Error ? failure.message : "项目范围暂不可读。"); }
    finally { if (own === generation.current) setBusy(false); }
  }
  function select(next: SelectedPaiContext | null) { onChange(next); if (panel.current) panel.current.open = false; }
  const filtered = items?.filter(item => `${item.project.name} ${item.product.name} ${item.category.name}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
  return <details data-pai-project-picker ref={panel} className={`${styles.picker} ${styles.compact}`} onKeyDown={event => {
    if (event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229 && panel.current) {
      panel.current.open = false;
      panel.current.querySelector("summary")?.focus();
    }
  }} onToggle={event => {
    if (event.currentTarget.open) { void refresh(); }
    else { generation.current++; setItems(null); setBusy(false); setQuery(""); setError(""); }
  }}>
    <summary>{linked ? <CaretDown size={12} aria-hidden="true"/> : <Plus size={12} aria-hidden="true"/>}<span>{linked ? "更换关联对象" : "关联项目"}</span></summary>
    <div className={styles.panel}>
      {linked && <button type="button" onClick={() => select(null)}>解除关联，回到日常聊天</button>}
      <label>查找项目<input type="search" value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) event.preventDefault(); }} placeholder="项目、型号或品类"/></label>
      {busy && <p role="status">正在读取可关联的项目…</p>}
      {error && <p role="alert">{error}</p>}
      <div className={styles.list}>{filtered?.map(item => <button type="button" key={item.project.id} aria-pressed={projectId === item.project.id} onClick={() => select({ categoryId: item.category.id, categoryName: item.category.name, productId: item.product.id, projectId: item.project.id, projectName: item.project.name })}>
        <strong>{item.project.name}</strong><small>{item.category.name} · {item.product.name}</small>
      </button>)}</div>
      {filtered?.length === 0 && <p>{query ? "没有匹配的项目。" : "当前没有可关联的项目，可以继续日常聊天。"}</p>}
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void refresh()}>刷新项目</Button>
    </div>
  </details>;
}
