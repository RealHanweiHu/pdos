"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { ProjectBuildApi, ProjectBuildRecord, ProjectBuildScope } from "@/lib/project-build-summary";
import { readProjectBuildOutput } from "@/features/projects/lib/project-build-output";
import styles from "./project-build-output.module.css";

type Props = { api: ProjectBuildApi; scope: ProjectBuildScope; build: ProjectBuildRecord; onAccessRejected?: (message: string) => void };
type OutputReading = Awaited<ReturnType<typeof readProjectBuildOutput>>;
type ActualConfiguration = OutputReading["actualConfigurations"][number];
type Lot = OutputReading["lots"][number];
type Sample = OutputReading["samples"][number];
const registered = (value: string | null) => value === null || !value.trim() ? "未登记" : value;
const sourceState = (value: "current" | "needs_recheck") => value === "current" ? "依据有效" : "依据需重新确认";
const nature = (value: "real" | "synthetic") => value === "synthetic" ? "演练数据" : "实物记录";

export function ProjectBuildOutput(props: Props) {
  const { categoryId, productId, projectId } = props.scope;
  return <ScopedBuildOutput key={JSON.stringify([categoryId, productId, projectId, props.build.id, props.build.revision])} {...props} />;
}

function ScopedBuildOutput({ api, scope, build, onAccessRejected }: Props) {
  const { categoryId, productId, projectId } = scope;
  const [attempt, setAttempt] = useState(0);
  const [reading, setReading] = useState<{ api: ProjectBuildApi; build: ProjectBuildRecord; attempt: number; data: OutputReading | null; error: string } | null>(null);
  const live = useRef<{ api: ProjectBuildApi; build: ProjectBuildRecord; attempt: number; onAccessRejected: Props["onAccessRejected"] } | null>(null);
  useLayoutEffect(() => {
    const input = { api, build, attempt, onAccessRejected };
    live.current = input;
    return () => { if (live.current === input) live.current = null; };
  }, [api, build, attempt, onAccessRejected]);
  const current = reading?.api === api && reading.build === build && reading.attempt === attempt ? reading : null;
  const data = current?.data ?? null, error = current?.error ?? "";
  useEffect(() => {
    let active = true;
    const isCurrent = () => active && live.current?.api === api && live.current.build === build && live.current.attempt === attempt && live.current.onAccessRejected === onAccessRejected;
    void readProjectBuildOutput(api, { categoryId, productId, projectId }, build).then(value => {
      if (isCurrent()) setReading({ api, build, attempt, data: value, error: "" });
    }).catch(failure => {
      if (!isCurrent()) return;
      const failed = failure as Error & { status?: number };
      const message = failed instanceof Error ? failed.message : "没能读取产出与样件。";
      setReading({ api, build, attempt, data: null, error: message });
      if (failed?.status !== 503) onAccessRejected?.(`没能读取这个 Build，已隐藏：${message}`);
    });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, build, attempt, onAccessRejected]);
  const partial = !!data && (data.productUnavailableCount > 0 || data.productHasMore);
  return <section className={styles.panel} aria-label="产出批次与样件">
    <header className={styles.heading}><h3>产出批次与样件</h3><Button type="button" size="xs" variant="outline" onClick={() => setAttempt(value => value + 1)}>刷新产出与样件</Button></header>
    {error ? <div className={styles.notice} role="alert"><p>没能读取产出与样件：{error}</p><Button type="button" size="xs" variant="outline" onClick={() => setAttempt(value => value + 1)}>重试</Button></div> : !data ? <p className={styles.notice} role="status">正在读取产出与样件…</p> : <>
      {data.productUnavailableCount > 0 && <p className={styles.notice}>另有 {data.productUnavailableCount} 条记录你无权查看。</p>}
      {data.productHasMore && <p className={styles.notice}>还有更多记录未显示。</p>}
      <div className={styles.section}><h4>实际配置</h4>
        {data.actualConfigurations.length ? <div className={styles.configs}>{data.actualConfigurations.map(value => <Configuration key={value.id} value={value} />)}</div> : <p className={styles.empty}>{partial ? "没有可显示的实际配置（部分记录未显示）。" : "还没有实际配置。"}</p>}
      </div>
      <div className={styles.section}><h4>产出批次</h4>
        {data.lots.length ? <div className={styles.lots}>{data.lots.map(value => <LotRecord key={value.id} value={value} data={data} />)}</div> : <p className={styles.empty}>{partial ? "没有可显示的产出批次（部分记录未显示）。" : "还没有产出批次。"}</p>}
      </div>
      <div className={styles.section}><h4>样件保管与去向</h4>
        {data.samples.length ? <div className={styles.scroll}><table className={styles.table}><thead><tr><th>样件 / 模穴</th><th>保管人 / 位置</th><th>去向</th><th>状态</th></tr></thead><tbody>{data.samples.map(value => <SampleRecord key={value.id} value={value} data={data} />)}</tbody></table></div> : <p className={styles.empty}>{partial ? "没有可显示的样件（部分记录未显示）。" : "还没有样件。"}</p>}
      </div>
    </>}
  </section>;
}

