"use client";

import { useEffect, useState } from "react";
import { ArrowClockwise, FileCsv, FilePdf, FileText, FileXls, MagnifyingGlass, UploadSimple } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import { parseStateNames, type OriginalFile } from "@/lib/original-security";
import styles from "./project-files.module.css";

const fileIcon = (name: string) => /\.pdf$/i.test(name) ? FilePdf : /\.xlsx?$/i.test(name) ? FileXls : /\.csv$/i.test(name) ? FileCsv : FileText;
const sizeText = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
/** Only states that need attention are shown; a parsed file needs no label. */
const attention = (status: string) => status === "parsed" ? "" : parseStateNames[status] ?? "状态未知";

export function ProjectFiles({ api, categoryId, productId, manageHref, onUpload }: { api: typeof browserApi; categoryId: string; productId: string; productName?: string; manageHref: string; onUpload?: () => void }) {
  const [query, setQuery] = useState("");
  const [attempt, setAttempt] = useState(0);
  const key = `${categoryId}:${productId}:${attempt}`;
  const [reading, setReading] = useState<{ key: string; api: typeof browserApi; items: OriginalFile[]; error: string } | null>(null);
  const current = reading?.key === key && reading.api === api ? reading : null;
  useEffect(() => {
    let active = true;
    void api<{ product: { id: string }; originals: OriginalFile[] }>(`v1/categories/${categoryId}/products/${productId}/workspace`).then(value => {
      if (value.product.id !== productId || !Array.isArray(value.originals)) throw new Error("没能读取文件，请刷新。");
      if (active) setReading({ key, api, items: value.originals, error: "" });
    }).catch(failure => { if (active) setReading({ key, api, items: [], error: failure.message }); });
    return () => { active = false; };
  }, [api, categoryId, productId, key]);
  const items = current?.items.filter(item => `${item.title} ${item.filename}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) ?? [];
  return <section className={styles.files} aria-label="项目可用文件">
    <div className={styles.toolbar}>
      <label className={styles.search}><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索项目文件" placeholder="搜索文件" value={query} onChange={event => setQuery(event.target.value)}/></label>
      <Button size="icon-sm" variant="ghost" aria-label="刷新文件" title="刷新" onClick={() => setAttempt(value => value + 1)}><ArrowClockwise/></Button>
      {onUpload ? <Button size="sm" variant="outline" onClick={onUpload}><UploadSimple/>上传文件</Button> : <a className={styles.upload} href={manageHref}><UploadSimple size={14} aria-hidden="true"/>上传文件</a>}
    </div>
    {!current ? <p role="status" className={styles.empty}>正在读取文件…</p> : current.error ? <p role="alert" className={styles.empty}>{current.error}</p> : !items.length ? <p className={styles.empty}>{query ? "没有符合条件的文件。" : "还没有文件。"}</p> : <ul className={styles.list} aria-label="文件">{items.map(item => {
      const Icon = fileIcon(item.filename), flag = attention(item.status);
      return <li key={item.id}><details className={styles.row}>
        <summary>
          <span className={styles.icon} data-kind={Icon === FilePdf ? "pdf" : Icon === FileXls ? "xls" : Icon === FileCsv ? "csv" : "txt"} aria-hidden="true"><Icon size={16}/></span>
          <span className={styles.name}><strong>{item.title || item.filename}</strong>{item.source_label && <small>{item.source_label}</small>}</span>
          <span className={styles.meta}>{flag && <span className={styles.flag} data-tone={item.status === "failed" ? "danger" : "warning"}>{flag}</span>}{item.visibility === "private" && <span className={styles.private}>仅本人</span>}<small>{sizeText(item.byte_count)}</small></span>
        </summary>
        <div className={styles.detail}>{item.title && item.title !== item.filename && <span>{item.filename}</span>}<span>{item.visibility === "private" ? "仅本人可见" : item.visibility === "category" ? "品类成员可见" : "按原件授权可见"}</span><a href={manageHref}>扫描、下载与来源</a></div>
      </details></li>;
    })}</ul>}
  </section>;
}
