"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { formatDay, formatMoment } from "@/lib/format-time";
import { personName, readToolingProgress, roundResults, stageStates, stepText, taskStates, waitMatches, type ToolingApi, type ToolingMilestone, type ToolingProgress as Reading } from "./lib/tooling-progress";
import styles from "./tooling-progress.module.css";

type Props = { api: ToolingApi; path: string; readVersion: number; tasksHref: string; waitsHref: string; buildsHref: string };

/** 开模进度（D806 B3，P232）：只读。每个数字都来自已登记的任务、试模记录或外部等待。 */
export function ToolingProgress({ api, path, readVersion, tasksHref, waitsHref, buildsHref }: Props) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ data?: Reading; error?: string; key: string } | null>(null);
  const key = JSON.stringify([path, readVersion, attempt]);
  const current = result?.key === key ? result : null;
  useEffect(() => {
    let active = true;
    void readToolingProgress(api, path).then(data => { if (active) setResult({ data, key }); })
      .catch(failure => { if (active) setResult({ error: failure instanceof Error ? failure.message : "没能读取开模进度。", key }); });
    return () => { active = false; };
  }, [api, path, key]);
  const reload = () => setAttempt(value => value + 1);
  if (current?.error) return <p className={styles.notice} role="alert">没能读取开模进度：{current.error} <Button type="button" size="xs" variant="outline" onClick={reload}>重新读取</Button></p>;
  const data = current?.data;
  if (!data) return <p className={styles.notice} role="status">正在读取开模进度…</p>;
  return <ToolingProgressView data={data} onReload={reload} tasksHref={tasksHref} waitsHref={waitsHref} buildsHref={buildsHref}/>;
}

