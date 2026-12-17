"use client";

import { moneyText, proposalBrief, type BriefItem, type Economics } from "@/lib/proposal-brief";
import styles from "./proposal-document.module.css";

/** P256 立项摘要: what a reviewer decides on, at the top of the 立项书, computed from its items. */
export function ProposalBrief({ items, economics, kind, missing, sources }: { items: BriefItem[]; economics: Economics; kind: unknown; missing: string[]; sources: string }) {
  const brief = proposalBrief(items, kind);
  const launch = brief.launch
    ? brief.launch.weeks == null ? brief.launch.date
      : brief.launch.weeks < 0 ? `${brief.launch.date}（已过）`
        : `${brief.launch.date}（还有 ${brief.launch.weeks} 周）`
    : "未定";
  const specs = brief.specs.total
    ? `${brief.specs.total} 项规格：${brief.specs.confirmed} 项人工确认，${brief.specs.aiDraft} 项 AI 草稿，${brief.specs.pending} 项待确认`
    : "还没有关键规格";
  return <section className={styles.brief} aria-label="立项摘要">
    <header className={styles.itemHeading}><h2>立项摘要 · {brief.question}</h2>{missing.length > 0 && <span className={styles.metaWarn}>提交前还差：{missing.join("、")}</span>}</header>
    <dl className={styles.briefGrid}>
      <div><dt>单台毛利</dt><dd>{economics.unit_margin ? `${moneyText(economics.unit_margin)} · ${economics.margin_percent == null ? "—" : `${economics.margin_percent}%`}` : "—"}</dd></div>
      <div><dt>模具回收</dt><dd>{economics.payback_units ? `卖到 ${economics.payback_units.toLocaleString("zh-CN")} 台` : "—"}</dd></div>
      <div><dt>预计总毛利</dt><dd>{economics.total_margin ? moneyText(economics.total_margin) : "—"}</dd></div>
      <div><dt>上市</dt><dd>{launch}</dd></div>
    </dl>
    {economics.notes.length > 0 && <p className={styles.briefNote}>{economics.notes.join(" ")}</p>}
    <div className={styles.briefRows}>
      <div><h3>还没定的事{brief.unknownTotal > 3 ? `（共 ${brief.unknownTotal} 项，先看这 3 项）` : ""}</h3>
        {brief.unknowns.length ? <ul>{brief.unknowns.map((text, index) => <li key={index}>{text}</li>)}</ul> : <p>没有登记未决问题或风险。</p>}
      </div>
      <div><h3>依据</h3><p>{specs}；{sources}。</p></div>
    </div>
  </section>;
}
