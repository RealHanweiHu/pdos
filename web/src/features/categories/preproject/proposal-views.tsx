"use client";

import { useId } from "react";
import { Button } from "@/components/ui/button";
import { numericValueText } from "@/lib/spec-bound-values";
import { ProposalSourceInspector } from "./proposal-source-inspector";
import { isProposalViewResponse, matchesProposalDocument, proposalViewNames } from "./proposal-view-contracts";
import type { ProposalViewDocument, ProposalViewName, ProposalViewResponse, ViewComparisonGroup, ViewMaturity, ViewObservation, ViewPositioningGroup, ViewSubject, ViewSubjectRef, ViewUnknown } from "./proposal-view-contracts";
import styles from "./proposal-document.module.css";

const labels: Record<string, string> = {
  measured: "实测", observed: "实测", claimed: "宣传", vendor_claimed: "宣传", inferred: "推断", unknown: "未知",
  known: "已知", conflicted: "冲突", not_applicable: "不适用", confirmed: "人工确认", ai_draft: "AI 草稿", expert_pending: "待专家确认",
  target: "目标", decided: "决定", computed: "计算结果",
  open: "待答复", answered: "已答复", carried: "已转入项目", retail: "零售价", wholesale: "批发价",
  item_status_unknown: "规格状态未知", item_status_expert_pending: "待专家确认",
  availability_unknown: "信息未知", availability_conflicted: "信息存在冲突",
  unit_missing: "缺少单位", condition_missing: "缺少工况", price_missing: "缺少价格",
  source_unavailable: "来源不可用", source_missing: "缺少来源", parameter_version_unavailable: "参数版本不可用",
  price_amount_unknown: "价格金额未知", price_currency_unknown: "币种未知", price_basis_unknown: "价格口径未知", price_date_unknown: "价格日期未知",
  numeric_point_unavailable: "没有可绘制的数值", plot_value_unrepresentable: "原值超出绘图精度或范围，仅保留原始文本。", plot_range_unrepresentable: "数值跨度超出绘图范围，仅保留原始文本。", plot_evidence_unknown: "性质未知，不绘制坐标。", unmapped_parameter: "尚未映射到字典参数", value_type_mismatch: "值类型不一致", enum_value_unmapped: "枚举值尚未映射",
  unmapped_feature_text: "功能叙述尚未映射到字典参数", price_source_unavailable: "价格来源不可用", feature_source_unavailable: "功能叙述来源不可用",
};
const text = (value: unknown): string => value === null || value === undefined ? "未提供" : typeof value === "object" ? JSON.stringify(value) : String(value);
const testConditions = (value: unknown): string => value === null || value === undefined || (Array.isArray(value) && value.length === 0)
  ? "未提供测试条件" : `测试条件：${Array.isArray(value) ? value.map(text).join("；") : text(value)}`;
const subjectLabel = (subject: ViewSubjectRef, subjects: ViewSubject[]) => subjects.find(row => row.id === subject.id && row.type === subject.type)?.label ?? `${subject.type} · ${subject.id}`;

function Reasons({ reasons }: { reasons: string[] }) {
  return reasons.length > 0 ? <ul className="list-inside list-disc text-sm text-muted-foreground">{reasons.map((reason, index) => <li key={index}>{labels[reason] ?? reason}</li>)}</ul> : null;
}

const valueText = (observation: ViewObservation): string => observation.availability === "unknown" ? "未知"
  : observation.availability === "not_applicable" ? "不适用"
  : typeof observation.value === "boolean" ? observation.value ? "有" : "无"
  : String(observation.value ?? observation.text_value ?? numericValueText(null, observation.lower, observation.upper));
const evidenceText = (observation: ViewObservation) => observation.evidence_label ?? labels[observation.evidence_kind] ?? observation.nature ?? observation.evidence_kind;
const isOurs = (subject: ViewSubjectRef) => subject.type !== "competitor";
const markerKind = (kind: string) => ["observed", "measured"].includes(kind) ? "measured" : ["claimed", "vendor_claimed"].includes(kind) ? "claimed" : kind === "inferred" ? "inferred" : "other";

