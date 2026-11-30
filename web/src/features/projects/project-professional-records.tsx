"use client";
/* Operate: inherit the approved flat lists, quiet orange controls and eight-pixel
   surfaces. Read actual records first; a row opens the shared right-side detail
   drawer, from which the original controlled operation continues on demand. */
import { formatMoment } from "@/lib/format-time";
import { useEffect, useRef, useState } from "react";
import { ArrowClockwise, ArrowRight } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { SimilarHistory, SimilarHistoryLayout } from "@/features/xiaopai/similar-history/similar-history";
import { buildRecordPanels, readProfessionalBuilds, readProfessionalRecords, type ProfessionalApi, type ProfessionalReading, type ProfessionalRecord, type ProfessionalTarget } from "@/lib/professional-records";
import styles from "./project-professional.module.css";

export function ProjectProfessionalRecords({api,productId,projectId,panel,readVersion,initialBuild="",onCreateBuild,onEdit}:{api:ProfessionalApi;productId:string;projectId:string;panel:string;readVersion:number;initialBuild?:string;onCreateBuild?:()=>void;onEdit:(target:ProfessionalTarget)=>void}) {
  const [builds,setBuilds]=useState<Awaited<ReturnType<typeof readProfessionalBuilds>>|null>(null);
  const [build,setBuild]=useState(initialBuild),[reading,setReading]=useState<ProfessionalReading|null>(null);
  const [error,setError]=useState(""),[attempt,setAttempt]=useState(0),[query,setQuery]=useState(""),[history,setHistory]=useState(false),[detail,setDetail]=useState<ProfessionalRecord|null>(null);
    const needsBuild=buildRecordPanels.has(panel);
  const generation=useRef(0),[paging,setPaging]=useState(false),[pageError,setPageError]=useState("");
  const [routeBuild,setRouteBuild]=useState(initialBuild);
  if(routeBuild!==initialBuild){setRouteBuild(initialBuild);if(build!==initialBuild){setBuild(initialBuild);setReading(null);setDetail(null);}}
  async function moreHistory(){
    if(!reading?.nextCursor||paging)return;
    const version=generation.current,previous=reading;setPaging(true);setPageError("");
    try{const page=await readProfessionalRecords(api,productId,projectId,panel,build,previous.nextCursor);
      if(version!==generation.current)return;
      setReading({...page,rows:[...previous.rows,...page.rows.filter(row=>!previous.rows.some(old=>old.id===row.id))],unavailable:Math.max(previous.unavailable,page.unavailable)});
    }catch(e){if(version===generation.current){if([401,403].includes((e as {status?:number}).status??0)){setReading(null);setDetail(null);setError("你已无权查看这些记录。");}else setPageError(e instanceof Error?e.message:"历史记录加载失败，请重试。");}}
    finally{if(version===generation.current)setPaging(false);}
  }
  useEffect(()=>{let active=true;const version=++generation.current;
    void Promise.resolve().then(async()=>{if(!active)return;setBuilds(null);setReading(null);setError("");setDetail(null);setPaging(false);setPageError("");try{
      if(needsBuild){const data=await readProfessionalBuilds(api,productId,projectId);if(!active)return;setBuilds(data);if(build&&!data.items.some(r=>r.id===build))throw new Error("找不到这个试制轮次，请选择其他轮次。");const next=build&&data.items.some(r=>r.id===build)?build:!build&&data.items.length===1?data.items[0].id:"";if(next!==build){setBuild(next);return;}if(!next)return;}
      const data=await readProfessionalRecords(api,productId,projectId,panel,build);if(active)setReading(data);
    }catch(e){if(active){setReading(null);setError(e instanceof Error?e.message:"记录加载失败。");}}});return()=>{active=false;generation.current=version+1;};
  },[api,productId,projectId,panel,build,needsBuild,readVersion,attempt]);
  const rows=reading?.rows.filter(r=>(history||!r.historical)&&`${r.title} ${r.kind} ${r.status}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()))??[];
  return <section className={styles.records} aria-label="记录">
    <div className={styles.recordToolbar}>
      {needsBuild&&<label>试制轮次<select aria-label="试制轮次" value={build} disabled={!builds} onChange={e=>setBuild(e.target.value)}><option value="">选择轮次</option>{build&&!builds?.items.some(r=>r.id===build)&&<option value={build}>{builds?"找不到该轮次":"正在加载…"}</option>}{builds?.items.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></label>}
      <label className={styles.recordSearch}>查找记录<input type="search" aria-label="查找记录" placeholder="搜索名称、类型或状态" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <label className={styles.historyToggle}><input type="checkbox" checked={history} onChange={e=>setHistory(e.target.checked)}/>包含历史版本</label>
      <Button size="sm" variant="ghost" aria-label="刷新记录" onClick={()=>setAttempt(n=>n+1)}><ArrowClockwise size={14}/></Button>
    </div>
    {error?<div role="alert" className={styles.readNotice}><p>{error}</p><Button size="sm" variant="outline" onClick={()=>setAttempt(n=>n+1)}>重试</Button></div>:needsBuild&&!builds?<p role="status">正在加载…</p>:needsBuild&&!build?<p className={styles.readNotice}>{builds?.items.length?"选择试制轮次查看记录。":builds?.incomplete || builds?.unavailable ? "目前没有可读的试制轮次。":"还没有试制轮次。由项目负责人选择工程和制造配置后建立。"} {!builds?.items.length && !builds?.incomplete && !builds?.unavailable && onCreateBuild && <Button size="xs" variant="outline" onClick={onCreateBuild}>新建试制轮次</Button>}</p>:!reading?<p role="status">正在加载记录…</p>:<>
      {((reading.incomplete&&!reading.nextCursor)||reading.unavailable>0||builds?.incomplete||!!builds?.unavailable)&&<p className={styles.readNotice}>部分记录未能加载，列表可能不完整。</p>}
      <div className={styles.recordScroll}><table><thead><tr><th>记录</th><th>类型</th><th>状态</th><th>版本与来源</th><th>保存时间</th></tr></thead><tbody>{rows.map(row=><tr key={row.id}><td><button className={styles.recordLink} aria-expanded={detail?.id===row.id} aria-controls={`professional-record-detail-${panel}`} onClick={()=>setDetail(row)}>{row.title}<ArrowRight size={12}/></button></td><td>{row.kind}</td><td>{row.status}</td><td>{row.revision?`v${row.revision} · `:""}{row.historical?"历史版本":row.source}</td><td>{row.at?formatMoment(row.at):"未登记"}</td></tr>)}</tbody></table></div>
      {pageError&&<p role="alert" className={styles.readNotice}>{pageError}</p>}
      {reading.nextCursor&&<Button size="sm" variant="outline" disabled={paging} onClick={()=>{setHistory(true);void moreHistory();}}>{paging?"正在加载…":"加载更早记录"}</Button>}
      {!rows.length&&<p className={styles.readNotice}>{query?"没有匹配的记录。":"还没有记录。"}</p>}
    </>}
    {detail&&<DetailSheet title="记录详情" onClose={()=>setDetail(null)}><section id={`professional-record-detail-${panel}`} className={styles.recordDetail} aria-label="记录详情"><SimilarHistoryLayout history={(panel === "quality" || panel === "followup") && detail.target.issue ? <SimilarHistory api={api} productId={productId} issueId={detail.target.issue} versionId={detail.id}/> : panel === "changes" && detail.target.change ? <SimilarHistory api={api} productId={productId} changeId={detail.target.change} versionId={detail.id}/> : null}><h2>{detail.title}</h2><p className={styles.detailMeta}>{detail.kind} · {detail.status} · {detail.source}{detail.historical?" · 历史版本":""}</p><dl>{detail.facts.map(([name,text])=><div key={name}><dt>{name}</dt><dd>{text}</dd></div>)}</dl><Button size="sm" onClick={()=>{const target=detail.target;setDetail(null);onEdit(target);}}>办理<ArrowRight size={12}/></Button></SimilarHistoryLayout></section></DetailSheet>}
  </section>;
}
