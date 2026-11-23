"use client";

import type { DraftChange, Groups } from "./contracts";
import styles from "./draft-review.module.css";

type Field = [key: string, label: string, list?: boolean];
const fields: Record<string, Field[]> = {
  boundary: [["definition", "范围定义"], ["includes", "包含哪些产品", true], ["excludes", "排除哪些产品", true], ["classification_rule", "判断原则"], ["criteria_note", "补充说明"]],
  segment: [["segment", "目标用户"], ["jtbd", "用户要完成的事", true], ["channels", "购买渠道", true], ["regions", "适用地区", true]],
  research_question: [["question", "待核实的问题"]],
  competitor: [["brand", "品牌"], ["model", "型号"]],
  voice: [["label", "反馈内容"], ["source_platform", "反馈平台"]],
  regulation: [["instrument", "法规名称"], ["region", "适用地区"], ["applicability", "适用情况"]],
  verified_answer: [["title", "标题"], ["question", "问题"], ["answer", "回答"]],
  parameters: [["name", "参数名称"], ["unit", "单位"], ["standard_condition", "测试条件"], ["method", "测试方法"], ["acceptance_criterion", "合格标准"], ["change_note", "备注"]],
};
const names: Record<string,string> = { boundary: "品类范围", segment: "使用场景", research_question: "待核实的问题", competitor: "竞品", voice: "用户反馈", regulation: "法规", verified_answer: "问答" };
export function DraftFields({ groups, group, competitors, changes, onChange }: {
  groups: Groups; group: DraftChange["group"]; competitors?: boolean; changes: DraftChange[];
  onChange: (change: DraftChange) => void;
}) {
  const entries = groups[group].map((entry, index) => ({ entry, index })).filter(({ entry }) =>
    group === "parameters" || Boolean(competitors) === (entry.kind === "competitor"));
  return <div className={styles.editRows}>{entries.map(({ entry, index }) => {
    const kind = group === "knowledge" ? String(entry.kind) : group;
    const body = group === "knowledge" ? entry.content as Record<string, unknown> : entry;
    return <fieldset key={index}><legend>{kind === "parameters" ? String(entry.name) : names[kind]}</legend>
      {fields[kind]?.map(([field, label, list]) => {
        const change = changes.find(c => c.group === group && c.index === index && c.field === field);
        const value = change ? change.value : body[field];
        return <label key={field}>{label}{list && <small>每行一项</small>}
          <textarea rows={list || field === "definition" ? 3 : 1} value={Array.isArray(value) ? value.join("\n") : String(value ?? "")}
            onChange={e => onChange({ group, index, field, value: list ? e.target.value.split("\n") : e.target.value })}/></label>;
      })}
    </fieldset>;
  })}{!entries.length && <p className={styles.muted}>当前草案尚无此类条目。</p>}</div>;
}

export function cleanChanges(changes: DraftChange[], groups: Groups): DraftChange[] {
  return changes.flatMap(change => {
    const row = groups[change.group]?.[change.index];
    if (!row) return [];
    const kind = change.group === "knowledge" ? String(row.kind) : "parameters";
    if (!fields[kind]?.some(([key]) => key === change.field)) return [];
    const original = (change.group === "knowledge" ? row.content as Record<string,unknown> : row)[change.field];
    const value = Array.isArray(change.value) ? change.value.map(v => v.trim()).filter(Boolean) : change.value?.trim() || null;
    return JSON.stringify(original ?? null) === JSON.stringify(value) ? [] : [{ ...change, value }];
  });
}

export function applyChanges(groups: Groups, changes: DraftChange[]): Groups {
  const result = structuredClone(groups);
  for (const c of cleanChanges(changes, groups)) {
    const row = result[c.group][c.index];
    const body = c.group === "knowledge" ? row.content as Record<string,unknown> : row;
    body[c.field] = c.value;
  }
  return result;
}