function Observation({ observation }: { observation: ViewObservation }) {
  return <div className={styles.observation}>
    <p><strong>{valueText(observation)}</strong><span>{evidenceText(observation)} · {labels[observation.availability] ?? observation.availability}</span>{!observation.comparable && <span data-warn="">不可比</span>}</p>
    <Reasons reasons={observation.reasons} />
    <ProposalSourceInspector sources={observation.source_refs} />
  </div>;
}

function Unmapped({ observations, subjects = [] }: { observations: ViewObservation[]; subjects?: ViewSubject[] }) {
  if (!observations.length) return null;
  const names = [...new Set(observations.map(observation => observation.parameter ?? observation.key ?? observation.observation_id))];
  return <details className={styles.footnote}><summary>未映射条目 {observations.length} 项：{names.join("、")}。保留原始名称，没有参与对标</summary>
    {observations.map((observation, index) => <div key={`${observation.observation_id}:${index}`} className={styles.footnoteItem}>
      <h4>{observation.parameter ?? observation.key ?? observation.observation_id} · {subjectLabel(observation.subject, subjects)}</h4>
      <Observation observation={observation} />
    </div>)}
  </details>;
}

function Unknowns({ unknowns, subjects = [] }: { unknowns: ViewUnknown[]; subjects?: ViewSubject[] }) {
  if (!unknowns.length) return null;
  return <details className={styles.footnote}><summary>未知或不可用 {unknowns.length} 项</summary>{unknowns.map((row, index) => <div key={index} className={styles.footnoteItem}><h4>{row.label ?? subjectLabel(row.subject, subjects)}</h4>{row.observation_id && <p className={styles.quiet}>观察编号：{row.observation_id}{row.price_index !== undefined ? ` · 价格记录索引：${row.price_index}` : ""}</p>}<Reasons reasons={row.reasons} />{row.source_refs !== undefined && <ProposalSourceInspector sources={row.source_refs} />}</div>)}</details>;
}

function UnmappedFeatures({ subjects }: { subjects: ViewSubject[] }) {
  return <>{subjects.filter(subject => subject.unmapped_features?.length).map(subject => <section key={`${subject.type}:${subject.id}`} className={styles.featureNotes}><h3>{subject.label} · 未映射的功能叙述</h3>{subject.unmapped_features!.map(feature => <div key={feature.item_id} className={styles.footnoteItem}><p className={styles.featureText}>{feature.text === null || feature.availability === "unknown" ? "来源不可用，暂不展示功能叙述。" : feature.text}</p><Reasons reasons={feature.reasons} /><ProposalSourceInspector sources={feature.source_refs} /></div>)}</section>)}</>;
}

type Mark = { key: string; left: number; kind: string; ours: boolean; label: string; title: string };
/* One axis per parameter: our target as a band (≥ / ≤ / range) or a point, competitors as dots.
   Only comparable, known and finitely representable values are drawn; everything stays listed below. */
