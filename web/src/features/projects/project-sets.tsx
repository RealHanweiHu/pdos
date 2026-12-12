"use client";
import { useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { ArrowClockwise, ArrowLeft, MagnifyingGlass, PencilSimple, Plus, Stack } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { Person } from "@/components/ui/list-rows";
import { clearBrowserReadCache } from "@/lib/browser-api";
import { readPortfolio, rememberPortfolioProject, type PortfolioApi, type PortfolioProject } from "@/lib/portfolio-reads";
import { memberHealth, memberStage, setLane, setLaneNames, setLaneOrder, setProgress } from "./lib/project-set-health";
import s from "../shell/organization.module.css";
import own from "./project-sets.module.css";

type Set = { id: string; revision: number; name: string; description: string };
type Link = { project_id: string; set_id: string | null; revision: number };
type Data = { items: Set[]; links: Link[]; projects: PortfolioProject[] };
type Pending = { path: string; body: Record<string, unknown>; kind: "save" | "move" };
type Props = { api: PortfolioApi; principalId: string; onOpenProject: (categoryId: string, projectId: string) => void };
const mixTones = [["success", "正常"], ["warning", "需关注"], ["danger", "阻塞"], ["neutral", "未知"]] as const;
/** A 60px bar of member health (memberHealth tones); the counts stay readable in the label. */
function HealthMix({ members }: { members: PortfolioProject[] }) {
  if (!members.length) return <span>{setProgress(members)}</span>;
  const counts = mixTones.map(([tone, label]) => ({ tone, label, value: members.filter(member => memberHealth(member).tone === tone).length })).filter(item => item.value);
  const text = counts.map(item => `${item.label} ${item.value}`).join("，");
  return <span className={own.mix} title={text}><span className={own.mixTrack} role="img" aria-label={`成员健康度：${text}`}>{counts.map(item => <i key={item.tone} data-tone={item.tone} style={{ flexGrow: item.value }}/>)}</span><span>{setProgress(members)}</span></span>;
}

export function ProjectSets(props: Props) { return <Sets key={props.principalId} {...props}/>; }
function Sets({ api, principalId, onOpenProject }: Props) {
  const [data, setData] = useState<Data | null>(null), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [selected, select] = useState(""), [layout, setLayout] = useState("list"), [query, setQuery] = useState("");
  const [editor, setEditor] = useState<Set | null>(null), [name, setName] = useState(""), [description, setDescription] = useState("");
  const [picking, setPicking] = useState(false), [checked, setChecked] = useState<string[]>([]), [search, setSearch] = useState("");
  const [pending, setPending] = useState<Pending | null>(null), [busy, setBusy] = useState(false);
  const alive = useRef(false), lock = useRef(false), generation = useRef(0);
  const key = `pdos:project-sets:${principalId}:pending:v1`;
  const load = useCallback(async () => { const seq = ++generation.current; try { const [sets, portfolio] = await Promise.all([api<{ items: Set[]; links: Link[] }>("v1/project-sets"), readPortfolio(api)]); if (!alive.current || seq !== generation.current) return; setData({ ...sets, projects: portfolio.projects }); if (portfolio.readErrors.length) setNotice(portfolio.readErrors.map(e => e.message).join(" ")); } catch (e) { if (alive.current && seq === generation.current) { setData(null); setError((e as Error).message); } } }, [api]);
  useEffect(() => { const counter = generation; alive.current = true; void Promise.resolve().then(() => { try { const saved = JSON.parse(localStorage.getItem(key) ?? "null"); if (saved && ["v1/project-sets", "v1/project-sets/move"].includes(saved.path) && saved.body?.request_key) setPending(saved); } catch { /* No saved operation. */ } void load(); }); return () => { alive.current = false; ++counter.current; }; }, [key, load]);
  async function execute(request: Pending) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try { localStorage.setItem(key, JSON.stringify(request)); setPending(request); const result = await api<Set>(request.path, request.body); if (!alive.current) return; localStorage.removeItem(key); setPending(null); if (request.kind === "save") { select(result.id); setEditor(null); setNotice("项目集已保存，组织内同事可以继续维护。"); } else { setPicking(false); setChecked([]); setNotice("项目归属已更新。"); } await load(); }
    catch (e) { if (alive.current) { const failure = e as Error & { status?: number }; setError(failure.message); if (failure.status && failure.status >= 400 && failure.status < 500) { localStorage.removeItem(key); setPending(null); await load(); } } }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  const deferredQuery = useDeferredValue(query);
  const deferredSearch = useDeferredValue(search);
  const { linksByProject, membersBySet, setsById } = useMemo(() => {
    const byProject = new Map<string, Link>();
    const bySet = new Map<string, PortfolioProject[]>();
    const byId = new Map<string, Set>();
    if (data) {
      for (const item of data.items) byId.set(item.id, item);
      for (const link of data.links) byProject.set(link.project_id, link);
      for (const project of data.projects) {
        const setId = byProject.get(project.project.id)?.set_id;
        if (!setId) continue;
        const bucket = bySet.get(setId);
        if (bucket) bucket.push(project); else bySet.set(setId, [project]);
      }
    }
    return { linksByProject: byProject, membersBySet: bySet, setsById: byId };
  }, [data]);
  const active = selected ? setsById.get(selected) : undefined;
  const members = (id: string) => membersBySet.get(id) ?? [];
  const shown = active ? members(active.id) : [];
  const linkFor = (id: string) => linksByProject.get(id);
  function edit(value?: Set) { setEditor(value ?? { id: "", revision: 0, name: "", description: "" }); setName(value?.name ?? ""); setDescription(value?.description ?? ""); }
  function move(ids: string[], target: string | null) { void execute({ path: "v1/project-sets/move", kind: "move", body: { set_id: target, projects: ids.map(id => ({ project_id: id, expected_revision: linkFor(id)?.revision ?? 0 })), request_key: crypto.randomUUID() } }); }
  const disabled = busy || !!pending;
  const sets = data?.items.filter(item => `${item.name} ${item.description}`.toLocaleLowerCase().includes(deferredQuery.toLocaleLowerCase())) ?? [];
  const options = data?.projects.filter(p => linkFor(p.project.id)?.set_id !== selected && `${p.project.name} ${p.category.name}`.toLocaleLowerCase().includes(deferredSearch.toLocaleLowerCase())) ?? [];
  return <section className={s.page} aria-label="项目集">
    {active && <Button size="xs" variant="ghost" onClick={() => { select(""); setPicking(false); setEditor(null); }}><ArrowLeft/>项目集</Button>}
    <header className="workspace-page-heading"><div><h1>{active?.name ?? "项目集"}</h1>{active?.description && <p>{active.description}</p>}</div><div className={s.actions}><Button size="icon-xs" variant="ghost" aria-label="刷新项目集" disabled={disabled} onClick={() => { setError(""); clearBrowserReadCache(); void load(); }}><ArrowClockwise/></Button>{active && <Button size="sm" variant="ghost" disabled={disabled} onClick={() => edit(active)}><PencilSimple/>编辑</Button>}<Button size="sm" variant="outline" disabled={disabled} onClick={() => active ? (setPicking(!picking), setChecked([])) : edit()}><Plus/>{active ? "移入项目" : "新建项目集"}</Button></div></header>
    {error && <p className={s.notice} role="alert">{error}</p>}{notice && <p className={s.notice} role="status">{notice}</p>}{pending && <div className={s.notice}>保存结果待确认，重试将使用同一个请求。<Button size="xs" variant="outline" disabled={busy} onClick={() => void execute(pending)}>再试一次</Button></div>}
    {editor && <form className={s.editor} onSubmit={e => { e.preventDefault(); if (!name.trim()) return; void execute({ path: "v1/project-sets", kind: "save", body: { set_id: editor.id || null, expected_revision: editor.revision, name: name.trim(), description, request_key: crypto.randomUUID() } }); }}><h2>{editor.id ? "编辑项目集" : "新建项目集"}</h2><fieldset disabled={disabled}><label>名称<input autoFocus required maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="例如：便携充气产品线"/></label><label>说明<textarea maxLength={500} value={description} onChange={e => setDescription(e.target.value)} placeholder="这些项目共同要达成什么？（选填）"/></label><div className={s.actions}><Button type="button" size="xs" variant="ghost" onClick={() => setEditor(null)}>取消</Button><Button type="submit" size="xs" disabled={!name.trim()}>保存</Button></div></fieldset></form>}
    {active && picking && <div className={s.picker}><div className={s.filters}><label className={s.search}><MagnifyingGlass size={14}/><input type="search" aria-label="搜索可移入项目" placeholder="搜索项目…" value={search} onChange={e => setSearch(e.target.value)}/></label><Button size="xs" variant="ghost" disabled={disabled} onClick={() => setChecked([...new Set([...checked,...options.map(p => p.project.id)])])}>全选搜索结果</Button><Button size="xs" variant="ghost" onClick={() => setChecked([])}>清空已选</Button></div><div className={s.pickerList}>{options.map(p => <label key={p.project.id}><input type="checkbox" disabled={disabled} checked={checked.includes(p.project.id)} onChange={e => setChecked(ids => e.target.checked ? [...ids,p.project.id] : ids.filter(id => id !== p.project.id))}/>{p.project.name}<small>{data?.items.find(item => item.id === linkFor(p.project.id)?.set_id)?.name ?? "未归类"}</small></label>)}{!options.length && <p className={s.notice}>没有可移入的项目。</p>}</div><div className={s.actions}><span className={s.muted}>已选 {checked.length} 项 · 移入后离开原项目集</span><Button size="xs" variant="ghost" onClick={() => setPicking(false)}>取消</Button><Button size="xs" disabled={disabled || !checked.length} onClick={() => move(checked, active.id)}>移入项目</Button></div></div>}
    {!active && <div className="workspace-toolbar"><nav className="workspace-view-tabs" aria-label="项目集显示方式"><button aria-pressed={layout === "list"} onClick={() => setLayout("list")}>列表</button><button aria-pressed={layout === "board"} onClick={() => setLayout("board")}>看板</button></nav><div className="workspace-toolbar-controls"><label className="workspace-toolbar-search"><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索项目集" placeholder="搜索项目集…" value={query} onChange={e => setQuery(e.target.value)}/></label></div></div>}
    {!data ? error ? <div className={s.empty}><Button variant="outline" size="xs" onClick={() => void load()}>重新读取</Button></div> : <ListSkeleton label="正在读取项目集…" rows={3}/> : active ? <><ul className="workspace-rows" aria-label="项目集成员">{shown.map(p => { const health = memberHealth(p); return <li key={p.project.id} className="workspace-row" data-static="">
      <span className="workspace-row-lead"><span className="workspace-dot" data-tone={health.tone === "success" || health.tone === "warning" || health.tone === "danger" ? health.tone : "hollow"} aria-hidden="true"/></span>
      <span className="workspace-row-main"><button type="button" className="workspace-row-title" onClick={() => { rememberPortfolioProject(api, principalId, p); onOpenProject(p.category.id, p.project.id); }}>{p.project.name}</button><span className="workspace-row-sub">{p.category.name}</span></span>
      <span className="workspace-row-meta"><span className="workspace-chip">{memberStage(p)}</span><span title={health.reason}>{health.label}</span><Person name={p.project.owner_name ?? "待确认"}/><select className={own.membership} aria-label={`${p.project.name}所属项目集`} disabled={disabled} value={linkFor(p.project.id)?.set_id ?? ""} onChange={e => move([p.project.id], e.target.value || null)}><option value="">未归类</option>{data.items.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></span>
    </li>; })}</ul>{!shown.length && <div className={s.empty}>暂无可见项目，移入项目开始整理。</div>}</> : !sets.length ? <EmptyState icon={query ? <MagnifyingGlass/> : <Stack/>} title={query ? "没有匹配的项目集" : "还没有项目集"} hint={query ? "换个关键词，或清空搜索查看全部项目集。" : "把相关项目归在一起，统一查看进展与健康度。"} action={!query && <Button size="sm" variant="outline" disabled={disabled} onClick={() => edit()}><Plus/>新建项目集</Button>}/> : layout === "list" ? <ul className="workspace-rows" aria-label="项目集列表">{sets.map(item => { const list = members(item.id); return <li key={item.id}><button type="button" className="workspace-row" aria-label={`打开${item.name}`} onClick={() => select(item.id)}>
      <span className="workspace-row-lead"><Stack size={15} aria-hidden="true"/></span>
      <span className="workspace-row-main"><span className="workspace-row-title">{item.name}</span>{item.description && <span className="workspace-row-sub" title={item.description}>{item.description}</span>}</span>
      <span className="workspace-row-meta"><HealthMix members={list}/><span className="workspace-chip">{list.length} 个项目</span></span>
    </button></li>; })}</ul> : <div className={s.board}>{setLaneOrder.map(lane => { const inLane = sets.filter(item => setLane(members(item.id)) === lane); return <section className={s.lane} key={lane} aria-label={`${setLaneNames[lane]}项目集`}><h2>{setLaneNames[lane]} <span className={own.count}>{inLane.length}</span></h2>{inLane.map(item => <button className={s.card} key={item.id} onClick={() => select(item.id)}><strong>{item.name}</strong><p>{item.description || "暂无说明"}</p><span className={s.muted}>{members(item.id).length} 个可见项目 · {setProgress(members(item.id))}</span></button>)}{!inLane.length && <p className={s.muted}>暂无项目集</p>}</section>; })}</div>}
  </section>;
}
