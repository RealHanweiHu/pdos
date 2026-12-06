"use client";

import { ArrowRight, ChatCircleText, ClipboardText, ListChecks, NotePencil, UsersThree } from "@phosphor-icons/react";
import styles from "./project-meetings.module.css";

/**
 * 会议 is designed (meeting skill pack, S5 会议/周报) but not built yet. This page says so plainly,
 * describes what it will do, and points to what already works — no sample data, no inert buttons.
 */
export function ProjectMeetings({ onOpenOverview, onOpenTasks, onWriteUpdate }: { onOpenOverview: () => void; onOpenTasks: () => void; onWriteUpdate: () => void }) {
  return <section className={styles.page} aria-label="会议">
    <header className={styles.head}>
      <span className={styles.icon} aria-hidden="true"><UsersThree size={20}/></span>
      <div>
        <h2>会议 <span className={styles.tag}>规划中</span></h2>
        <p>项目例会、评审会和专题会的准备与跟进。功能还在建设中，目前不能创建或记录会议。</p>
      </div>
    </header>

    <ol className={styles.steps} aria-label="会议功能将包含">
      <li><ClipboardText size={16} aria-hidden="true"/><div><strong>会前</strong><p>小Pai 按议题汇总要讨论的任务、风险、逾期承诺和上次会议的待办，生成会前材料。</p></div></li>
      <li><NotePencil size={16} aria-hidden="true"/><div><strong>会后</strong><p>把纪要里的决定和行动项转成任务草稿，确认后分派给对应的人。</p></div></li>
      <li><ListChecks size={16} aria-hidden="true"/><div><strong>下次会议</strong><p>自动列出上次会议的行动项，逐项看是否已经落实。</p></div></li>
    </ol>

    <div className={styles.now}>
      <h3>现在可以先用</h3>
      <button type="button" onClick={onOpenOverview}><ChatCircleText size={15} aria-hidden="true"/><span><strong>项目讨论</strong>在概览的「讨论」里记录会上的结论</span><ArrowRight size={13} aria-hidden="true"/></button>
      <button type="button" onClick={onOpenTasks}><ListChecks size={15} aria-hidden="true"/><span><strong>新建任务</strong>把会上定下的行动项建成任务并分派</span><ArrowRight size={13} aria-hidden="true"/></button>
      <button type="button" onClick={onWriteUpdate}><NotePencil size={15} aria-hidden="true"/><span><strong>写项目周报</strong>把会议结论同步给项目成员</span><ArrowRight size={13} aria-hidden="true"/></button>
    </div>
  </section>;
}