type StripModel = { bands: { key: string; left: number; width: number }[]; marks: Mark[]; direction: string };
function stripModel(group: ViewComparisonGroup, subjects: ViewSubject[]): StripModel | null {
  const drawn = group.observations.flatMap((observation, index) => {
    if (!observation.comparable || observation.availability !== "known" || typeof observation.value === "boolean") return [];
    const value = observation.value === null || observation.value === undefined ? null : plotNumber(String(observation.value));
    const lower = observation.lower ? plotNumber(observation.lower) : null, upper = observation.upper ? plotNumber(observation.upper) : null;
    if (value === null && lower === null && upper === null) return [];
    return [{ observation, index, value, lower, upper }];
  });
  const numbers = drawn.flatMap(row => [row.value, row.lower, row.upper].filter((value): value is number => value !== null));
  if (!numbers.length) return null;
  const min = Math.min(...numbers), max = Math.max(...numbers);
  const pad = max > min ? (max - min) * .18 : Math.abs(max) * .2 || 1;
  const from = min - pad, span = max + pad - from;
  if (!Number.isFinite(span) || span <= 0) return null;
  const at = (value: number) => Math.round((value - from) / span * 1000) / 10;
  const bands: { key: string; left: number; width: number }[] = [];
  const marks: Mark[] = drawn.map(({ observation, index, value, lower, upper }) => {
    const ours = isOurs(observation.subject), name = subjectLabel(observation.subject, subjects);
    const text = valueText(observation);
    if (ours && value === null) bands.push({ key: `${index}`, left: lower !== null ? at(lower) : 0, width: (upper !== null ? at(upper) : 100) - (lower !== null ? at(lower) : 0) });
    const left = value !== null ? at(value) : lower !== null ? at(lower) : at(upper!);
    return { key: `${observation.observation_id}:${index}`, left, kind: markerKind(observation.evidence_kind), ours, label: ours ? text : `${name} ${text}`, title: `${name} · ${text} · ${evidenceText(observation)}` };
  });
  const direction = group.parameter.direction === "higher" ? "越高越好 →" : group.parameter.direction === "lower" ? "← 越低越好" : "";
  return { bands, marks, direction };
}

function Strip({ model: { bands, marks, direction } }: { model: StripModel }) {
  return <div className={styles.strip} role="img" aria-label={marks.map(mark => mark.title).join("；")}>
    <i className={styles.track} aria-hidden="true" />
    {bands.map(band => <i key={band.key} className={styles.band} style={{ left: `${band.left}%`, width: `${Math.max(band.width, 1)}%` }} aria-hidden="true" />)}
    {marks.map(mark => <span key={mark.key} className={styles.mark} data-kind={mark.kind} data-ours={mark.ours || undefined} style={{ left: `${mark.left}%` }} title={mark.title}><i aria-hidden="true" /><small>{mark.label}</small></span>)}
    {direction && <em className={styles.direction}>{direction}</em>}
  </div>;
}

/* 对标: each parameter is one row — name and condition, then an axis (规格) or the values side by side (功能).
   Opening a row lists every subject's value, evidence, reasons and sources, and the group's sample counts. */
function Comparison({ groups, subjects, features }: { groups: ViewComparisonGroup[]; subjects: ViewSubject[]; features: boolean }) {
  if (!groups.length) return <p className={styles.quiet}>当前立项书暂无可展示的{features ? "功能配置" : "规格对标"}分组。请核对条目是否已映射规格字典，并补充参数版本、单位和工况；缺失值仍保留为未知。</p>;
  return <ul className={styles.benchList}>{groups.map((group, index) => {
    const model = features ? null : stripModel(group, subjects);
    const strip = model ? <Strip model={model} /> : null;
    const unplotted = group.observations.filter(observation => !observation.comparable || observation.availability !== "known").length;
    const warn = group.separation_reasons.length ? labels[group.separation_reasons[0]] ?? group.separation_reasons[0] : unplotted ? `${unplotted} 条数据口径不同或未知，没有画上轴` : "";
    return <li key={index}><details className={styles.benchRow}>
      <summary>
        <span className={styles.benchName}>
          <span><strong>{group.parameter.name}</strong>{group.unit && <small>{group.unit}</small>}</span>
          <span className={styles.benchCondition}>{group.condition_note ?? "工况未提供"}</span>
          {warn && !features && <span className={styles.benchWarn}>{warn}</span>}
        </span>
        {strip ?? <span className={styles.benchValues}>{subjects.map(subject => {
          const observations = group.observations.filter(row => row.subject.id === subject.id && row.subject.type === subject.type);
          return <span key={`${subject.type}:${subject.id}`} className={styles.benchValue} data-ours={isOurs(subject) || undefined}><small>{isOurs(subject) ? "本立项书" : subject.label}</small><span>{observations.length ? observations.map(valueText).join("；") : "未知"}</span></span>;
        })}</span>}
      </summary>
      <div className={styles.benchDetail}>
        <ul>{subjects.map(subject => {
          const observations = group.observations.filter(row => row.subject.id === subject.id && row.subject.type === subject.type);
          return <li key={`${subject.type}:${subject.id}`}><span className={styles.benchSubject} data-ours={isOurs(subject) || undefined}>{subject.label}</span><div>{observations.length ? observations.map((observation, itemIndex) => <Observation key={`${observation.observation_id}:${itemIndex}`} observation={observation} />) : <p className={styles.quiet}>未知 · 未提供观察记录</p>}</div></li>;
        })}</ul>
        <p className={styles.quiet}>参数 v{group.parameter_version} · {group.unit ?? "单位未提供"} · {testConditions(group.test_conditions)} · 样本 {group.sample_count} · 可比 {group.comparable_count} · 未知 {group.unknown_count}</p>
        <Reasons reasons={group.separation_reasons} />
      </div>
    </details></li>;
  })}</ul>;
}

