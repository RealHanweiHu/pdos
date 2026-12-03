"use client";

import { Children, isValidElement, useEffect, useState, type ReactElement, type ReactNode } from "react";
import { ArrowRight, Check, CheckCircle, CircleDashed, ClipboardText, Flag, PencilSimpleLine, Warning, XCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { Person, avatarStyle } from "@/components/ui/list-rows";
import { ConceptCost } from "./project-tracking";
import { actionTarget, available, dateText, healthTone, readProjectOverview, slipText, type CockpitApi, type ExitCondition, type OverviewAction, type ProjectOverview } from "@/lib/project-cockpit";
import own from "./project-overview.module.css";

type Scope = { categoryId: string; productId: string; projectId: string };
type Props = {
  api: CockpitApi; scope: Scope; principalId: string; readVersion?: number;
  onOpen: (view: string, panel?: string | null, taskId?: string | null) => void;
  onWriteUpdate: () => void;
  /** 本项目的通知设置, shown as one row of the properties panel. */
  notifications?: ReactNode;
  /** Which feed of the 动态 section opens first (e.g. "discussions" when a thread link was followed). */
  initialFeed?: string;
  /** `<OverviewFeed>` elements: 动态 / 讨论 / 备忘, shown one at a time behind a switch. */
  children?: ReactNode;
};

/** One feed of the overview's 动态 section. The overview shows one feed at a time behind a quiet switch. */
export function OverviewFeed({ children }: { id: string; label: string; children: ReactNode }) { return <>{children}</>; }
type Feed = { id: string; label: string; body: ReactNode };
function feedsOf(children: ReactNode): Feed[] {
  // Matched by props, not by `type === OverviewFeed`, so a hot-reloaded module still finds its feeds.
  return Children.toArray(children).filter((child): child is ReactElement<{ id: string; label: string; children: ReactNode }> => isValidElement<{ id?: unknown; label?: unknown }>(child) && typeof child.props.id === "string" && typeof child.props.label === "string")
    .map(child => ({ id: child.props.id, label: child.props.label, body: child.props.children }));
}

const kindIcon: Record<OverviewAction["kind"], ReactNode> = {
  blocked: <Warning size={15} aria-hidden="true"/>, receive: <ClipboardText size={15} aria-hidden="true"/>, decide: <Flag size={15} aria-hidden="true"/>,
};
const met = (state: string) => state === "READY" || state === "READY_WITH_CONDITIONS";
const conditionStateLabel: Record<string, string> = { READY: "满足", READY_WITH_CONDITIONS: "附条件满足", BLOCKED: "阻塞", UNKNOWN: "未知" };
function StateIcon({ state }: { state: string }) {
  if (state === "READY") return <CheckCircle size={15} weight="fill" aria-hidden="true"/>;
  if (state === "READY_WITH_CONDITIONS") return <CheckCircle size={15} aria-hidden="true"/>;
  if (state === "BLOCKED") return <XCircle size={15} weight="fill" aria-hidden="true"/>;
  return <CircleDashed size={15} aria-hidden="true"/>;
}
const CHECKLIST_FIRST = 5;

function Block({ title, count, tail, className, children }: { title: string; count?: ReactNode; tail?: ReactNode; className?: string; children: ReactNode }) {
  return <section className={`${own.block} ${className ?? ""}`} aria-label={title}>
    <header className={own.blockHead}><h2>{title}</h2>{count !== undefined && <span className={own.count}>{count}</span>}{tail}</header>
    {children}
  </section>;
}
function Prop({ label, link, wide, children }: { label: string; link?: ReactNode; wide?: boolean; children: ReactNode }) {
  return <div className={own.prop} data-wide={wide || undefined}><div className={own.propHead}><span>{label}</span>{link}</div><div className={own.propValue}>{children}</div></div>;
}
function who(person: { name: string | null } | null | undefined, principalId: string, id?: string) {
  if (!person) return "负责人未记录";
  return id === principalId ? `${person.name ?? "本人"}（本人）` : person.name ?? "姓名暂不可读";
}
function Quiet({ children, role }: { children: ReactNode; role?: string }) { return <p role={role} className={own.quiet}>{children}</p>; }

export function ProjectOverviewView({ api, scope, principalId, readVersion = 0, onOpen, onWriteUpdate, notifications, initialFeed, children }: Props) {
  const { categoryId, productId, projectId } = scope;
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([categoryId, productId, projectId, principalId, readVersion, attempt]);
  const [reading, setReading] = useState<{ key: string; api: CockpitApi; data: ProjectOverview | null; error: string } | null>(null);
  const feeds = feedsOf(children);
  const firstFeed = feeds.some(item => item.id === initialFeed) ? initialFeed! : feeds[0]?.id ?? "";
  const [feed, setFeed] = useState(firstFeed);
  // A feed mounts the first time it is shown and then stays mounted, so an open thread or draft survives switching.
  const [visited, setVisited] = useState<string[]>(() => [firstFeed]);
  useEffect(() => {
    let active = true;
    void readProjectOverview(api, { categoryId, productId, projectId }).then(data => { if (active) setReading({ key, api, data, error: "" }); })
      .catch(failure => { if (active) setReading({ key, api, data: null, error: (failure as Error).message }); });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, key]);
  const current = reading?.key === key && reading.api === api ? reading : null;
  if (!current) return <p role="status" className={own.quiet}>正在读取项目概览…</p>;
  if (!current.data) return <div role="alert" className="workspace-read-error"><p>{current.error}</p><button type="button" className={own.retry} onClick={() => setAttempt(value => value + 1)}>重新读取</button></div>;
  const data = current.data;
  const health = available(data.health) ? data.health : null;
  const node = available(data.next_node) ? data.next_node : null;
  const outcomes = node?.exit_outcomes.available ? node.exit_outcomes : null;
  const outcomeKeys = new Set(outcomes ? outcomes.items.map(item => item.key) : []);
  const checklist: (ExitCondition & { detail?: string })[] = [
    ...(node?.exit_conditions.filter(item => !outcomeKeys.has(item.key)) ?? []),
    ...(outcomes ? outcomes.items.map(item => ({ ...item, detail: `${item.detail} · 负责角色 ${item.role}` })) : []),
  ];
  const metCount = checklist.filter(item => met(item.state)).length;
  const late = node?.slip.state === "late";
  const latest = data.status_update.latest;
  const headline = latest?.fact_summary ?? (health ? health.reason : data.health.reason);
  const launchRaw = data.concept_cost?.goals_readable ? data.concept_cost.goals.launch_window : null;
  const launchIso = typeof launchRaw === "string" ? /\b(\d{4}-\d{2}-\d{2})\b/.exec(launchRaw)?.[1] ?? null : null;
  const forecastIso = node?.times.forecast?.latest?.slice(0, 10) ?? node?.times.forecast?.earliest?.slice(0, 10) ?? null;
  const launchSlipDays = launchIso && forecastIso && forecastIso > launchIso
    ? Math.round((Date.parse(`${forecastIso}T00:00:00Z`) - Date.parse(`${launchIso}T00:00:00Z`)) / 86400000)
    : 0;
  const actionGroups = [...data.actions.items.reduce((map, item) => map.set(item.kind_label, (map.get(item.kind_label) ?? 0) + 1), new Map<string, number>())];
  const team = available(data.team) ? data.team : null;
  const build = available(data.next_build) ? data.next_build : null;
  const duty = available(data.agent_duty) ? data.agent_duty : null;
  const ruleExceptions = data.agent_exceptions && available(data.agent_exceptions) ? data.agent_exceptions : null;
  const commitments = data.key_commitments;
  const showFeed = (id: string) => { setFeed(id); setVisited(old => old.includes(id) ? old : [...old, id]); };
  const checkRow = (item: ExitCondition & { detail?: string }) => <li key={item.key} data-state={item.state} title={item.detail}><StateIcon state={item.state}/><span>{item.label}</span><b>{item.state_label}</b></li>;

  return <div className={own.overview}>
    {data.concept_cost && <ConceptCost key={`${projectId}:${data.concept_cost.revision}`} api={api}
      path={`v1/categories/${categoryId}/products/${productId}/projects/${projectId}/tracking`}
      value={data.concept_cost} owner={data.project.owner.id === principalId} onSaved={() => setAttempt(n => n + 1)}/>}
    <section className={own.statusCard} aria-label="项目状态">
      <div className={own.statusTop}>
        <span className={own.status} data-tone={health ? healthTone(health.state) : "neutral"}><i aria-hidden="true"/>{health?.label ?? "健康度暂不可读"}</span>
        {latest && <span className={own.byline}>{who(latest.actor, principalId, latest.actor?.id)} · {dateText(latest.created_at)}</span>}
        <Button className={own.writeUpdate} size="sm" variant="ghost" onClick={onWriteUpdate}><PencilSimpleLine aria-hidden="true"/>写状态更新</Button>
      </div>
      <h2 className={own.headline}>{headline}</h2>
      {launchSlipDays > 0
        ? <p role="status" className={own.warn}>上市窗口冲突：计划预测完工（{dateText(forecastIso)}）晚于目标上市窗口（{dateText(launchIso)}），超出 {launchSlipDays} 天</p>
        : launchIso && <Quiet>目标上市窗口：{dateText(launchIso)}{forecastIso ? ` · 计划预测完工：${dateText(forecastIso)}` : ""}</Quiet>}
      {!latest && <Quiet>{available(data.status_update.cycle) && data.status_update.cycle.configured ? "本周期尚未发布状态更新" : "还没有状态更新（尚未设定更新周期，不计入周期缺失）"}</Quiet>}
      {available(data.status_update.cycle) && data.status_update.cycle.cadence && (
        data.status_update.cycle.cadence.missing
          ? <p role="status" className={own.warn}>状态更新缺失（已过宽限期 {dateText(data.status_update.cycle.cadence.missing_since)}）</p>
          : data.status_update.cycle.cadence.status === "awaiting_publication"
            ? <Quiet>本期状态更新待发布（截止 {dateText(data.status_update.cycle.cadence.current_deadline_at)}）</Quiet>
            : data.status_update.cycle.cadence.next_slot_at
              ? <Quiet>下次状态更新起草：{dateText(data.status_update.cycle.cadence.next_slot_at)}</Quiet>
              : null
      )}
      {health && (health.basis.review_pending || !!health.basis.overdue_commitments.length || !!health.basis.conditions.length) && <details className={own.basis}><summary>健康度依据</summary>
        {(health.basis.review_pending || !!health.basis.overdue_commitments.length) && <p>{[health.basis.review_pending && "阶段评审待决定", health.basis.overdue_commitments.length && `逾期承诺 ${health.basis.overdue_commitments.length} 项`].filter(Boolean).join("；")}</p>}
        {!!health.basis.conditions.length && <ul>{health.basis.conditions.map(c => <li key={c.key}>{c.label}：{conditionStateLabel[c.state] ?? c.state}</li>)}</ul>}
      </details>}
    </section>

    {data.stage.available && data.stage.stages.length > 0 ? <nav className={own.flow} aria-label="阶段">
      <ol>{data.stage.stages.map(stage => {
        const now = stage.status === "current";
        return <li key={stage.key ?? stage.name} data-state={stage.status} data-late={now && late ? true : undefined}>
          <button type="button" onClick={() => onOpen("gates")} aria-current={now ? "step" : undefined} title="打开阶段与门禁">
            <span className={own.marker} aria-hidden="true">{stage.status === "passed" && <Check size={9} weight="bold"/>}</span>
            <span className={own.stepText}>
              <span className={own.stepName}>{stage.name}</span>
              {now && (checklist.length > 0 || late) && <small>{[checklist.length > 0 && `出口条件 ${metCount}/${checklist.length}`, late && "已滑期"].filter(Boolean).join(" · ")}</small>}
            </span>
          </button>
        </li>;
      })}</ol>
    </nav> : data.stage.reason && data.stage.reason !== headline ? <Quiet>{data.stage.reason}</Quiet> : null}

    <div className={own.columns}>
      <aside className={own.side} aria-label="项目属性">
        <Prop label="负责人"><span className={own.owner}><Person name={data.project.owner.name}/>{data.project.owner.id === principalId && <small>本人</small>}</span></Prop>
        <Prop label="团队" link={<button type="button" className={own.propLink} onClick={() => onOpen("team")}>打开团队<ArrowRight size={11} aria-hidden="true"/></button>}>
          {!team ? <span className={own.muted}>{data.team.available ? "" : data.team.reason}</span> : <>
            {team.members.length ? <span className={own.avatars}>
              {team.members.slice(0, 6).map(m => <i key={m.principal_id} className="workspace-avatar" style={avatarStyle(m.name)} title={`${m.name}${m.is_owner ? "（负责人）" : ""} · ${m.roles.join("、") || "未设角色"} · 进行中 ${m.open_tasks} 项`}>{m.name.slice(0, 1)}</i>)}
              {team.members.length > 6 && <i className={own.more}>+{team.members.length - 6}</i>}
              <span className={own.muted}>{team.members.length} 人</span>
            </span> : <span className={own.muted}>还没有成员</span>}
          </>}
        </Prop>
        <Prop label="下一轮试制" link={build?.build ? <button type="button" className={own.propLink} onClick={() => onOpen("builds", "summary")}>打开<ArrowRight size={11} aria-hidden="true"/></button> : undefined}>
          {!build ? <span className={own.muted}>{data.next_build.available ? "" : data.next_build.reason}</span> : build.build ? <>
            <span className={own.strong}>{build.build.name}</span>
            <span className={own.muted}>{build.build.planned_start ? `${dateText(build.build.planned_start)} 开工` : "开工日期未定"} · {build.build.planned_quantity} {build.build.unit}</span>
            {build.build.source_status !== "current" && <span className={own.warn}>依据的配置已变更，请重新核对</span>}
          </> : <span className={own.muted}>无{build.unavailable_count ? `（另有 ${build.unavailable_count} 个轮次暂时读不到）` : ""}</span>}
        </Prop>
        <Prop label="关键承诺" link={<button type="button" className={own.propLink} onClick={() => onOpen("plan", "commitments")}>承诺与外部等待<ArrowRight size={11} aria-hidden="true"/></button>}>
          {commitments.length ? <>
            <span className={own.strong}>{commitments.length} 项未履行</span>
            <ul className={own.mini}>{commitments.slice(0, 2).map(c => <li key={c.id} title={`${who(c.promisor, principalId, c.promisor?.id)} → ${who(c.recipient, principalId, c.recipient?.id)}`}>
              <span>{c.title}{c.for_gate && <b className={own.kind} data-kind="decide">门禁</b>}</span>
              <small data-overdue={c.overdue || undefined}>{c.promised_at ? dateText(c.promised_at) : "未给日期"}{c.overdue ? " · 已逾期" : ""}</small>
            </li>)}</ul>
          </> : <span className={own.muted}>没有未履行的承诺</span>}
        </Prop>
        <Prop label="小Pai 近期改动">
          {!duty ? <span className={own.muted}>{data.agent_duty.available ? "" : data.agent_duty.reason}</span>
            : <span className={own.line} title={duty.items.map(i => `${i.label} ${i.count} 次`).join("、")}>{duty.total ? `近 ${duty.window_days} 天 ${duty.total} 次：${duty.items.map(i => `${i.label} ${i.count}`).join("、")}` : `近 ${duty.window_days} 天没有改动`}</span>}
        </Prop>
        <Prop label="小Pai 例外">
          {!data.agent_exceptions ? <span className={own.muted}>暂时读不到</span>
            : !ruleExceptions ? <span className={own.muted}>{data.agent_exceptions.available ? "" : data.agent_exceptions.reason}</span>
            : ruleExceptions.count ? <>
              <span className={own.strong} title={ruleExceptions.source}>{ruleExceptions.count} 项按规则提醒</span>
              <ul className={own.mini}>{ruleExceptions.items.slice(0, 2).map(item => <li key={item.key} title={ruleExceptions.source}>
                <span>{item.title}<b className={own.kind} data-kind="decide">{item.rule_label ?? "规则"}</b></span>
                <small data-overdue={item.phase === "overdue" || undefined}>{item.at ? dateText(item.at) : "未给日期"}{item.phase === "overdue" ? " · 已逾期" : ""}</small>
              </li>)}</ul>
            </> : <span className={own.muted} title={ruleExceptions.source}>没有按规则触发的例外</span>}
        </Prop>
        {notifications && <Prop label="通知" wide>{notifications}</Prop>}
      </aside>

      <div className={own.main}>
        <Block title="需要办理" count={data.actions.items.length || undefined}>
          {!!data.actions.partial_reasons.length && <Quiet role="status"><span title={data.actions.partial_reasons.join("；")}>部分事项暂时读不到，列表可能不完整。</span></Quiet>}
          {actionGroups.length > 1 && data.actions.items.length >= 3 && <p className={own.muted}>{actionGroups.map(([label, count]) => `${label} ${count} 项`).join(" · ")}</p>}
          {data.actions.items.length === 0 ? <Quiet>没有需要办理的事项。</Quiet> : <ul className={own.actions}>{data.actions.items.map((item, index) => {
            const target = actionTarget(item);
            return <li className={own.action} key={`${item.type}:${item.source.id ?? index}:${item.responsible?.id}`} data-kind={item.kind}>
              <span className={own.actionIcon}>{kindIcon[item.kind]}</span>
              <div className={own.actionBody}><p>{item.title}</p><small><b className={own.kind} data-kind={item.kind}>{item.kind_label}</b>{who(item.responsible, principalId, item.responsible?.id)} · {item.reason}</small></div>
              {item.due_at && <time className={own.due} dateTime={item.due_at}>{dateText(item.due_at)}</time>}
              <button type="button" className={own.handle} onClick={() => item.source?.type === "task" && item.source.id ? onOpen(target.view, target.panel, item.source.id) : onOpen(target.view, target.panel)}>{item.responsible?.id === principalId ? "去办理" : "查看"}<ArrowRight size={12} aria-hidden="true"/></button>
            </li>;
          })}</ul>}
        </Block>

        <Block title="下一节点" className={own.nodeBlock} tail={node?.name ? <span className={own.nodeName}>{node.name}</span> : undefined}>
          {!node ? <Quiet>{available(data.next_node) ? "" : data.next_node.reason}</Quiet> : <div className={own.nodeCard}>
            {node.times.baseline || node.times.forecast?.earliest || node.times.forecast?.latest || node.times.actual || node.times.commitments.some(c => c.promised_at) ?
            <dl className={own.times}>
              <div data-unknown={!node.times.baseline || undefined}><dt>基线</dt><dd>{dateText(node.times.baseline)}</dd></div>
              <div data-unknown={!node.times.forecast || undefined}><dt>预测</dt><dd>{node.times.forecast ? node.times.forecast.earliest === node.times.forecast.latest ? dateText(node.times.forecast.earliest) : `${dateText(node.times.forecast.earliest)} — ${dateText(node.times.forecast.latest)}` : "未知"}</dd></div>
              <div data-unknown={!node.times.commitments.length || undefined}><dt>承诺</dt><dd>{node.times.commitments.length ? node.times.commitments.map(c => `${dateText(c.promised_at)}${c.fulfilled ? "（已履行）" : ""}`).join("、") : "未知"}</dd></div>
              <div data-unknown={!node.times.actual || undefined}><dt>实际</dt><dd>{dateText(node.times.actual)}</dd></div>
            </dl>
            : <p>暂无可见排期 · <button type="button" className={own.propLink} onClick={() => onOpen("plan")}>查看项目计划</button></p>}
            {node.slip.state !== "unknown" && <p className={own.slip} data-state={node.slip.state}>{slipText(node.slip)}</p>}
            {checklist.length > 0 && <>
              <h3 className={own.checkHead}>出口条件<span>{metCount}/{checklist.length}</span></h3>
              <ul className={own.checklist}>{checklist.slice(0, CHECKLIST_FIRST).map(checkRow)}</ul>
              {checklist.length > CHECKLIST_FIRST && <details className={own.more5}>
                <summary><span data-closed>全部 {checklist.length} 项</span><span data-open>收起</span></summary>
                <ul className={own.checklist}>{checklist.slice(CHECKLIST_FIRST).map(checkRow)}</ul>
              </details>}
            </>}
            {!node.exit_outcomes.available && <Quiet>出口成果：{node.exit_outcomes.label}</Quiet>}
            {outcomes && outcomes.review_metrics.map(metric => <p key={metric.key} className={own.metric}>{metric.name} ≥ {metric.minimum_percent}% · {{ met: "满足", unmet: "未满足", unknown: "未知" }[metric.state]}{metric.percent != null ? ` · ${metric.percent.toFixed(1)}%` : ""}</p>)}
            {outcomes && <button type="button" className={own.textLink} onClick={() => onOpen("gates")}>查看成果依据与评审<ArrowRight size={12} aria-hidden="true"/></button>}
          </div>}
        </Block>

        <Block title="风险与问题">
          {(() => {
            const issues = data.risks.issues;
            const groups = [
              data.risks.risks.length > 0 && <div key="risks"><h3>开放风险</h3><ul>{data.risks.risks.map(r => <li key={r.id}>{r.title}<small>{who(r.responsible, principalId, r.responsible?.id)}{r.due_date ? ` · 期限 ${dateText(r.due_date)}` : ""}{r.state === "unknown" ? " · 状态待核对" : ""}</small></li>)}</ul></div>,
              !available(issues) ? <div key="issues"><h3>未关闭问题</h3><p className={own.muted}>{issues.reason}</p></div> : issues.length > 0 && <div key="issues"><h3>未关闭问题</h3><ul>{issues.map(i => <li key={i.id}>{i.title}<small>{i.risk ? `风险 ${i.risk_label}` : "项目问题"} · {who(i.owner, principalId, i.owner?.id)}</small></li>)}</ul></div>,
              data.risks.overdue_waits.length > 0 && <div key="waits"><h3>超期外部等待</h3><ul>{data.risks.overdue_waits.map(w => <li key={w.id}>{w.title}{w.blocking && <b className={own.kind} data-kind="blocked">阻塞</b>}<small>{w.target} · {who(w.responsible, principalId, w.responsible?.id)}{w.reason ? ` · ${w.reason}` : ""}</small></li>)}</ul></div>,
              data.risks.due_soon.length > 0 && <div key="due"><h3>未来 {data.risks.window_days} 天到期</h3><ul>{data.risks.due_soon.map(d => <li key={`${d.kind}:${d.id}`}>{d.title}<small>{d.kind === "commitment" ? "承诺" : "立项评审待办"} · {dateText(d.due_at)} · {who(d.responsible, principalId, d.responsible?.id)}</small></li>)}</ul></div>,
            ].filter(Boolean);
            return groups.length ? <div className={own.riskGroups}>{groups}</div> : <Quiet>没有开放风险和未关闭问题，未来 {data.risks.window_days} 天也没有到期事项。</Quiet>;
          })()}
        </Block>

        {feeds.length > 0 && <section className={own.feed} aria-label="动态">
          <div className={own.feedHead}>
            <div className="workspace-segmented" role="group" aria-label="动态、讨论与备忘">{feeds.map(item => <button type="button" key={item.id} aria-pressed={feed === item.id} onClick={() => showFeed(item.id)}>{item.label}</button>)}</div>
          </div>
          {feeds.map(item => visited.includes(item.id) && <div key={item.id} className={own.feedPanel} hidden={feed !== item.id}>{item.body}</div>)}
        </section>}
      </div>
    </div>
  </div>;
}
