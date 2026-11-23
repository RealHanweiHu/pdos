"use client";

import { Tabs } from "radix-ui";
import { ArrowSquareOut, MagnifyingGlass, CaretDown } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DraftFields, applyChanges } from "./draft-fields";
import type { CategoryCandidate, DraftChange } from "./contracts";
import styles from "./draft-review.module.css";

type Row = Record<string, unknown>;
const record = (v: unknown): Row => v && typeof v === "object" && !Array.isArray(v) ? v as Row : {};
const rows = (v: unknown): Row[] => Array.isArray(v) ? v.map(record) : [];
const list = (v: unknown): unknown[] => Array.isArray(v) ? v : v == null ? [] : [v];
const terms: Record<string, string> = {
  higher: "越高越好", lower: "越低越好", neutral: "按用途选择", target: "接近目标值",
  number: "数值", range: "范围", enum: "可选值", boolean: "是或否", text: "文字",
  unknown: "待核实", pending: "待确认", ai_draft: "小Pai起草", not_assessed: "尚未评估",
  statutory: "法定要求", customer_channel: "客户或渠道要求", voluntary_reference: "自愿参考",
  claimed: "厂商标称", measured: "实测", inferred: "推测", confirmed: "已确认",
  retail: "零售价", promo: "促销价", verified: "已核对", unverified: "待核对",
};
const labels: Record<string, string> = {
  item: "项目", reason: "原因", rationale: "理由", scenario: "场景", criterion: "判断依据", rule: "规则",
  description: "说明", statement: "当前假设", basis: "依据", validation: "如何核实", assumption: "假设",
  decision: "决定", action: "处理方式", group: "用户群", value: "数值", note: "备注", name: "名称",
  related: "相关内容", target: "目标", applies_when: "适用情况", handling: "处理方式",
};

function words(value: unknown): string {
  if (typeof value === "string") {
    // Some legacy seed criteria contained a serialized object instead of plain text.
    if (value.trimStart().startsWith("[") || value.trimStart().startsWith("{")) {
      try { return words(JSON.parse(value)); } catch { /* Normal text may start with a bracket. */ }
    }
    return terms[value] ?? value;
  }
  if (typeof value === "number") return String(value);
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.map(words).filter(Boolean).join("、");
  return Object.entries(record(value)).flatMap(([key, child]) => {
    const body = words(child);
    return body ? [labels[key] ? labels[key] + "：" + body : body] : [];
  }).join(" · ");
}

function Facts({ items }: { items: [string, unknown][] }) {
  const visible = items.flatMap(([label, value]) => {
    const body = words(value);
    return body ? [{ label, body }] : [];
  });
  return visible.length ? <dl className={styles.facts}>{visible.map(({ label, body }) =>
    <div key={label}><dt>{label}</dt><dd>{body}</dd></div>)}</dl> : null;
}

function Points({ label, value }: { label: string; value: unknown }) {
  const points = list(value).map(words).filter(Boolean);
  return points.length ? <div className={styles.points}><h5>{label}</h5><ul>{points.map((point, i) => <li key={i}>{point}</li>)}</ul></div> : null;
}

function sourceUrl(raw: unknown) {
  if (typeof raw !== "string") return;
  try {
    const url = new URL(raw);
    if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) return url;
  } catch { /* A saved source can lack a usable public address. */ }
}

export function SourceList({ sources }: { sources: Row[] }) {
  return <ul className={styles.sources}>{sources.map((source, i) => {
    const url = sourceUrl(source.url);
    const name = words(source.title) || url?.hostname || `公开资料 ${i + 1}`;
    return <li key={i}>{url ? <a href={url.href} target="_blank" rel="noopener noreferrer">{name}<ArrowSquareOut aria-hidden="true" size={14}/></a> : name}
      {url && <small>{url.hostname}</small>}</li>;
  })}</ul>;
}

function References({ refs, sources }: { refs: Row[]; sources: Row[] }) {
  return <>{refs.map((ref, index) => {
    const quote = words(ref.quote ?? ref.statement);
    const source = sources.find(item => item.snapshot_id === ref.id);
    return quote || source ? <div className={styles.citation} key={index}>{quote && <blockquote>{quote}</blockquote>}
      {source ? <SourceList sources={[source]}/> : <small>{ref.type === "human" ? "本人说明" : "来源摘录"}{Number(ref.line) > 0 && ` · 第 ${ref.line} 行`}</small>}</div> : null;
  })}</>;
}