// Normalize decimal spelling only, without converting the authoritative value to Number.
function decimalIdentity(value: string): string | null {
  const parts = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value.trim());
  if (!parts) return null;
  const fraction = parts[3] ?? "";
  const digits = (parts[2] + fraction).replace(/^0+/, "");
  if (!digits) return "0";
  const trailing = digits.match(/0+$/)?.[0].length ?? 0;
  const exponent = BigInt(parts[4] ?? "0") - BigInt(fraction.length) + BigInt(trailing);
  return `${parts[1] === "-" ? "-" : ""}${trailing ? digits.slice(0, -trailing) : digits}e${exponent}`;
}

function plotNumber(value: string): number | null {
  const numeric = Number(value);
  const original = decimalIdentity(value);
  // Reject overflow, underflow and decimal digits lost in the display conversion.
  return Number.isFinite(numeric) && original !== null && original === decimalIdentity(String(numeric)) ? numeric : null;
}

function PositioningFacet({ group }: { group: ViewPositioningGroup }) {
  const identity = useId();
  // Coordinates are scaled for display only. All grouping and comparisons belong to the server.
  const records = group.points.map((point, index) => {
    const nx = plotNumber(point.x), ny = plotNumber(point.y);
    const reasons = [
      ...(point.evidence_kind === "unknown" ? ["plot_evidence_unknown"] : []),
      ...(nx === null || ny === null ? ["plot_value_unrepresentable"] : []),
    ];
    return { ...point, index, nx, ny, reasons };
  });
  const numeric = records.flatMap(point => point.reasons.length || point.nx === null || point.ny === null ? [] : [{ ...point, nx: point.nx, ny: point.ny }]);
  const bounds = numeric.reduce((range, point) => ({
    minX: Math.min(range.minX, point.nx), maxX: Math.max(range.maxX, point.nx),
    minY: Math.min(range.minY, point.ny), maxY: Math.max(range.maxY, point.ny),
  }), { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity });
  const { minX, maxX, minY, maxY } = bounds;
  const rangeUnsupported = numeric.length > 0 && (!Number.isFinite(maxX - minX) || !Number.isFinite(maxY - minY));
  const points = rangeUnsupported ? [] : numeric;
  const coordinate = (value: number, minimum: number, maximum: number, start: number, length: number) => minimum === maximum ? start + length / 2 : start + (value - minimum) / (maximum - minimum) * length;
  const price = group.price_context;
  return <section className="space-y-3 border-t border-border/60 pt-4">
    <h3 className="font-semibold">{group.parameter?.name ?? group.parameter_id} v{group.parameter_version} · {group.unit ?? "单位未提供"} · {group.condition_note ?? "工况未提供"}</h3>
    {group.test_conditions !== undefined && <p className="text-xs text-muted-foreground">{testConditions(group.test_conditions)}</p>}
    <p className="text-sm text-muted-foreground">{price.currency ?? "币种未提供"} · {labels[price.basis ?? ""] ?? price.basis ?? "价格口径未提供"} · {price.as_of ?? "日期未提供"} · {labels[price.channel ?? ""] ?? price.channel ?? "渠道未提供"} · {price.region ?? "地区未提供"}</p>
    <p className="text-xs text-muted-foreground">含税：{price.includes_tax === null ? "未知" : price.includes_tax ? "是" : "否"} · 含运费：{price.includes_shipping === null ? "未知" : price.includes_shipping ? "是" : "否"} · 样本 {group.sample_count}</p>
    {points.length > 0 ? <svg viewBox="0 0 560 290" role="img" aria-labelledby={`${identity}-title ${identity}-description`} className="w-full text-muted-foreground">
      <title id={`${identity}-title`}>同口径价格与参数定位</title><desc id={`${identity}-description`}>横轴价格，纵轴参数值。实测实心，宣传空心，推断虚线；详细数值与来源列于图后。</desc>
      <path d="M60 20 V240 H540" fill="none" stroke="currentColor" />
      <text x="60" y="260" fontSize="11" fill="currentColor">{text(minX)}</text><text x="535" y="260" fontSize="11" textAnchor="end" fill="currentColor">{text(maxX)}</text>
      <text x="52" y="235" fontSize="11" textAnchor="end" fill="currentColor">{text(minY)}</text><text x="52" y="30" fontSize="11" textAnchor="end" fill="currentColor">{text(maxY)}</text>
      <text x="300" y="283" fontSize="12" textAnchor="middle" fill="currentColor">价格（{price.currency ?? "币种未提供"}）</text>
      {points.map(point => <a key={point.index} href={`#${identity}-source-${point.index}`} aria-label={`${point.label}：价格 ${point.x}，参数 ${point.y}，查看来源`} onClick={() => {
        const detail = document.getElementById(`${identity}-source-${point.index}`);
        if (detail instanceof HTMLDetailsElement) detail.open = true;
      }}>
        {["observed", "measured", "claimed", "vendor_claimed", "inferred"].includes(point.evidence_kind)
          ? <circle cx={coordinate(point.nx, minX, maxX, 75, 445)} cy={coordinate(point.ny, minY, maxY, 225, -190)} r="6" className={point.subject.type === "competitor" ? "text-muted-foreground" : "text-primary"} fill={["observed", "measured"].includes(point.evidence_kind) ? "currentColor" : "var(--background)"} stroke="currentColor" strokeWidth="2" strokeDasharray={point.evidence_kind === "inferred" ? "3 2" : undefined}><title>{`${point.label} · ${point.x} / ${point.y} · ${labels[point.evidence_kind] ?? point.nature ?? point.evidence_kind}`}</title></circle>
          : <rect x={coordinate(point.nx, minX, maxX, 75, 445) - 5} y={coordinate(point.ny, minY, maxY, 225, -190) - 5} width="10" height="10" className={point.subject.type === "competitor" ? "text-muted-foreground" : "text-primary"} fill="currentColor"><title>{`${point.label} · ${labels[point.evidence_kind] ?? point.nature ?? point.evidence_kind}`}</title></rect>}
      </a>)}
    </svg> : <p className="text-sm text-muted-foreground">此分组没有可绘制的已知坐标。</p>}
    {points.length !== group.points.length && <p className="text-sm text-muted-foreground">部分记录为未知或未提供有效坐标，仅保留来源详情。</p>}
    <ul className="space-y-3">{records.map((point, index) => <li key={index} className="space-y-2"><p className="break-words text-sm [overflow-wrap:anywhere]">{point.label} · 价格 {point.x} · 参数 {point.y} · {labels[point.evidence_kind] ?? point.nature ?? point.evidence_kind}</p><Reasons reasons={[...point.reasons, ...(rangeUnsupported && point.reasons.length === 0 ? ["plot_range_unrepresentable"] : [])]} /><ProposalSourceInspector id={`${identity}-source-${index}`} sources={point.source_refs} /></li>)}</ul>
  </section>;
}