export function ToolingProgressView({ data, onReload, tasksHref, waitsHref, buildsHref }: Pick<Props, "tasksHref" | "waitsHref" | "buildsHref"> & { data: Reading; onReload?: () => void }) {
  const { summary } = data, now = new Date(data.as_of);
  const steps = [["发包", summary.award], ["T0 首样", summary.t0], ["T1 样品", summary.t1]] as const;
  const nothing = !data.milestones.length && !data.molds.length && !data.waits.length;
  return <section className={styles.panel} aria-label="开模进度">
    <header className={styles.heading}><h3>开模进度</h3><span>截至 {formatMoment(data.as_of, { now })} {onReload && <Button type="button" size="xs" variant="outline" onClick={onReload}>刷新</Button>}</span></header>
    <dl className={styles.tiles} aria-label="开模进度摘要">
      {steps.map(([label, fact]) => { const text = stepText(fact, now); return <div className={styles.tile} key={label}><dt>{label}</dt><dd data-empty={text.value === "未记录" || text.value === "未排期" || undefined}>{text.value}</dd><small>{text.note}</small></div>; })}
      <div className={styles.tile}><dt>修模次数</dt><dd data-empty={summary.rework_count === null || undefined}>{summary.rework_count === null ? "未记录" : `${summary.rework_count} 次`}</dd><small>{summary.trial_rounds === null ? "还没有试模记录" : `已试模 ${summary.trial_rounds} 轮，每多一轮记一次修模`}</small></div>
      <div className={styles.tile}><dt>预计到样日</dt><dd data-empty={!summary.expected_arrival || undefined} data-late={summary.arrival_overdue || undefined}>{summary.expected_arrival ? formatDay(summary.expected_arrival, { now }) : "未记录"}</dd><small>{summary.expected_arrival ? summary.arrival_overdue ? "对方承诺的日期已过，还没有关闭等待" : "模具厂在途等待里对方承诺的最早日期" : "在途等待里还没有对方承诺的日期"}</small></div>
    </dl>
    {data.stages.length > 0 && <ul className={styles.stages} aria-label="开模与试模阶段">{data.stages.map(stage => <li key={stage.key} data-status={stage.status}>{stage.name} · {stageStates[stage.status]}{stage.node ? `（${stage.node}${stage.passed_at ? ` ${formatDay(stage.passed_at, { now })} 通过` : ""}）` : ""}</li>)}</ul>}
    {nothing && <p className={styles.notice}>这个项目还没有模具相关的记录。下面三处任意一处有了内容，这里就会汇总：计划或任务里的模具节点、试制轮次里登记的试模、向模具厂发出的外部等待。</p>}

    <section className={styles.section} aria-label="模具节点">
      <header><h4>模具节点 · {data.milestones.length}</h4><a href={tasksHref}>到任务里分派和验收</a></header>
      {data.milestones.length ? <div className={styles.scroll}><table className={styles.table}><thead><tr><th>节点</th><th>计划完成</th><th>执行人</th><th>状态</th><th>实际</th></tr></thead><tbody>{data.milestones.map((row, index) => <MilestoneRow key={row.id ?? `task:${row.task?.id ?? index}`} row={row} now={now}/>)}</tbody></table></div>
        : <p className={styles.empty}>计划里没有模具相关的任务。采用带开模、试模阶段的框架（设置里的“便携充气泵 / 开模件流程”），或新建一条标题写明模具的任务后，这里会列出每个节点的计划日期、执行人和验收情况。</p>}
    </section>

    <section className={styles.section} aria-label="模具与试模">
      <header><h4>模具与试模 · {data.molds.length} 副</h4><a href={buildsHref}>到试制轮次里登记试模</a></header>
      {data.molds.length ? data.molds.map(mold => <article className={styles.mold} key={mold.id}>
        <h5>{mold.part ?? "未填件号"} · 模具版本 {mold.version ?? "未填"}</h5>
        <p>供方编号 {mold.supplier_ref ?? "未填"} · {mold.cavities ?? "?"} 穴 · 已试模 {mold.rounds.length} 轮 · 修模 {mold.rework_count} 次{mold.version_changes ? ` · 模具版本改过 ${mold.version_changes} 次` : ""}</p>
        {mold.rounds.length ? <ol className={styles.rounds}>{mold.rounds.map(round => <li className={styles.round} key={round.id}>
          <strong>{round.round}</strong><span>{formatMoment(round.recorded_at, { now })} · {personName(round.recorded_by)} 登记 · 模具版本 {round.tooling_version ?? "未填"} · {round.build.name ?? "试制轮次"} · {roundResults[round.result]}</span>
          <p>{round.purpose}</p>
          {(round.issues.length > 0 || round.corrective_actions.length > 0) && <dl><div><dt>发现的问题</dt><dd>{round.issues.length ? round.issues.join("\n") : "未记录"}</dd></div><div><dt>对策</dt><dd>{round.corrective_actions.length ? round.corrective_actions.join("\n") : "未记录"}</dd></div></dl>}
        </li>)}</ol> : <p>这副模具还没有试模记录。</p>}
      </article>) : <p className={styles.empty}>还没有登记模具。第一次试模时一并登记模具（件号、版本、供方编号、穴数），之后每轮试模的问题和对策都会列在这里。</p>}
    </section>

    <section className={styles.section} aria-label="模具厂在途">
      <header><h4>模具厂在途 · {data.waits.filter(wait => wait.state === "open").length}</h4><a href={waitsHref}>到“计划 → 承诺与外部等待”里记录</a></header>
      {data.waits.length ? <div className={styles.scroll}><table className={styles.table}><thead><tr><th>等待事项</th><th>发出</th><th>对方承诺</th><th>下次跟进</th><th>跟进人</th></tr></thead><tbody>{data.waits.map(wait => <tr key={wait.id}>
        <td>{wait.title}<small>{wait.target} · {wait.state === "closed" ? `已关闭${wait.closed_at ? ` ${formatDay(wait.closed_at, { now })}` : ""}` : wait.blocking ? "阻塞项目进展" : "不阻塞"} · {waitMatches[wait.matched_by]}</small></td>
        <td>{wait.initiated_at ? formatDay(wait.initiated_at, { now }) : "未记录"}</td>
        <td className={wait.promise_due ? styles.late : undefined}>{wait.promised_at ? formatDay(wait.promised_at, { now }) : "对方未承诺"}{wait.promise_due && <small className={styles.late}>已过期</small>}{wait.replied_at && <small>{formatDay(wait.replied_at, { now })} 有回复</small>}</td>
        <td>{wait.state === "closed" ? "—" : wait.next_check_at ? formatMoment(wait.next_check_at, { now }) : "未定"}</td>
        <td>{personName(wait.responsible)}</td>
      </tr>)}</tbody></table></div>
        : <p className={styles.empty}>还没有向模具厂发出的等待。发包、催样、修模回样都可以记成一条外部等待：写明对象、对方承诺的日期和下次跟进时间，这里会显示预计到样日。</p>}
      {data.other_open_waits > 0 && <p className={styles.empty}>另有 {data.other_open_waits} 条与模具无关的外部等待没有列在这里。</p>}
    </section>
    <p className={styles.foot}>本页只读。发包、T0、T1 优先取已发生的事实（向模具厂发出、试模记录、任务验收），没有时显示计划日期；没有记录的不估算。外部等待按它关联的节点、试制轮次，或标题与对象里的“模具、开模、试模、修模、T0、T1”归入。</p>
  </section>;
}

function MilestoneRow({ row, now }: { row: ToolingMilestone; now: Date }) {
  const task = row.task;
  const actual = task?.accepted_at ? `${formatDay(task.accepted_at, { now })} 验收` : task?.submitted_at ? `${formatDay(task.submitted_at, { now })} 已提交` : "—";
  return <tr>
    <td>{row.title}<small>{[row.stage_name ?? null, row.key ? null : "手建任务"].filter(Boolean).join(" · ") || "计划任务"}</small></td>
    <td>{row.planned_finish ? formatDay(row.planned_finish, { now }) : "未排期"}{task?.promised_at && <small>执行人承诺 {formatDay(task.promised_at, { now })}</small>}</td>
    <td>{task ? personName(task.assignee) : "—"}</td>
    <td>{task ? taskStates[task.state] ?? task.state : "尚未建任务"}</td>
    <td>{actual}</td>
  </tr>;
}
