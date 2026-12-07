"use client";

import { formatMoment } from "@/lib/format-time";
import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { ArrowRight, MagnifyingGlass, Plus, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import { conversationResults, groupedKinds, groupSize, searchHref, searchKinds, searchReady, type SearchItem, type SearchKind, type SearchPage } from "@/features/shell/lib/object-search";
import { commandHref, filterCommands, managedCategories, memberCanWrite, noSignals, paletteCommands, type PaletteCommand, type PaletteSignals } from "@/features/shell/lib/command-palette";

const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
type ProjectEntry = { category: { id: string }; product: { id: string }; project: { id: string; name: string } };

/** 打开面板时按服务器当前权限读取命令信号；任何一项读不回都只少显示命令，不会多显示。 */
async function readSignals(api: WorkspaceTransport): Promise<{ signals: PaletteSignals; incomplete: boolean }> {
  const location = new URLSearchParams(window.location.search);
  const projectId = location.get("project") ?? "", categoryId = location.get("category") ?? "";
  const inProject = location.get("area") === "cockpit" && uuid.test(projectId);
  const [categories, session, page] = await Promise.allSettled([
    api<unknown>("v1/categories"),
    inProject ? api<{ principal_id: string }>("v1/session") : Promise.resolve(null),
    inProject ? api<{ items: ProjectEntry[] }>(`v1/personal/projects/${projectId}`) : Promise.resolve(null),
  ]);
  let incomplete = categories.status === "rejected", project: PaletteSignals["project"] = null;
  const entry = page.status === "fulfilled" ? page.value?.items.find(item => item.project.id === projectId) : undefined;
  if (inProject && (session.status === "rejected" || page.status === "rejected")) incomplete = true;
  if (entry && (!categoryId || entry.category.id === categoryId) && session.status === "fulfilled" && session.value) {
    const scope = { category: entry.category.id, product: entry.product.id, project: entry.project.id };
    let canWrite = false;
    if ([scope.category, scope.product, scope.project].every(value => uuid.test(value))) {
      try {
        const work = await api<{ project?: { id?: unknown }; members?: unknown }>(`v1/categories/${scope.category}/products/${scope.product}/project-work?project_id=${encodeURIComponent(scope.project)}`);
        canWrite = work.project?.id === scope.project && memberCanWrite(work.members, session.value.principal_id);
      } catch { incomplete = true; }
    }
    project = { categoryId: scope.category, projectId: scope.project, name: entry.project.name, canWrite };
  }
  return { signals: { productManagement: categories.status === "fulfilled" ? managedCategories(categories.value) : [], project }, incomplete };
}

export function ObjectSearch({ api, onNavigate, previewCategorySetup = false, canCreateCategory = false }: { api: WorkspaceTransport; previewCategorySetup?: boolean; canCreateCategory?: boolean; onNavigate: (href: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null), input = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLElement | null>(null), generation = useRef(0), busy = useRef(false), signalGeneration = useRef(0);
  const [query, setQuery] = useState(""), [kind, setKind] = useState<SearchKind>("all");
  const [items, setItems] = useState<SearchItem[]>([]), [cursor, setCursor] = useState<string | null>(null);
  // 全部对象: which kinds have more than the few shown, and which could not be read this time.
  const [moreKinds, setMoreKinds] = useState<SearchItem["kind"][]>([]), [missedKinds, setMissedKinds] = useState<SearchItem["kind"][]>([]);
  const [loading, setLoading] = useState(false), [error, setError] = useState("");
  const [searched, setSearched] = useState(false), [asOf, setAsOf] = useState("");
  const [signals, setSignals] = useState<PaletteSignals>(noSignals);
  const [signalState, setSignalState] = useState<"loading" | "ready" | "incomplete">("loading");
  const [active, setActive] = useState(-1);
  const commands = filterCommands(paletteCommands(signals, previewCategorySetup && signalState === "ready", canCreateCategory && signalState === "ready"), query);
  const groups = (["create", "navigate"] as const).map(group => ({ group, items: commands.filter(command => command.group === group) })).filter(entry => entry.items.length);
  const ordered = groups.flatMap(entry => entry.items);
  const activeCommand = active >= 0 ? ordered[active] : undefined;

  function invalidate() {
    generation.current++; busy.current = false;
    setLoading(false); setError(""); setItems([]); setCursor(null); setSearched(false); setAsOf(""); setMoreKinds([]); setMissedKinds([]);
  }
  async function loadSignals() {
    const own = ++signalGeneration.current;
    setSignals(noSignals); setSignalState("loading");
    const result = await readSignals(api).catch(() => ({ signals: noSignals, incomplete: true }));
    if (own !== signalGeneration.current) return;
    setSignals(result.signals); setSignalState(result.incomplete ? "incomplete" : "ready");
  }
  function open() {
    if (dialog.current?.open) { input.current?.focus(); return; }
    if (document.querySelector('dialog[open], [role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]')) return;
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    invalidate(); setQuery(""); setActive(-1); dialog.current?.showModal(); input.current?.focus();
    void loadSignals();
  }
  function close() {
    invalidate(); signalGeneration.current++; setActive(-1); dialog.current?.close(); opener.current?.focus();
  }
  function run(command: PaletteCommand) {
    const href = commandHref(command);
    if (!href) return;
    close();
    onNavigate(href);
  }
  useEffect(() => {
    const lifecycle = generation, signalLifecycle = signalGeneration;
    const keyboard = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && !event.isComposing) {
        event.preventDefault(); open();
      }
    };
    window.addEventListener("keydown", keyboard);
    return () => { lifecycle.current++; signalLifecycle.current++; window.removeEventListener("keydown", keyboard); };
  // The shortcut uses refs; current input and results are deliberately reset on opening.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => { if (activeCommand) document.getElementById(`palette-${activeCommand.id}`)?.scrollIntoView({ block: "nearest" }); }, [activeCommand]);

  function onInputKey(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || !ordered.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive(current => current < 0 ? (step > 0 ? 0 : ordered.length - 1) : (current + step + ordered.length) % ordered.length);
    } else if (event.key === "Home" && active >= 0) { event.preventDefault(); setActive(0); }
    else if (event.key === "End" && active >= 0) { event.preventDefault(); setActive(ordered.length - 1); }
    else if (event.key === "Enter" && activeCommand) { event.preventDefault(); run(activeCommand); }
  }

  async function search(next?: string, only: SearchKind = kind) {
    const q = query.trim();
    // A fresh search always replaces the one in flight; only 查看更多 waits its turn.
    if (!q || next && busy.current) return;
    busy.current = true; const own = ++generation.current;
    setLoading(true); setError("");
    if (!next) { setCursor(null); setMoreKinds([]); setMissedKinds([]); }
    const read = async (one: SearchKind, size: number, cursor?: string) => {
      if (one === "conversation") {
        const params = new URLSearchParams({ view: "active", page_size: String(Math.min(size, 50)), q });
        return conversationResults(await api<unknown>(`v1/personal/agent-conversations/unified?${params}`), q);
      }
      const params = new URLSearchParams({ q, kind: one, page_size: String(size) });
      if (cursor) params.set("cursor", cursor);
      const result = await api<SearchPage>(`v1/personal/search?${params}`);
      if (result.query !== q || result.kind !== one) throw new Error("搜索结果与当前条件不一致，请重新搜索。");
      return result;
    };
    try {
      if (only === "all") {
        const pages = await Promise.allSettled(groupedKinds.map(one => read(one, groupSize)));
        if (own !== generation.current) return;
        const failed = pages.find(page => page.status === "rejected");
        if (failed && pages.every(page => page.status === "rejected")) throw failed.reason;
        const found = pages.flatMap(page => page.status === "fulfilled" ? [page.value] : []);
        setItems(found.flatMap(page => page.items));
        setMoreKinds(found.filter(page => page.next_cursor).map(page => page.kind as SearchItem["kind"]));
        setMissedKinds(groupedKinds.filter((_, index) => pages[index].status === "rejected"));
        setAsOf(found[0]?.as_of ?? ""); setSearched(true);
      } else {
        const result = await read(only, 20, next);
        if (own !== generation.current) return;
        setItems(old => next ? [...old, ...result.items] : result.items);
        setCursor(result.next_cursor); setAsOf(result.as_of); setSearched(true);
      }
    } catch (failure) {
      if (own === generation.current) { if (!next) { setItems([]); setSearched(false); setAsOf(""); } setError((failure as Error).message || "搜索暂不可用，请重试。"); }
    } finally {
      if (own === generation.current) { busy.current = false; setLoading(false); }
    }
  }
  // U13: typing searches by itself after a short pause; Enter still searches at once.
  useEffect(() => {
    if (!dialog.current?.open || !searchReady(query)) return;
    const timer = window.setTimeout(() => { void search(); }, 300);
    return () => window.clearTimeout(timer);
  // `search` reads the query and kind of this render.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, kind]);
  const sections = kind === "all" ? groupedKinds.map(one => ({ kind: one, items: items.filter(item => item.kind === one) })).filter(section => section.items.length) : items.length ? [{ kind, items }] : [];
  const result = (item: SearchItem) => {
    const href = searchHref(item);
    const content = <><span className="font-medium break-words">{item.title}</span>{item.kind !== "category" && <p className="subtle mt-1 break-words">{item.category_name}</p>}</>;
    return <li key={`${item.kind}:${item.id}`} className="min-w-0">{href ? <a className="block rounded-lg border border-border p-3 hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring" href={href.startsWith("?") ? `/${href}` : href} onClick={event => {
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      close();
      if (href.startsWith("?")) { event.preventDefault(); onNavigate(href); }
    }}>{content}</a> : <div className="rounded-lg border border-border p-3">{content}<p className="subtle">这一条暂时打不开，请重新搜索。</p></div>}</li>;
  };

  const groupLabels = { create: "快速创建", navigate: "跳转" } as const;
  return <>
    <Button variant="ghost" aria-label="搜索或执行命令" aria-keyshortcuts="Meta+K Control+K" title="搜索或执行命令（⌘K / Ctrl+K）" onClick={open}><MagnifyingGlass/><span className="hidden sm:inline">搜索</span></Button>
    <dialog ref={dialog} className="m-auto w-[min(42rem,calc(100vw-2rem))] max-w-[calc(100vw-2rem)] max-h-[85dvh] overflow-auto max-sm:p-4" aria-label="搜索与命令" onCancel={event => { event.preventDefault(); close(); }}>
      <div className="flex items-center justify-between gap-3"><h2 className="text-lg font-semibold">搜索与命令</h2><Button size="icon" variant="ghost" aria-label="关闭搜索" onClick={close}><X/></Button></div>
      <p className="subtle mt-2">按名称查找你能看到的项目、型号、品类和立项书；也可以选择下方命令。</p>
      <form className="my-4 flex flex-wrap gap-2" onSubmit={event => { event.preventDefault(); void search(); }}>
        <label className="min-w-0 flex-1 basis-full sm:basis-auto"><span className="sr-only">名称或命令</span><input ref={input} role="combobox" aria-expanded={ordered.length > 0} aria-controls="palette-commands" aria-autocomplete="list" aria-activedescendant={activeCommand ? `palette-${activeCommand.id}` : undefined} autoComplete="off" maxLength={200} value={query} placeholder="输入名称或命令" onKeyDown={onInputKey} onChange={event => { generation.current++; busy.current = false; setLoading(false); setError(""); if (!searchReady(event.target.value)) invalidate(); setActive(-1); setQuery(event.target.value); }}/></label>
        <label className="min-w-0 flex-1 sm:flex-none"><span className="sr-only">对象类型</span><select value={kind} onChange={event => { invalidate(); setKind(event.target.value as SearchKind); if (query.trim() && !searchReady(query)) void search(undefined, event.target.value as SearchKind); }}>{Object.entries(searchKinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <Button type="submit" disabled={loading || !query.trim()}><MagnifyingGlass/>搜索</Button>
      </form>
      <div role="listbox" id="palette-commands" aria-label="可执行的命令" hidden={!ordered.length} className="mb-4 border-b border-border pb-3">
        {groups.map(entry => <div role="group" key={entry.group} aria-labelledby={`palette-group-${entry.group}`}>
          <p id={`palette-group-${entry.group}`} role="presentation" className="px-2 pt-2 pb-1 text-[11px] text-[var(--text-tertiary)]">{groupLabels[entry.group]}</p>
          {entry.items.map(command => {
            const selected = command === activeCommand;
            return <div role="option" key={command.id} id={`palette-${command.id}`} aria-selected={selected} onMouseMove={() => { const index = ordered.indexOf(command); if (index !== active) setActive(index); }} onMouseDown={event => event.preventDefault()} onClick={() => run(command)} className={`flex min-h-9 cursor-pointer flex-wrap items-center gap-x-2.5 gap-y-0.5 rounded-md px-2 py-1.5 max-sm:min-h-11 ${selected ? "bg-muted" : ""}`}>
              {command.group === "create" ? <Plus size={15} className="shrink-0 text-[var(--text-subtle)]" aria-hidden="true"/> : <ArrowRight size={15} className="shrink-0 text-[var(--text-subtle)]" aria-hidden="true"/>}
              <span className="min-w-0 flex-1 truncate text-[13px]" title={command.label}>{command.label}</span>
              <span className={`text-xs text-[var(--text-subtle)] max-sm:basis-full max-sm:pl-[25px]${command.group === "navigate" ? " max-sm:hidden" : ""}`}>{command.hint}</span>
            </div>;
          })}
        </div>)}
      </div>
      {signalState === "loading" && !query.trim() && <p role="status" className="subtle mb-3">正在按当前权限读取可用命令…</p>}
      {signalState === "incomplete" && <div role="status" className="subtle mb-3 flex flex-wrap items-center gap-2"><span>部分权限暂未读回，相关命令没有显示。</span><Button size="xs" variant="ghost" onClick={() => void loadSignals()}>重新读取</Button></div>}
      {loading && !items.length && <p role="status" className="subtle">正在搜索…</p>}
      {error && <div role="alert" className="space-y-2"><p>{error}</p><Button variant="outline" disabled={loading} onClick={() => void search()}>重试搜索</Button></div>}
      {!loading && !error && !searched && query.trim() && !searchReady(query) && <p className="subtle">再输入一个字符，或按 Enter 搜索。</p>}
      {searched && !loading && items.length === 0 && <p role="status">没有找到名称里含“{query.trim()}”的{kind === "all" ? "项目、型号、品类或立项书" : searchKinds[kind]}。任务、问题和文件暂时不在搜索范围内，请到所在项目里查找。</p>}
      {missedKinds.length > 0 && <p role="status" className="subtle mb-2">{missedKinds.map(one => searchKinds[one]).join("、")}这次没有读到，可以重新搜索。</p>}
      <div aria-busy={loading || undefined} className={loading && items.length ? "opacity-60" : undefined}>{sections.map(section => <section key={section.kind} aria-label={`${searchKinds[section.kind]}搜索结果`} className="mb-4">
        {kind === "all" && <h3 className="mb-1.5 text-xs text-[var(--text-subtle)]">{searchKinds[section.kind]}</h3>}
        <ul className="space-y-2">{section.items.map(result)}</ul>
        {kind === "all" && moreKinds.includes(section.kind as SearchItem["kind"]) && <Button className="mt-2" size="xs" variant="ghost" disabled={loading} onClick={() => { setKind(section.kind); if (!searchReady(query)) void search(undefined, section.kind); }}>查看全部{searchKinds[section.kind]}<ArrowRight/></Button>}
      </section>)}</div>
      {cursor && !error && <Button className="mt-2" variant="outline" disabled={loading} onClick={() => void search(cursor)}>查看更多结果</Button>}
      {asOf && <p className="subtle mt-4 text-xs">按当前权限查询 · {formatMoment(asOf)}</p>}
      <p className="subtle mt-4 border-t border-border pt-3 text-[11px] max-sm:hidden">↑↓ 选择命令 · Enter 执行命令或搜索 · Esc 关闭 · 命令按你当前的权限列出，保存前仍需在原表单确认</p>
    </dialog>
  </>;
}