const statusOrder = ["ai_draft", "expert_pending", "item_status_unknown", "unknown", "confirmed"];
const availabilityOrder = ["known", "unknown", "conflicted", "availability_unknown", "availability_conflicted", "not_applicable"];

function Bar({ counts, order, tones }: { counts: Record<string, number>; order: string[]; tones: Record<string, string> }) {
  const keys = [...order.filter(key => counts[key]), ...Object.keys(counts).filter(key => !order.includes(key) && counts[key])];
  return <div className={styles.matBar} aria-hidden="true">{keys.length ? keys.map(key => <i key={key} data-tone={tones[key] ?? "neutral"} style={{ flex: counts[key] }} />) : <i data-tone="empty" style={{ flex: 1 }} />}</div>;
}

/* 成熟度: three figures, then what blocks a freeze. Only server counts and reasons; no composite score. */
function Maturity({ data, people }: { data: ViewMaturity; people: { id: string; name: string }[] }) {
  const total = Object.values(data.availability_counts).reduce((sum, count) => sum + count, 0);
  const known = data.availability_counts.known ?? 0;
  const list = (counts: Record<string, number>, order: string[]) => [...order.filter(key => key in counts), ...Object.keys(counts).filter(key => !order.includes(key))].map(key => `${labels[key] ?? key} ${counts[key]}`).join(" · ");
  return <div className={styles.maturity}>
    <div className={styles.matStats}>
      <div><span>关键规格</span><strong>{data.spec_count}<small>项</small></strong><Bar counts={data.item_status_counts} order={statusOrder} tones={{ ai_draft: "primary", expert_pending: "warn", confirmed: "good" }} /><p>{list(data.item_status_counts, statusOrder) || "还没有规格"}</p></div>
      <div><span>信息完整</span><strong>{known}<small>/ {total} 已知</small></strong><Bar counts={data.availability_counts} order={availabilityOrder} tones={{ known: "good", unknown: "warn", conflicted: "danger", not_applicable: "neutral" }} /><p>{list(Object.fromEntries(Object.entries(data.availability_counts).filter(([key]) => key !== "known")), availabilityOrder) || "没有未知或冲突"}</p></div>
      <div><span>方案</span><strong>{data.option_count}<small>个</small></strong><Bar counts={{ options: data.option_count }} order={["options"]} tones={{ options: "neutral" }} /><p data-warn={data.submission_checks.alternative_or_reason_required || undefined}>{data.submission_checks.alternative_or_reason_required ? "需填写没有替代方案的理由" : "已提供多个方案"}</p></div>
    </div>
    <p className={styles.quiet}>提交前：为什么值得做 {data.submission_checks.worth_it_present ? "已填写" : "待填写"} · 替代方案 {data.submission_checks.alternative_or_reason_required ? "需填写没有替代方案的理由" : "已提供多个方案"}</p>
    <section className={styles.matSection}>
      <header><h3>冻结前要处理</h3><span>{data.freeze_blockers.length} 项</span></header>
      {data.freeze_blockers.length ? <ul className={styles.matList}>{data.freeze_blockers.map(item => <li key={`${item.item_id}:${item.version}`}><details>
        <summary><i aria-hidden="true" /><strong>{text(item.content.parameter ?? item.content.key ?? item.item_id)}</strong><span className={styles.chips}>{item.blocker_reasons?.length ? item.blocker_reasons.map(reason => <span key={reason}>{labels[reason] ?? reason}</span>) : <span>服务器尚未提供逐项原因</span>}</span></summary>
        <div className={styles.matDetail}><p className={styles.quiet}>条目第 {item.version} 版</p><ProposalSourceInspector sources={item.source_refs ?? []} /></div>
      </details></li>)}</ul> : <p className={styles.quiet}>没有阻断冻结的条目。</p>}
    </section>
    {data.questions.length > 0 && <section className={styles.matSection}>
      <header><h3>待决问题</h3><span>{data.questions.length} 项</span></header>
      <ul className={styles.matList}>{data.questions.map(item => <li key={`${item.item_id}:${item.version}`} className={styles.matQuestion}><span>{text(item.content.question)}</span><small>{text(item.content.owner_name ?? people.find(person => person.id === item.content.owner_id)?.name ?? item.content.owner_id)} · {text(item.content.due_date)} · {labels[String(item.content.status)] ?? text(item.content.status)}</small></li>)}</ul>
    </section>}
    <p className={styles.quiet}>{data.guidance ?? "10–20 条关键规格仅作提示；不计算综合分。"}</p>
  </div>;
}