function Knowledge({ entries, sources }: { entries: Row[]; sources: Row[] }) {
  const questions = entries.filter(item => item.kind === "research_question");
  return <div className={styles.body}>
    {entries.filter(item => item.kind !== "research_question").map((entry, i) => {
      const c = record(entry.content);
      let body;
      switch (entry.kind) {
        case "boundary": body = <><h4>品类范围</h4><p>{words(c.definition)}</p>
          <div className={styles.columns}><Points label="包含哪些产品" value={c.includes}/><Points label="排除哪些产品" value={c.excludes}/></div>
          <Points label="需要区分的情况" value={c.edge_cases}/><Facts items={[["判断原则", c.classification_rule], ["判断依据", c.criteria], ["补充说明", c.criteria_note], ["已有决定", c.decision_record]]}/></>; break;
        case "segment": body = <><h4>用户与使用场景</h4><p>{words(c.segment)}</p><Points label="用户要完成的事" value={c.jtbd}/>
          <Facts items={[["购买时看重什么", c.buying_criteria], ["购买渠道", c.channels], ["适用地区", c.regions]]}/></>; break;
        case "voice": body = <><h4>用户反馈</h4><p>{words(c.label)}</p><Facts items={[["反馈平台", c.source_platform]]}/><References refs={rows(c.representative_refs)} sources={sources}/></>; break;
        case "regulation": body = <><h4>{words(c.instrument) || "法规要求"}</h4><Facts items={[["适用地区", c.region], ["适用情况", c.applicability], ["要求类型", c.requirement_kind], ["来源核实情况", c.source_state], ["适用性判断", c.applicability_state], ["符合情况", c.compliance_state]]}/></>; break;
        case "verified_answer": body = <><h4>{words(c.title) || "已核对的问答"}</h4><Facts items={[["问题", c.question], ["回答", c.answer]]}/></>; break;
        default: body = <><h4>其他知识</h4><p>{words(c)}</p></>;
      }
      return <section className={styles.block} key={i}>{body}<Facts items={[["覆盖地区", entry.regions]]}/><References refs={rows(entry.source_refs)} sources={sources}/></section>;
    })}
    {questions.length > 0 && <section className={styles.block}><h4>待核实的问题 <small>{questions.length} 项</small></h4>
      <ol className={styles.questions}>{questions.map((entry, i) => {
        const c = record(entry.content), a = record(c.assumption);
        return <li key={i}>{words(c.question)}{Object.keys(a).length > 0 && <details><summary>查看当前假设</summary>
          <Facts items={[["当前判断", a.statement], ["判断依据", a.basis], ["如何核实", a.validation]]}/></details>}</li>;
      })}</ol></section>}
    {!entries.length && <p className={styles.muted}>草案还没有范围说明或用户场景。</p>}
  </div>;
}

function Parameters({ entries }: { entries: Row[] }) {
  if (!entries.length) return <p className={styles.empty}>草案还没有列出需要比较的参数。</p>;
  return <div className={styles.body}><div className={styles.parameterHeading}><span>参数名称</span><span>单位或取值</span><span>比较方式</span></div>
    {entries.map((p, i) => <details className={styles.parameter} key={i}><summary>
      <strong>{words(p.name)}</strong><span>{words(p.unit) || words(p.enum_values) || words(p.value_type) || "待确定"}</span>
      <span>{words(p.direction) || "待确定"}<CaretDown aria-hidden="true" size={13}/></span></summary>
      <Facts items={[["记录方式", p.value_type], ["测试条件", p.standard_condition || "待确认"], ["测试方法", p.method || "待确认"], ["合格标准", p.acceptance_criterion || "待确认"], ["备注", p.change_note]]}/>
    </details>)}</div>;
}