function Configuration({ value }: { value: ActualConfiguration }) {
  return <article className={styles.config} aria-label={`实际配置 ${value.id}`}>
    <p className={styles.recordTitle}>实际配置 · v{value.revision}<span>{sourceState(value.sourceStatus)}</span></p>
    <dl className={styles.facts}><div><dt>实际工程配置</dt><dd>{value.actualEngineering.name} · v{value.actualEngineering.revision}</dd></div><div><dt>实际制造配置</dt><dd>{value.actualManufacturing.name} · v{value.actualManufacturing.revision}</dd></div></dl>
    <p className={styles.meta}>观测时间：<time dateTime={value.observedAt}>{value.observedAt}</time></p>
    <details className={styles.details}><summary>计划与实际对照</summary><dl className={styles.facts}>
      {([["计划工程配置", value.plannedEngineering], ["计划制造配置", value.plannedManufacturing], ["实际工程配置", value.actualEngineering], ["实际制造配置", value.actualManufacturing]] as const).map(([label, ref]) => <div key={label}><dt>{label}</dt><dd>{ref.name} · v{ref.revision}<small>{ref.id}</small></dd></div>)}
      <div><dt>实际配置记录</dt><dd>{value.id} · v{value.revision}</dd></div><div><dt>创建时间</dt><dd>{value.createdAt}</dd></div>
    </dl></details>
  </article>;
}

function LotRecord({ value, data }: { value: Lot; data: OutputReading }) {
  const configuration = data.actualConfigurations.find(item => item.id === value.actualConfiguration.id && item.revision === value.actualConfiguration.revision);
  const allocations = data.allocations.filter(item => item.lotId === value.id);
  return <article className={styles.lot} aria-label={`产出批次 ${value.id}`}>
    <p className={styles.recordTitle}>{value.lotLabel}<span>{nature(value.observation.nature)} · {sourceState(value.sourceStatus)}</span></p>
    <dl className={styles.facts}><div><dt>产出数量</dt><dd>{value.observedUnitCount} {value.unit}</dd></div><div><dt>已编号</dt><dd>{value.identifiedCount}</dd></div><div><dt>未编号</dt><dd>{value.remainingUnitCount}</dd></div><div><dt>实际配置</dt><dd>{configuration ? <>{configuration.actualEngineering.name} · v{configuration.actualEngineering.revision}<small>{configuration.actualManufacturing.name} · v{configuration.actualManufacturing.revision}</small></> : "未知"}</dd></div></dl>
    <p className={styles.meta}>观测时间：<time dateTime={value.observation.occurredAt}>{value.observation.occurredAt}</time><span>登记时间：<time dateTime={value.observation.receivedAt}>{value.observation.receivedAt}</time></span></p>
    <details className={styles.details}><summary>批次详情</summary><dl className={styles.facts}>
      <div><dt>批次记录</dt><dd>{value.id} · v{value.revision}</dd></div><div><dt>实际配置记录</dt><dd>{value.actualConfiguration.id} · v{value.actualConfiguration.revision}</dd></div><div><dt>外部系统</dt><dd>{value.observation.system}</dd></div><div><dt>外部编号</dt><dd>{value.observation.externalId}</dd></div><div><dt>本轮产出合计</dt><dd>{value.buildObservedUnitCount} {value.unit}</dd></div><div><dt>创建时间</dt><dd>{value.createdAt}</dd></div>
    </dl>
      {allocations.length ? <div className={styles.allocations}>{allocations.map(allocation => <div key={allocation.id}><p>编号分配 {allocation.unitCount} 件 · v{allocation.revision} · {sourceState(allocation.sourceStatus)}</p><small>创建时间：{allocation.createdAt}</small><ul>{allocation.sampleIds.map(id => <li key={id}>{data.samples.find(sample => sample.id === id)?.label ?? "（名称未知）"}<small>{id}</small></li>)}</ul></div>)}</div> : <p className={styles.context}>{data.productHasMore || data.productUnavailableCount > 0 ? "没有可显示的编号分配（部分记录未显示）。" : "还没有编号分配。"}</p>}
    </details>
  </article>;
}

function SampleRecord({ value, data }: { value: Sample; data: OutputReading }) {
  const lot = data.lots.find(item => item.id === value.lotId);
  const custodian = value.custodianLabel?.trim() ? value.custodianLabel : value.custodianId ? "姓名未登记" : "未登记";
  return <tr aria-label={`样件登记 ${value.id}`}><td><strong>{value.label}</strong><small>批次：{lot?.lotLabel ?? "（名称未知）"}</small><small>模穴：{registered(value.cavity)}</small><small>工序：{registered(value.operationKey)}</small></td><td>保管人：{custodian}<small>位置：{registered(value.location)}</small></td><td>{registered(value.destination)}</td><td><span>{nature(value.observationNature)}</span><small>{sourceState(value.sourceStatus)} · v{value.revision}</small><small>可用性：{value.recordedAvailability === "hold" ? "暂缓使用" : "未知"}</small>
    <details className={styles.details}><summary>样件详情</summary><dl className={styles.identities}><div><dt>样件标识</dt><dd>{value.id} · v{value.revision}</dd></div><div><dt>来源批次</dt><dd>{value.lotId}</dd></div><div><dt>分配记录</dt><dd>{value.allocationId}</dd></div><div><dt>实际配置记录</dt><dd>{value.actualConfiguration.id} · v{value.actualConfiguration.revision}</dd></div><div><dt>保管人标识</dt><dd>{registered(value.custodianId)}</dd></div><div><dt>创建时间</dt><dd>{value.createdAt}</dd></div></dl></details>
  </td></tr>;
}
