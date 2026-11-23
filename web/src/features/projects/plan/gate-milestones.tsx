import type { Project } from "@/lib/project-plan-view";
import { validTime } from "./plan-schedule";
import styles from "../project-plan-compact.module.css";

/**
 * The next gate as one row with its four times in separate cells. They are different facts and are never merged:
 * a missing time reads "未知", a gate with no commitment reads "暂无", and nothing is filled in from another column.
 */
export function GateMilestones({ governance, timezone }: { governance?: Project["governance"]; timezone?: string }) {
  const date = (text: string | null | undefined) => {
    if (!validTime(text)) return "未知";
    const value = new Date(text), sameYear = value.getFullYear() === new Date().getFullYear();
    try { return value.toLocaleDateString("zh-CN", { ...(sameYear ? {} : { year: "numeric" }), month: "numeric", day: "numeric", timeZone: timezone }); }
    catch { return value.toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" }); }
  };
  const timeline = governance?.timeline;
  const commitments = timeline?.commitments ?? [];
  const cells: [string, string, string?][] = [
    ["基线", date(timeline?.baseline?.latest_finish)],
    ["预测", date(timeline?.forecast?.latest_finish)],
    ["承诺", commitments.length ? commitments.map(item => date(item.promised_at)).join("、") : "暂无", commitments.length && commitments.every(item => item.fulfilled) ? "已履行" : undefined],
    ["实际", date(timeline?.actual)],
  ];
  const name = governance?.next_gate_name ?? (governance?.completed ? "门禁已全部通过" : "下一门禁");
  return <section className={styles.milestones} aria-label="门禁里程碑">
    <div className={styles.milestoneRow}>
      <div className={styles.milestoneName}><strong>{name}</strong>{governance?.current_stage && <span>{governance.current_stage.name}</span>}</div>
      {cells.map(([label, text, note]) => <div key={label} className={styles.milestoneCell} data-unknown={text === "未知" || undefined}><span>{label}</span><p>{text}{note && <small>{note}</small>}</p></div>)}
    </div>
    {!timeline?.task_key && <p className={styles.milestoneHint}>当前阶段还没有关联门禁任务。</p>}
  </section>;
}
