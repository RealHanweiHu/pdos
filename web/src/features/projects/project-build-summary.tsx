"use client";

import { decimalText } from "@/lib/product-view";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { ExportButton } from "@/features/exports/export-button";
import { exportHref } from "@/features/exports/lib/export-download";
import { readBuildTestSummary, readProjectBuilds, type ProjectBuildApi, type ProjectBuildRecord, type ProjectBuildScope } from "@/lib/project-build-summary";
import { ProjectBuildOutput } from "./project-build-output";
import { ProjectBuildReadiness } from "./project-build-readiness";
import styles from "./project-build-summary.module.css";

type Props = ProjectBuildScope & { api: ProjectBuildApi; principalId: string; readVersion: number; initialBuild?: string; onCreate?: () => void };
type BuildReading = Awaited<ReturnType<typeof readProjectBuilds>>;
type TestReading = Awaited<ReturnType<typeof readBuildTestSummary>>;
const typeNames: Record<string, string> = { prototype: "原型验证", tool_trial: "试模 / 工装试验", pilot: "试产验证" };
const runStates: Record<string, string> = { planned: "已计划", running: "已开测", voided: "已作废", results_pending: "待复核", reviewed: "已复核", disposed: "已处置" };
const resultNames: Record<string, string> = { pending: "未判定", pass: "通过", fail: "未通过", indeterminate: "无法判定", invalid: "无效" };
const print = (value: unknown) => value === null || value === undefined || value === "" ? "未填写" : typeof value === "object" ? JSON.stringify(value) : String(value);
const sourceState = (value: unknown) => value === "current" ? "依据有效" : value === "needs_recheck" ? "依据需重新确认" : "依据状态未知";
function workHref(scope: ProjectBuildScope, buildId: string, view: string, task: string, target: {request?:string;run?:string} = {}) {
  return `/?${new URLSearchParams({ area: "category", category: scope.categoryId, bench: "projects", product: scope.productId, project: scope.projectId, build: buildId, view, task, ...target })}`;
}
export function ProjectBuildSummary(props: Props) {
  return <ScopedBuildSummary key={JSON.stringify([props.principalId, props.categoryId, props.productId, props.projectId, props.readVersion])} {...props}/>;
}
function ScopedBuildSummary({ api, categoryId, productId, projectId, initialBuild, onCreate }: Props) {
  const [attempt, setAttempt] = useState(0);
  const [reading, setReading] = useState<{ api: ProjectBuildApi; attempt: number; data: BuildReading | null; error: string } | null>(null);
  const [selection, setSelection] = useState<{ api: ProjectBuildApi; attempt: number; id: string; target?: string } | null>(null);
  const current = reading?.api === api && reading.attempt === attempt ? reading : null;
  const data = current?.data ?? null, error = current?.error ?? "";
  const selectedId = selection?.api === api && selection.attempt === attempt && selection.target === initialBuild ? selection.id : initialBuild;
  const selected = data?.items.find(item => item.id === selectedId);
  const rejectAccess = useCallback((message: string) => setReading({ api, attempt, data: null, error: message }), [api, attempt]);
  const scope = { categoryId, productId, projectId };
  useEffect(() => {
    let active = true;
    void readProjectBuilds(api, { categoryId, productId, projectId }).then(value => { if (active) setReading({ api, attempt, data: value, error: "" }); })
      .catch(failure => { if (active) setReading({ api, attempt, data: null, error: (failure as Error).message }); });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, attempt]);
  return <div className={styles.content}>
    <section className={styles.panel} aria-label="本项目试制轮次">
      <header className={styles.heading}><h2>试制轮次</h2>{onCreate && <Button size="sm" onClick={onCreate}>新建试制轮次</Button>}<Button type="button" variant="outline" size="xs" onClick={() => setAttempt(value => value + 1)}>刷新</Button></header>
      {error ? <div className={styles.notice} role="alert"><p>没能读取试制轮次：{error}</p><Button type="button" variant="outline" size="xs" onClick={() => setAttempt(value => value + 1)}>重试</Button></div> : !data ? <p className={styles.notice} role="status">正在读取…</p> : <>
        {(data.unavailableCount > 0 || data.hasMore) && <p className={styles.note}>{data.unavailableCount > 0 && `另有 ${data.unavailableCount} 条记录你无权查看。`}{data.hasMore && "还有更多未显示。"}</p>}
        {data.items.length > 0 ? <div className={styles.scroll}><table className={styles.table}><thead><tr><th>轮次 / 目的</th><th>工程配置</th><th>制造配置</th><th>计划数量</th><th>计划时间</th><th>状态</th><th></th></tr></thead><tbody>{data.items.map(item => <tr key={item.id} data-selected={selected?.id === item.id}>
          <td><button type="button" className={styles.name} aria-label={`查看 ${item.name} 轮次摘要`} aria-pressed={selected?.id === item.id} onClick={() => setSelection({ api, attempt, id: item.id, target: initialBuild })}>{item.name}</button><small>{typeNames[item.type] ?? item.type} · v{item.revision}</small><small>{item.purpose}</small></td>
          <td>{item.engineering_configuration.name}<small>v{item.engineering_configuration.revision}</small></td><td>{item.manufacturing_configuration.name}<small>v{item.manufacturing_configuration.revision}</small></td>
          <td className={styles.mono}>{decimalText(item.planned_quantity)} {item.unit}</td><td><span>{print(item.planned_start)}</span><small>至 {print(item.planned_end)}</small></td><td>{item.status === "planned" ? "已计划" : item.status}<small>{item.source_status === "current" ? "依据有效" : "依据需重新确认"}</small></td>
          <td><a className={styles.link} href={workHref(scope, item.id, "builds", "prepare")}>打开<ArrowRight size={12} aria-hidden="true"/></a></td>
        </tr>)}</tbody></table></div> : <p className={styles.notice}>{data.unavailableCount > 0 || data.hasMore ? "没有可显示的轮次（部分记录未显示）。" : "还没有试制轮次。项目负责人选定工程配置与制造配置后，可在这里建立首轮。"}</p>}
      </>}
    </section>
    {selected && <SelectedBuild key={`${selected.id}:${selected.revision}`} api={api} scope={scope} build={selected} builds={data!.items} onAccessRejected={rejectAccess}/>}
  </div>;
}
function SelectedBuild({ api, scope, build, builds, onAccessRejected }: { api: ProjectBuildApi; scope: ProjectBuildScope; build: ProjectBuildRecord; builds: ProjectBuildRecord[]; onAccessRejected: (message: string) => void }) {
  const [attempt, setAttempt] = useState(0);
  const [reading, setReading] = useState<{ api: ProjectBuildApi; attempt: number; data: TestReading | null; error: string } | null>(null);
  const current = reading?.api === api && reading.attempt === attempt ? reading : null;
  const data = current?.data ?? null, error = current?.error ?? "";
  const { categoryId, productId, projectId } = scope;
  useEffect(() => {
    let active = true;
    void readBuildTestSummary(api, { categoryId, productId, projectId }, build).then(value => { if (active) setReading({ api, attempt, data: value, error: "" }); })
      .catch(failure => { if (active) {
        const failed = failure as Error & { status?: number };
        setReading({ api, attempt, data: null, error: failed.message });
        if (failed.status !== 503) onAccessRejected(`没能读取这个轮次，已隐藏：${failed.message}`);
      } });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, build, attempt, onAccessRejected]);
  const fixed = data?.build, previous = fixed?.previous_build_id ? builds.find(item => item.id === fixed.previous_build_id) : undefined;
  return <section className={styles.panel} aria-label="试制轮次摘要">
    <header className={styles.heading}><h3>试制轮次摘要</h3><span className={styles.actions}><ExportButton exportUrl={exportHref("test-summary", { categoryId, productId }, build.id)} label="导出测试汇总"/><Button type="button" size="xs" variant="outline" onClick={() => setAttempt(value => value + 1)}>刷新摘要</Button></span></header>
    {error ? <div className={styles.notice} role="alert"><p>没能读取摘要：{error}</p><Button type="button" size="xs" variant="outline" onClick={() => setAttempt(value => value + 1)}>重试</Button></div> : !data || !fixed ? <p className={styles.notice} role="status">正在读取摘要…</p> : <>
      <dl className={styles.facts}><div><dt>Build</dt><dd>{fixed.name} · v{fixed.revision}</dd></div><div><dt>目的</dt><dd>{fixed.purpose}</dd></div><div><dt>计划数量</dt><dd className={styles.mono}>{decimalText(fixed.planned_quantity)} {fixed.unit}</dd></div><div><dt>前轮</dt><dd>{fixed.previous_build_id ? previous?.name ?? "（名称未知）" : "无"}</dd></div><div><dt>工程配置</dt><dd>{fixed.engineering_configuration.name} · v{fixed.engineering_configuration.revision}</dd></div><div><dt>制造配置</dt><dd>{fixed.manufacturing_configuration.name} · v{fixed.manufacturing_configuration.revision}</dd></div><div className={styles.full}><dt>验证目标</dt><dd>{print(fixed.verification_objectives)}</dd></div><div className={styles.full}><dt>处置要求</dt><dd>{print(fixed.disposition_plan)}</dd></div></dl>
      <details className={styles.details}><summary>版本与依据状态</summary><dl className={styles.identityFacts}><div><dt>轮次编号</dt><dd>{fixed.id} · v{fixed.revision}</dd></div><div><dt>项目版本</dt><dd>v{fixed.project_revision}</dd></div>{[["工程配置", fixed.engineering_configuration], ["制造配置", fixed.manufacturing_configuration]].map(([label, value]) => { const config = value as ProjectBuildRecord["engineering_configuration"]; return <div key={String(label)}><dt>{String(label)}</dt><dd>{config.name} · v{config.revision}<small>{config.id} · {sourceState(config.source_status)}</small></dd></div>; })}<div><dt>前轮标识</dt><dd>{print(fixed.previous_build_id)}</dd></div></dl></details>
      <div className={styles.actions}><a className={styles.link} href={workHref(scope, fixed.id, "builds", "prepare")}>打开试制轮次<ArrowRight size={12}/></a><a className={styles.link} href={workHref(scope, fixed.id, "verification", "results")}>测试结果与处置<ArrowRight size={12}/></a><a className={styles.link} href={workHref(scope, fixed.id, "verification", "handoff")}>交样与接收<ArrowRight size={12}/></a></div>
      <ProjectBuildReadiness scope={scope} build={fixed}/>
      <ProjectBuildOutput api={api} scope={scope} build={fixed} onAccessRejected={onAccessRejected}/>
      <header className={styles.heading}><h3>测试记录</h3><span>{`${data.testRunCount} 个测试运行${data.unavailableCount > 0 || data.hasMore || data.unindexedRunCount > 0 ? "（部分未显示）" : ""}`}</span></header>
      {data.unavailableCount > 0 && <p className={styles.notice}>另有 {data.unavailableCount} 条测试记录你无权查看。</p>}{data.hasMore && <p className={styles.notice}>还有更多测试记录未显示。</p>}
      {data.unindexedRunCount > 0 && <p className={styles.notice}>{data.unindexedRunCount} 个历史运行未显示。</p>}
      {data.runs.length > 0 ? <div className={styles.runs}>{data.runs.map(run => <article className={styles.run} key={run.runId}>
        <h4>{run.request.title} · Run v{run.revision}</h4><small>{run.requestRevision === run.request.revision ? `请求 v${run.requestRevision}` : `运行基于请求 v${run.requestRevision} · 请求当前 v${run.request.revision}`} · {runStates[run.status] ?? run.status} · {run.sourceStatus === "current" ? "依据有效" : "依据需重新确认"}</small>
        <p>{run.currentProjection ? <>{resultNames[run.currentProjection.result] ?? run.currentProjection.result}{(run.sourceStatus !== "current" || run.currentProjection.sourceStatus !== "current") && " · 依据需重新确认"}</> : "还没有判定。"}</p>
        <p>范围：样件 {print(run.coverage.sampleCount)} · 测试项 {print(run.coverage.itemCount)} · 配对 {print(run.coverage.pairCount)}</p><small>已测 {print(run.coverage.measuredPairCount)} · 未测 {print(run.coverage.missingPairCount)}</small>
        <details><summary>详情与测量原值</summary>
          <dl className={styles.identityFacts}><div><dt>运行标识 / 版本</dt><dd>{run.runId} · v{run.revision}<small>版本标识 {run.versionId}</small></dd></div><div><dt>请求标识 / 版本</dt><dd>{run.request.id} · v{run.requestRevision}</dd></div><div><dt>请求当前版本</dt><dd>v{run.request.revision} · {sourceState(run.request.sourceStatus)}</dd></div><div><dt>创建时间</dt><dd>{run.createdAt}</dd></div>{run.currentProjection && <div><dt>判定版本</dt><dd>{run.currentProjection.id} · v{run.currentProjection.revision}<small>对应运行 v{run.currentProjection.runRevision} · {sourceState(run.currentProjection.sourceStatus)}</small></dd></div>}
          {([ ["开测", run.runSnapshot.actual_start], ["结束", run.runSnapshot.actual_end], ["最终结果返回", run.runSnapshot.final_result] ] as const).map(([label, clock]) => <div key={label}><dt>{label}时间</dt><dd>{clock ? <><time dateTime={clock.occurred_at}>{clock.occurred_at}</time> · {clock.original_timezone}<small>登记时间：{clock.received_at}</small></> : "未记录"}</dd></div>)}</dl>
          {run.runSnapshot.measurements.length > 0 ? <div className={styles.scroll}><table className={styles.measurements}><thead><tr><th>样件标识</th><th>测试项标识</th><th>原值 / 单位</th><th>观测时间</th></tr></thead><tbody>{run.runSnapshot.measurements.map(value => <tr key={value.id}><td>{value.coverage.sample_id}</td><td>{value.coverage.item_id}</td><td>{value.raw_value ?? "无原值"} {value.unit ?? "无单位"}</td><td>{value.observed_at ?? "未记录"}<small>{value.observed_timezone ?? "无时区"}</small></td></tr>)}</tbody></table></div> : <p>还没有测量值。</p>}
          {([ ["专业结论", run.runSnapshot.professional_conclusion], ["处置意见", run.runSnapshot.disposition] ] as const).map(([label, conclusion]) => conclusion && typeof conclusion.text === "string" && typeof conclusion.actor_id === "string" ? <div className={styles.statement} key={label}><p>{label}：{conclusion.text}</p><small>签字人：{conclusion.actor_id}</small></div> : null)}
          <a className={styles.link} href={workHref(scope, fixed.id, "verification", "results", {request:run.request.id,run:run.runId})}>查看完整记录<ArrowRight size={12}/></a>
        </details>
      </article>)}</div> : <p className={styles.notice}>{data.unavailableCount > 0 || data.hasMore || data.unindexedRunCount > 0 ? "没有可显示的测试运行（部分记录未显示）。" : "还没有测试运行。"}</p>}
    </>}
  </section>;
}