export function ProposalViews({ view, result, document: currentDocument, people = [], loading = false, error, onRetry, onViewChange, navigation = true }: {
  view: ProposalViewName; result: ProposalViewResponse | null; document: ProposalViewDocument;
  people?: { id: string; name: string }[];
  navigation?: boolean; loading?: boolean; error?: string | null; onRetry?: () => void; onViewChange?: (view: ProposalViewName) => void;
}) {
  const current = isProposalViewResponse(result) && result.view === view && matchesProposalDocument(result, currentDocument);
  let content;
  if (loading) content = <p role="status" className={styles.quiet}>正在读取当前立项书视图…</p>;
  else if (error) content = <p role="alert">{error}</p>;
  else if (!result || !current) content = <p role="status" className={styles.quiet}>当前立项书版本的视图尚不可用，请重新读取。</p>;
  else if (result.view === "definition-maturity") content = <Maturity data={result.data} people={people} />;
  else if (result.view === "positioning") content = <div className="space-y-4"><p className="text-sm text-muted-foreground">实测实心 · 宣传空心 · 推断虚线 · 其他性质方形 · 我方橙色 · 竞品灰色。未知 {result.data.unknown_count} 条，不绘制坐标。</p>{result.data.groups.length === 0 && <p>当前立项书暂无可绘制的定位分组。请核对已映射的参数、数值、单位和工况；未知值不会绘制成坐标。</p>}{result.data.groups.map((group, index) => <PositioningFacet key={`${result.document_digest}:${group.key}:${index}`} group={group} />)}<Unknowns unknowns={[...result.data.unknowns, ...(result.data.unavailable ?? [])]} /><Unmapped observations={result.data.unmapped} /></div>;
  else {
    const features = result.view === "feature-config";
    const competitors = result.data.subjects.filter(subject => !isOurs(subject)).length;
    content = <div className={styles.bench}>
      {!features && <p className={styles.legend}><span data-kind="band">本立项书目标</span><span data-kind="measured">实测</span><span data-kind="claimed">宣传</span><span data-kind="inferred">推断</span><em>{result.data.groups.length} 项参数 · {competitors ? `${competitors} 个竞品` : "还没有竞品数据"}</em></p>}
      <Comparison groups={result.data.groups} subjects={result.data.subjects} features={features} />
      <Unmapped observations={result.data.unmapped} subjects={result.data.subjects} />
      {features && <UnmappedFeatures subjects={result.data.subjects} />}
      <Unknowns unknowns={result.data.unavailable ?? []} subjects={result.data.subjects} />
    </div>;
  }
  return <section className={styles.view} aria-label="立项书视图">
    {navigation && onViewChange && <nav aria-label="切换立项书视图" className={styles.tabs}>{(Object.keys(proposalViewNames) as ProposalViewName[]).map(name => <Button className={styles.viewChip} size="xs" key={name} type="button" variant={view === name ? "secondary" : "ghost"} aria-current={view === name ? "page" : undefined} onClick={() => onViewChange(name)}>{proposalViewNames[name]}</Button>)}</nav>}
    <h2 className={navigation && onViewChange ? styles.viewTitle : "sr-only"}>{proposalViewNames[view]}</h2>
    {current && !loading && !error && (["frozen", "submission"].includes(result!.document_mode) || result!.context_changes.length > 0) && <p className={styles.viewNote}>{["frozen", "submission"].includes(result!.document_mode) ? `提交时的版本 · 第 ${result!.revision} 版` : ""}{result!.context_changes.length > 0 ? `${["frozen", "submission"].includes(result!.document_mode) ? " · " : ""}相关资料已有变化，请核对来源。` : ""}</p>}
    {content}
    {!loading && (error || !current) && onRetry && <Button type="button" variant="outline" onClick={onRetry}>重新读取当前视图</Button>}
  </section>;
}