function Competitor({ entry, sources }: { entry: Row; sources: Row[] }) {
  const c = record(entry.content);
  return <article className={styles.block}><h4>{[c.brand, c.model].map(words).filter(Boolean).join(" · ") || words(c.name) || "竞品记录"}</h4>
    <Facts items={[["公开资料观察", c.observation], ["对本品类的意义", c.comparison]]}/>
    {[...rows(c.metrics), ...rows(c.features)].map((m, i) => <div key={i}>
      <Facts items={[[words(m.nature) || "产品表现", [m.text ?? m.value ?? (m.lower != null || m.upper != null ? [m.lower ?? "未知", m.upper ?? "未知"].join(" – ") : ""), m.unit].map(words).filter(Boolean).join(" ")], ["适用条件", m.condition_note]]}/>
      <References refs={[record(m.source_ref)]} sources={sources}/></div>)}
    {rows(c.prices).map((p, i) => <div key={i}><Facts items={[[words(p.price_type) || "观察价格", [p.amount, p.currency].map(words).filter(Boolean).join(" ")], ["渠道", p.channel], ["地区", p.region], ["观察日期", p.observed_on], ["含税", p.includes_tax], ["含运费", p.includes_shipping]]}/><References refs={[record(p.source_ref)]} sources={sources}/></div>)}
    <References refs={rows(entry.source_refs)} sources={sources}/></article>;
}

export function DraftMaterials({ candidate, sources, onResearch, disabled, editing = false, changes = [], onChange }: {
  editing?: boolean; changes?: DraftChange[]; onChange?: (change: DraftChange) => void;
  candidate: CategoryCandidate; sources: Row[]; onResearch?: () => void; disabled: boolean;
}) {
  const g = changes.length ? applyChanges(candidate.input.groups, changes) : candidate.input.groups;
  const edit = (group: DraftChange["group"], competitors = false) => editing && onChange ?
    <fieldset disabled={disabled}><DraftFields groups={candidate.input.groups} group={group} competitors={competitors} changes={changes} onChange={onChange}/></fieldset> : null;
  const competitors = g.knowledge.filter(entry => entry.kind === "competitor");
  const analyzed = competitors.filter(entry => {
    const c = record(entry.content);
    return words(c.observation).trim() && words(c.comparison).trim();
  }).length;
  const knowledge = g.knowledge.filter(entry => entry.kind !== "competitor");
  return <Tabs.Root defaultValue="knowledge" className={styles.materials}>
    <Tabs.List aria-label="草案内容" className={styles.tabs}>
      <Tabs.Trigger value="knowledge">品类知识</Tabs.Trigger><Tabs.Trigger value="parameters">规格参数 <small>{g.parameters.length}</small></Tabs.Trigger>
      <Tabs.Trigger value="research">竞品分析 <small>{!competitors.length ? "待调研" : analyzed === competitors.length ? analyzed : analyzed ? `${analyzed}/${competitors.length}` : "待分析"}</small></Tabs.Trigger>
    </Tabs.List>
    <Tabs.Content value="knowledge">{edit("knowledge") ?? <Knowledge entries={knowledge} sources={sources}/>}</Tabs.Content>
    <Tabs.Content value="parameters">{edit("parameters") ?? <Parameters entries={g.parameters}/>}</Tabs.Content>
    <Tabs.Content value="research"><div className={styles.body}>
      {editing && competitors.length ? edit("knowledge", true) : competitors.length ? competitors.map((entry, i) => <Competitor key={i} entry={entry} sources={sources}/>) :
        <section className={styles.researchEmpty}><MagnifyingGlass aria-hidden="true" size={22}/><div><h4>这份草案还没有竞品分析</h4>
          <p>{sources.length ? "下方是已引用的公开资料，尚未整理出具体型号。" : "草案已列出产品范围，尚未收录可核对的品牌、型号和出处。"}</p></div></section>}
      {competitors.length > analyzed && <p className={styles.muted}>部分型号只有基础记录，可继续调研以补充公开资料观察和对本品类的意义。</p>}
      {sources.length > 0 && <section className={styles.block}><h4>引用的公开资料</h4><SourceList sources={sources}/></section>}
      {onResearch && <div className={styles.researchAction}><Button type="button" variant="outline" disabled={disabled} onClick={onResearch}>调研竞品并另起草案</Button>
        <p>小Pai将查找公开产品页，原草案保留。</p></div>}
    </div></Tabs.Content>
  </Tabs.Root>;
}
