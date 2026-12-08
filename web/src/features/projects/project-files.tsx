"use client";

import { Fragment, useEffect, useState } from "react";
import { ArrowClockwise, CaretDown, CaretRight, FileCsv, FilePdf, FileText, FileXls, LockSimple, MagnifyingGlass, UploadSimple, Users, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import { parseStateNames, scanStateNames, securityFor, type OriginalFile } from "@/lib/original-security";
import styles from "./project-files.module.css";
import { audienceText } from "@/lib/display-terms";
import { ObjectComments } from "./discussion-thread";

const fileIcon = (name: string) => /\.pdf$/i.test(name) ? FilePdf : /\.xlsx?$/i.test(name) ? FileXls : /\.csv$/i.test(name) ? FileCsv : FileText;
const iconKind = (name: string) => /\.pdf$/i.test(name) ? "pdf" : /\.xlsx?$/i.test(name) ? "xls" : /\.csv$/i.test(name) ? "csv" : "txt";
const sizeText = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
/** Only states that need attention are shown; a parsed file needs no label. */
const attention = (status: string) => status === "parsed" ? "" : parseStateNames[status] ?? "状态未知";
const visibilityName = (value?: string) => audienceText(value, "按原件授权");
/** A same-named copy is told apart by its order; `revision` is the product's, so it can repeat across copies. */
const copyLabel = (_item: OriginalFile, index: number) => `第 ${index + 1} 份`;

type Group = { name: string; items: OriginalFile[] };
function groupByName(items: OriginalFile[]): Group[] {
  const groups = new Map<string, OriginalFile[]>();
  for (const item of items) groups.set(item.filename, [...(groups.get(item.filename) ?? []), item]);
  return [...groups].map(([name, files]) => ({ name, items: files }));
}

export function ProjectFiles({ api, categoryId, productId, projectId, manageHref, onUpload }: { api: typeof browserApi; categoryId: string; productId: string; projectId?: string; productName?: string; manageHref: string; onUpload?: () => void }) {
  const [query, setQuery] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [selectedId, setSelectedId] = useState("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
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
  const selected = items.find(item => item.id === selectedId) ?? null;

  function fileRow(item: OriginalFile, copy?: string) {
    const Icon = fileIcon(item.filename), flag = attention(item.status), scan = securityFor(item).state, scanFlag = scan === "clean" ? "" : scanStateNames[scan];
    const second = [item.source_label, flag, scanFlag].filter(Boolean);
    return <button type="button" className={styles.row} data-copy={copy ? true : undefined} aria-pressed={selectedId === item.id} onClick={() => setSelectedId(value => value === item.id ? "" : item.id)}>
      <span className={styles.nameCell}>
        {!copy && <span className={styles.icon} data-kind={iconKind(item.filename)} aria-hidden="true"><Icon size={16}/></span>}
        <span className={styles.name}><strong>{copy ?? (item.title || item.filename)}</strong>{second.length > 0 && <small>{second.join(" · ")}</small>}</span>
      </span>
      <span className={styles.visibility} data-private={item.visibility === "private" || undefined}>{item.visibility === "private" ? <LockSimple size={13} aria-hidden="true"/> : <Users size={13} aria-hidden="true"/>}{visibilityName(item.visibility)}</span>
      <span className={styles.size}>{sizeText(item.byte_count)}</span>
    </button>;
  }

  return <section className={styles.files} aria-label="项目可用文件">
    <div className={styles.toolbar}>
      <label className={styles.search}><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索项目文件" placeholder="搜索文件名" value={query} onChange={event => setQuery(event.target.value)}/></label>
      <Button size="icon-sm" variant="ghost" aria-label="刷新文件" title="刷新" onClick={() => setAttempt(value => value + 1)}><ArrowClockwise/></Button>
      {onUpload ? <Button size="sm" onClick={onUpload}><UploadSimple/>上传文件</Button> : <a className={styles.upload} href={manageHref}><UploadSimple size={14} aria-hidden="true"/>上传文件</a>}
    </div>
    <div className={styles.layout} data-detail={selected ? true : undefined}>
      <div className={styles.table}>
        {!current ? <p role="status" className={styles.empty}>正在读取文件…</p> : current.error ? <p role="alert" className={styles.empty}>{current.error}</p> : !items.length ? <p className={styles.empty}>{query ? "没有符合条件的文件。" : "还没有文件。上传后先做安全扫描，通过后才能打开原文和摘录。"}</p> : <>
          <div className={styles.head} aria-hidden="true"><span>名称</span><span>可见范围</span><span>大小</span></div>
          <ul className={styles.list} aria-label="文件">{groupByName(items).map(group => {
            if (group.items.length === 1) return <li key={group.items[0].id}>{fileRow(group.items[0])}</li>;
            const open = !collapsed[group.name], Icon = fileIcon(group.name), Caret = open ? CaretDown : CaretRight;
            return <Fragment key={group.name}><li>
              <button type="button" className={styles.groupRow} aria-expanded={open} onClick={() => setCollapsed(value => ({ ...value, [group.name]: open }))}>
                <span className={styles.nameCell}><Caret size={12} aria-hidden="true" className={styles.caret}/><span className={styles.icon} data-kind={iconKind(group.name)} aria-hidden="true"><Icon size={16}/></span><span className={styles.name}><strong>{group.name}</strong><small>同名 {group.items.length} 份，点开分别查看</small></span></span>
              </button>
            </li>{open && group.items.map((item, index) => <li key={item.id}>{fileRow(item, copyLabel(item, index))}</li>)}</Fragment>;
          })}</ul>
        </>}
      </div>
      {selected && <aside className={styles.detail} aria-label="文件详情">
        <div className={styles.detailHead}><div><strong>{selected.title || selected.filename}</strong>{selected.title && selected.title !== selected.filename && <small>{selected.filename}</small>}</div><Button size="icon-sm" variant="ghost" aria-label="关闭文件详情" onClick={() => setSelectedId("")}><X/></Button></div>
        <dl className={styles.facts}>
          {selected.source_label && <><dt>来源</dt><dd>{selected.source_label}</dd></>}
          <dt>可见范围</dt><dd>{`${visibilityName(selected.visibility)}可见`}</dd>
          <dt>安全扫描</dt><dd>{scanStateNames[securityFor(selected).state]}</dd>
          <dt>文字</dt><dd>{parseStateNames[selected.status] ?? "状态未知"}</dd>
          <dt>大小</dt><dd>{sizeText(selected.byte_count)}</dd>
        </dl>
        <a className={styles.manage} href={manageHref}>扫描、下载与来源</a>
        {/* D367: 文档评论 under the project, keyed by the registered document; the server checks the audience. */}
        {projectId && (selected.artifact_id
          ? <ObjectComments key={selected.artifact_id} api={api} scope={{ categoryId, productId, projectId }} subjectType="artifact" subjectId={selected.artifact_id}/>
          : <p className={styles.commentsPending}>文件登记为文档后才能评论。</p>)}
      </aside>}
    </div>
  </section>;
}
