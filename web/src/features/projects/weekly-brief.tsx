"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { formatMoment } from "@/lib/format-time";
import { costText, nodeText, periodText, readWeeklyBrief, updateText, weeklyBriefDocument, type WeeklyApi, type WeeklyBrief as Brief } from "./lib/weekly-brief";
import styles from "./weekly-brief.module.css";

type Props = { api: WeeklyApi; onOpenProject?: (line: Brief["projects"][number]) => void };

/** 本周一页（D812，P240）：驾驶舱同一份读取按规则排成一页，可复制成文字或打印；不经过模型。 */
export function WeeklyBrief({ api, onOpenProject }: Props) {
  const [attempt, setAttempt] = useState(0);
  const [reading, setReading] = useState<{ attempt: number; data?: Brief; error?: string } | null>(null);
  useEffect(() => {
    let active = true;
    void readWeeklyBrief(api).then(data => { if (active) setReading({ attempt, data }); })
      .catch(failure => { if (active) setReading({ attempt, error: failure instanceof Error ? failure.message : "没能读取本周一页。" }); });
    return () => { active = false; };
  }, [api, attempt]);
  const current = reading?.attempt === attempt ? reading : null;
  if (current?.error) return <p className={styles.notice} role="alert">没能读取本周一页：{current.error} <Button type="button" size="xs" variant="outline" onClick={() => setAttempt(value => value + 1)}>重新读取</Button></p>;
  if (!current?.data) return <p className={styles.notice} role="status">正在汇总本周的项目情况…</p>;
  return <WeeklyBriefView data={current.data} onOpenProject={onOpenProject} onReload={() => setAttempt(value => value + 1)}/>;
}

export function WeeklyBriefView({ data, onOpenProject, onReload }: { data: Brief; onOpenProject?: Props["onOpenProject"]; onReload?: () => void }) {
  const [notice, setNotice] = useState("");
  const now = new Date(data.as_of), h = data.headline;
  // The first paragraph of the text is the summary; the rest is one line per project, shown as the table below.
  const points = data.text.split("\n\n")[0].split("\n").slice(1);
  async function copy() {
    try { await navigator.clipboard.writeText(data.text); setNotice("已复制，可以直接粘贴到钉钉或微信。"); }
    catch { setNotice("浏览器没有允许复制，请手动选中下面的文字。"); }
  }
  function print() {
    const page = window.open("", "_blank");
    if (!page) { setNotice("浏览器拦截了打印窗口，请允许弹出窗口后再试，或先复制文字。"); return; }
    page.document.write(weeklyBriefDocument(data)); page.document.close(); page.focus(); page.print();
  }
  return <section className={styles.brief} aria-label="本周一页">
    <header className={styles.head}>
      <div><h3>本周一页 · {periodText(data)}</h3><p>截至 {formatMoment(data.as_of, { now })} · {data.basis}</p></div>
      <div className={styles.actions}>
        <Button type="button" size="sm" onClick={() => void copy()}>复制文字</Button>
        <Button type="button" size="sm" variant="outline" onClick={print}>打印 / 存为 PDF</Button>
        {onReload && <Button type="button" size="sm" variant="ghost" onClick={onReload}>刷新</Button>}
      </div>
    </header>
    {notice && <p className={styles.notice} role="status">{notice}</p>}
    <dl className={styles.tiles} aria-label="本周摘要">
      <div><dt>在办项目</dt><dd>{h.projects}</dd><small>{h.health.filter(item => item.count).map(item => `${item.label} ${item.count}`).join(" · ") || "—"}</small></div>
      <div><dt>延期</dt><dd data-alert={h.delayed > 0 || undefined}>{h.delayed}</dd><small>下一节点晚于基线</small></div>
      <div><dt>成本超目标</dt><dd data-alert={h.over_cost > 0 || undefined}>{h.over_cost}</dd><small>估算高于目标</small></div>
      <div><dt>本周新开问题</dt><dd>{h.issues_opened}</dd><small>关闭 {h.issues_closed}</small></div>
      <div><dt>未关问题</dt><dd>{h.issues_open}</dd><small>全部在办项目</small></div>
      <div><dt>周报</dt><dd data-alert={h.updates_missing > 0 || undefined}>{h.updates_published}</dd><small>{h.updates_missing ? `逾期未发 ${h.updates_missing}` : "本周已发"}</small></div>
    </dl>
    <ul className={styles.points} aria-label="本周要点">{points.map(line => <li key={line}>{line}</li>)}</ul>
    {data.projects.length > 0 && <div className={styles.scroll}><table className={styles.table}>
      <thead><tr><th>项目</th><th>阶段</th><th>健康度</th><th>下一节点</th><th>成本</th><th>未关问题</th><th>最近进展</th></tr></thead>
      <tbody>{data.projects.map(line => <tr key={line.id}>
        <td>{onOpenProject ? <button type="button" className={styles.name} onClick={() => onOpenProject(line)}>{line.name}</button> : <b>{line.name}</b>}<small>{[line.category, line.owner, line.new ? "本周新立项" : null].filter(Boolean).join(" · ")}</small></td>
        <td>{line.stage ?? "未采用阶段框架"}{line.gates_passed.length > 0 && <small>本周通过 {line.gates_passed.map(gate => gate.stage ?? "阶段评审").join("、")}</small>}</td>
        <td>{line.health.label}{line.health.reason && <small>{line.health.reason}</small>}</td>
        <td className={line.delay_days ? styles.late : undefined}>{nodeText(line, now)}</td>
        <td className={line.cost_delta !== null && Number(line.cost_delta) > 0 ? styles.late : undefined}>{costText(line)}</td>
        <td>{line.open_issues}{(line.opened > 0 || line.closed > 0) && <small>本周 +{line.opened} / −{line.closed}</small>}</td>
        <td className={line.update_missing ? styles.late : undefined}>{updateText(line, now)}</td>
      </tr>)}</tbody>
    </table></div>}
    <p className={styles.foot}>只汇总你在驾驶舱里看得到的项目。“延期”指下一节点当前的预测晚于基线，不判断是不是本周才晚的；问题数是最近 7 天登记和关闭的。复制或打印出去的内容由你自己决定发给谁。</p>
  </section>;
}
