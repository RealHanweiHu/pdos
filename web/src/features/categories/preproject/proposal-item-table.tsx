"use client";

/* Operate (10-25 platform design): options sit side by side as A/B columns and
   questions as one compact row each. Cells edit in place; ordinary edits collect
   as drafts for one "保存修订", while a new question or a change of question,
   owner or due date still goes through its own one-time confirmation. */
import { useLayoutEffect, useRef, useState } from "react";
import { Check, Plus, Trash, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type {
  ProposalEditableItem,
  ProposalPatch,
  ProposalDrafts,
  ProposalRowDraft,
} from "@/lib/proposal-spec-editor";
import styles from "./proposal-document.module.css";

export type NewQuestion = { key: string; question: string; owner_id: string; due_date: string };
/** `can_read_proposal` comes from the participants read (D337); a server without it lists everyone. */
export type ProposalPerson = { id: string; name: string; can_read_proposal?: boolean };
/** Question owners must be able to read this proposal; the server rule is the same. */
export const questionOwners = (people: ProposalPerson[]) => people.filter(person => person.can_read_proposal !== false);
type Props = ProposalDrafts & {
  items: ProposalEditableItem[];
  people: ProposalPerson[];
  editable: boolean;
  busy: boolean;
  mutate: (ops: ProposalPatch[]) => Promise<boolean>;
  kind: "option" | "question";
  onAssignQuestion?: (item: ProposalEditableItem, content: Record<string, unknown>) => void;
  /** Unsaved new question rows; each is saved directly by the owner, or through one confirmation. */
  newQuestions?: NewQuestion[];
  onNewQuestions?: (rows: NewQuestion[]) => void;
  onCreateQuestion?: (row: NewQuestion) => void;
  /** P251 / D819: the proposal owner saves new and reassigned questions directly. */
  directQuestions?: boolean;
};

const optionKinds: Record<string, string> = { new: "新方案", status_quo: "保持现状", do_nothing: "不开展" };
const questionStates: Record<string, string> = { open: "待答复", answered: "已答复", carried: "已转入项目" };
const letter = (index: number) => index < 26 ? String.fromCharCode(65 + index) : String(index + 1);
const summaryField = (content: Record<string, unknown>) =>
  "summary" in content ? "summary" : "text" in content ? "text" : "description" in content ? "description" : "summary";
const questionAssignment = ["question", "owner_id", "due_date"] as const;

/** Keep only values that differ from the saved item; an unchanged row is not a draft. */
export function draftChange(currentItem: ProposalEditableItem, entry: ProposalRowDraft | undefined, key: string, value: string): ProposalRowDraft | null {
  const item = entry?.item ?? currentItem;
  const values = { ...entry?.values, [key]: value };
  for (const [name, next] of Object.entries(values)) if (String(item.content[name] ?? "") === next) delete values[name];
  return Object.keys(values).length ? { item, values } : null;
}

function OptionComparison({ items, editable, busy, mutate, drafts = {}, onDraft }: Props) {
  const [adding, setAdding] = useState<{ name: string; kind: string; summary: string } | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const newName = useRef<HTMLInputElement>(null);
  const focusAfter = useRef<"new" | "add" | null>(null);
  // The target waits while a save is busy: disabled controls cannot take focus (D336).
  useLayoutEffect(() => {
    if (busy) return;
    if (focusAfter.current === "new") newName.current?.focus();
    else if (focusAfter.current === "add") addButton.current?.focus();
    focusAfter.current = null;
  }, [adding, items.length, busy]);
  const columns = items.map(currentItem => {
    const entry = drafts[currentItem.item_id];
    const item = entry?.item ?? currentItem;
    const content: Record<string, unknown> = { ...item.content, ...entry?.values };
    return { currentItem, entry, item, content, stale: !!entry && item.version !== currentItem.version };
  });
  const change = (currentItem: ProposalEditableItem, key: string, value: string) =>
    onDraft?.(currentItem.item_id, draftChange(currentItem, drafts[currentItem.item_id], key, value));
  const locked = busy || !editable;
  const count = items.length + (adding ? 1 : 0);
  return (
    <section className={styles.panel} aria-label="方案对比">
      <header className={styles.panelHeading}>
        <h2>方案对比</h2>
        <span>{items.length} 个方向</span>
        {editable && !adding && (
          <Button ref={addButton} size="xs" variant="ghost" disabled={busy} onClick={() => { focusAfter.current = "new"; setAdding({ name: "", kind: "new", summary: "" }); }}>
            <Plus />添加方案
          </Button>
        )}
      </header>
      {count > 0 && (
        <ol className={styles.optionGrid} aria-label="方案对比" style={{ ["--options" as string]: Math.min(count, 3) }}>
          {columns.map(({ currentItem, item, content, entry, stale }, index) => {
            const field = summaryField(currentItem.content);
            return (
              <li key={currentItem.item_id} className={styles.optionCard} data-draft={entry ? "true" : undefined}>
                <header className={styles.optionHead}>
                  <span className={styles.optionLetter}>方案 {letter(index)}</span>
                  {!editable && <span className={styles.optionKind}>{optionKinds[String(content.kind)] ?? "未确定"}</span>}
                  {item.origin === "ai_draft" && <small className={styles.cellNote}>AI 起草</small>}
                  {editable && (
                    <button
                      type="button"
                      className={styles.cellAction}
                      disabled={busy}
                      aria-label={`删除方案 ${letter(index)}`}
                      title={`删除方案 ${letter(index)}`}
                      onClick={async () => {
                        if (await mutate([{ op: "remove", item_id: currentItem.item_id, base_version: currentItem.version, kind: "option", content: currentItem.content, source_refs: currentItem.source_refs }])) {
                          onDraft?.(currentItem.item_id, null);
                          focusAfter.current = "add";
                        }
                      }}
                    >
                      <Trash size={13} />
                    </button>
                  )}
                </header>
                {editable ? <>
                  <input className={styles.optionName} aria-label={`方案 ${letter(index)} 名称`} disabled={locked} value={String(content.name ?? "")} placeholder="方案名称" onChange={event => change(currentItem, "name", event.target.value)} />
                  <select aria-label={`方案 ${letter(index)} 类型`} disabled={locked} value={String(content.kind ?? "")} onChange={event => change(currentItem, "kind", event.target.value)}>
                    {Object.entries(optionKinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                  <textarea aria-label={`方案 ${letter(index)} 说明`} disabled={locked} rows={4} value={String(content[field] ?? "")} placeholder="补充方案方向" onChange={event => change(currentItem, field, event.target.value)} />
                </> : <>
                  <strong className={styles.optionTitle}>{String(content.name ?? "")}</strong>
                  <p className={styles.cellText}>{String(content[field] ?? "") || "未填写说明"}</p>
                </>}
                {entry && (
                  <div className={styles.cellFooter}>
                    <span>{stale ? "版本已更新，草稿已保留；撤销后重新编辑。" : "未保存"}</span>
                    <Button size="xs" variant="ghost" disabled={busy} aria-label={`撤销方案 ${letter(index)} 的编辑`} onClick={() => onDraft?.(currentItem.item_id, null)}><X />撤销</Button>
                  </div>
                )}
              </li>
            );
          })}
          {adding && (
            <li className={styles.optionCard} data-draft="true">
              <header className={styles.optionHead}><span className={styles.optionLetter}>方案 {letter(items.length)} · 新增</span><small className={styles.cellNote}>尚未保存</small></header>
              <input ref={newName} className={styles.optionName} aria-label="新方案名称" disabled={busy} value={adding.name} placeholder="方案名称" onChange={event => setAdding({ ...adding, name: event.target.value })} />
              <select aria-label="新方案类型" disabled={busy} value={adding.kind} onChange={event => setAdding({ ...adding, kind: event.target.value })}>{Object.entries(optionKinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
              <textarea aria-label="新方案说明" disabled={busy} rows={4} value={adding.summary} placeholder="补充方案方向" onChange={event => setAdding({ ...adding, summary: event.target.value })} />
              <div className={styles.cellFooter}>
                <Button
                  size="xs"
                  disabled={busy || !adding.name.trim()}
                  onClick={async () => {
                    const summary = adding.summary.trim();
                    if (await mutate([{ op: "upsert", kind: "option", content: { name: adding.name.trim(), kind: adding.kind, ...(summary ? { summary } : {}) }, source_refs: [] }])) {
                      focusAfter.current = "add";
                      setAdding(null);
                    }
                  }}
                >
                  <Check />保存方案
                </Button>
                <Button size="xs" variant="ghost" disabled={busy} onClick={() => { focusAfter.current = "add"; setAdding(null); }}>取消</Button>
              </div>
            </li>
          )}
        </ol>
      )}
      {!count && <p className={styles.empty}>{editable ? "至少两个方案，或在提交时写明没有替代方案的理由。" : "还没有方案。"}</p>}
    </section>
  );
}

function QuestionRow({ item: currentItem, index, people, editable, busy, mutate, drafts = {}, onDraft, onAssignQuestion, onRemoved, directQuestions }: Omit<Props, "items" | "kind"> & { item: ProposalEditableItem; index: number; onRemoved: () => void }) {
  const entry = drafts[currentItem.item_id];
  const item = entry?.item ?? currentItem;
  const content: Record<string, unknown> = { ...item.content, ...entry?.values };
  const stale = !!entry && item.version !== currentItem.version;
  const carried = currentItem.content.status === "carried";
  const reassigning = questionAssignment.some(key => String(content[key] ?? "") !== String(item.content[key] ?? ""));
  const change = (key: string, value: string) => onDraft?.(currentItem.item_id, draftChange(currentItem, entry, key, value));
  const locked = busy || !editable || carried;
  const label = String(currentItem.content.question ?? `问题 ${index + 1}`);
  const owner = people.find(person => person.id === content.owner_id)?.name ?? "未取得姓名";
  const eligible = questionOwners(people);
  const ownerUnreadable = people.some(person => person.id === content.owner_id && person.can_read_proposal === false);
  if (!editable)
    return (
      <li className={styles.questionItem}>
        <span className={styles.questionStatus} data-state={String(content.status)} aria-hidden="true"/>
        <div className={styles.questionMain}>
          <span className={styles.cellText}>{String(content.question ?? "")}</span>
          {typeof content.answer === "string" && content.answer && <p className={styles.questionAnswer}>答复：{content.answer}</p>}
          <small className={styles.questionMeta}>{questionStates[String(content.status)] ?? "待答复"} · {owner} · {String(content.due_date ?? "期限未定")}{item.origin === "ai_draft" ? " · AI 起草" : ""}</small>
        </div>
      </li>
    );
  return (
    <li className={styles.questionItem} data-draft={entry ? "true" : undefined}>
      <span className={styles.questionStatus} data-state={String(content.status)} aria-hidden="true"/>
      <div className={styles.questionMain}>
        <input data-question-input="" className={styles.questionInput} aria-label={`问题内容 ${index + 1}`} disabled={locked} value={String(content.question ?? "")} placeholder="填写问题" title={String(content.question ?? "")} onChange={event => change("question", event.target.value)} />
        <div className={styles.questionFields}>
        <select aria-label={`问题负责人 ${index + 1}`} aria-describedby={ownerUnreadable ? `question-owner-note-${currentItem.item_id}` : undefined} disabled={locked} value={String(content.owner_id ?? "")} onChange={event => change("owner_id", event.target.value)}>
          {!eligible.some(person => person.id === content.owner_id) && <option value={String(content.owner_id ?? "")}>{ownerUnreadable ? `${owner}（不能读此立项书）` : "未取得姓名"}</option>}
          {eligible.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}
        </select>
        <input type="date" aria-label={`问题期限 ${index + 1}`} required disabled={locked} value={String(content.due_date ?? "")} onChange={event => change("due_date", event.target.value)} />
        {carried ? questionStates.carried : (
          <>
            <select aria-label={`问题状态 ${index + 1}`} disabled={locked} value={String(content.status ?? "open")} onChange={event => change("status", event.target.value)}>
              <option value="open">待答复</option>
              <option value="answered">已答复</option>
            </select>
            {content.status === "answered" && <input aria-label={`问题答复 ${index + 1}`} disabled={locked} value={String(content.answer ?? "")} placeholder="填写答复" onChange={event => change("answer", event.target.value)} />}
          </>
        )}
        </div>
        {ownerUnreadable && <small id={`question-owner-note-${currentItem.item_id}`} className={styles.cellNote}>该负责人不能读此立项书，改派前先共享立项书或另选负责人。</small>}
        {(stale || reassigning || item.origin === "ai_draft") && <small className={styles.cellNote}>{stale ? "版本已更新，草稿已保留；撤销后重新编辑。" : reassigning ? (directQuestions ? "问题、负责人或期限有变化，保存后生效。" : "问题、负责人或期限有变化，需核对一次责任安排。") : "AI 起草"}</small>}
      </div>
        <div className={styles.rowTools}>
          {reassigning && (
            <Button size="icon" variant="ghost" disabled={busy || stale || !String(content.question ?? "").trim() || !String(content.due_date ?? "")} aria-label={directQuestions ? `保存改派：${label}` : `核对改派：${label}`} title={directQuestions ? "保存新的责任安排" : "核对新的责任安排"} onClick={() => onAssignQuestion?.(item, content)}>
              <Check size={14} />
            </Button>
          )}
          {entry && <Button size="icon" variant="ghost" disabled={busy} aria-label={`撤销此行编辑：${label}`} title="撤销此行编辑" onClick={() => onDraft?.(currentItem.item_id, null)}><X size={14} /></Button>}
          {!carried && (
            <Button
              size="icon"
              variant="ghost"
              disabled={busy}
              aria-label={`删除问题：${label}`}
              title="删除问题"
              onClick={async () => {
                if (await mutate([{ op: "remove", item_id: currentItem.item_id, base_version: currentItem.version, kind: "question", content: currentItem.content, source_refs: currentItem.source_refs }])) {
                  onDraft?.(currentItem.item_id, null);
                  onRemoved();
                }
              }}
            >
              <Trash size={14} />
            </Button>
          )}
        </div>
    </li>
  );
}

function QuestionTable(props: Props) {
  const { items, people, editable, busy, newQuestions = [], onNewQuestions, onCreateQuestion, directQuestions } = props;
  const addButton = useRef<HTMLButtonElement>(null);
  const table = useRef<HTMLUListElement>(null);
  const focusAfter = useRef<number | "add" | null>(null);
  useLayoutEffect(() => {
    if (busy) return;
    const target = focusAfter.current;
    focusAfter.current = null;
    if (target === "add") addButton.current?.focus();
    else if (typeof target === "number") {
      const inputs = table.current?.querySelectorAll<HTMLInputElement>("input[data-question-input]");
      const next = inputs?.[Math.min(target, inputs.length - 1)];
      if (next) next.focus(); else addButton.current?.focus();
    }
  }, [items.length, newQuestions.length, busy]);
  const updateNew = (key: string, values: Partial<NewQuestion>) => onNewQuestions?.(newQuestions.map(row => row.key === key ? { ...row, ...values } : row));
  const eligible = questionOwners(people);
  const hidden = people.length - eligible.length;
  const canAdd = editable && !!onNewQuestions && !!onCreateQuestion;
  return (
    <section className={styles.panel} aria-label="待决问题">
      <header className={styles.panelHeading}>
        <h2>待决问题</h2>
        <span>{items.length} 项</span>
        {canAdd && (
          <button
            ref={addButton}
            type="button"
            className={styles.addRow}
            disabled={busy}
            onClick={() => {
              focusAfter.current = items.length + newQuestions.length;
              onNewQuestions?.([...newQuestions, { key: crypto.randomUUID(), question: "", owner_id: "", due_date: "" }]);
            }}
          >
            <Plus size={13} />添加问题
          </button>
        )}
      </header>
      {(items.length > 0 || newQuestions.length > 0) && (
        <ul ref={table} className={styles.questionList} aria-label="待决问题列表">
              {items.map((item, index) => (
                <QuestionRow key={`${item.item_id}:${item.version}`} {...props} item={item} index={index} onRemoved={() => { focusAfter.current = items.length > 1 ? Math.min(index, items.length - 2) : "add"; }} />
              ))}
              {canAdd && newQuestions.map((row, index) => (
                <li key={row.key} className={styles.questionItem} data-draft="true">
                  <span className={styles.questionStatus} data-state="open" aria-hidden="true"/>
                  <div className={styles.questionMain}>
                    <input data-question-input="" className={styles.questionInput} aria-label={`新问题 ${index + 1}`} disabled={busy} value={row.question} placeholder="填写问题" onChange={event => updateNew(row.key, { question: event.target.value })} />
                    <div className={styles.questionFields}>
                      <select aria-label={`新问题负责人 ${index + 1}`} disabled={busy} value={row.owner_id} onChange={event => updateNew(row.key, { owner_id: event.target.value })}>
                        <option value="">选择负责人</option>
                        {eligible.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}
                      </select>
                      <input type="date" aria-label={`新问题期限 ${index + 1}`} required disabled={busy} value={row.due_date} onChange={event => updateNew(row.key, { due_date: event.target.value })} />
                      <span className={styles.cellNote}>待答复</span>
                    </div>
                    <small className={styles.cellNote}>{directQuestions ? "新增问题，保存后登记负责人与期限" : "新增问题，确认后登记负责人与期限"}{hidden > 0 ? `；只列能读此立项书的 ${eligible.length} 人` : ""}</small>
                  </div>
                  <div className={styles.rowTools}>
                    <Button size="icon" variant="ghost" disabled={busy || !row.question.trim() || !row.owner_id || !row.due_date} aria-label={directQuestions ? `保存新增问题 ${index + 1}` : `核对新增问题 ${index + 1}`} title={directQuestions ? "保存新增问题" : "核对新增问题"} onClick={() => onCreateQuestion?.(row)}><Check size={14} /></Button>
                    <Button size="icon" variant="ghost" disabled={busy} aria-label={`移除未保存的新问题 ${index + 1}`} title="移除" onClick={() => { focusAfter.current = items.length + index > 0 ? items.length + index - 1 : "add"; onNewQuestions?.(newQuestions.filter(value => value.key !== row.key)); }}><X size={14} /></Button>
                  </div>
                </li>
              ))}
        </ul>
      )}
      {editable && (items.length > 0 || newQuestions.length > 0) && (
        <p className={styles.note}>状态与答复随「保存修订」保存；新增问题或改问题、负责人、期限，要另外核对一次责任安排，原记录保留。{hidden > 0 && ` 负责人只列能读此立项书的人，另有 ${hidden} 位品类成员要先共享立项书才能指定。`}</p>
      )}
      {!items.length && !newQuestions.length && (
        <p className={styles.empty}>{canAdd ? "要问客户或专家的事记在这里，带负责人和期限。" : "还没有待决问题。"}</p>
      )}
    </section>
  );
}

export function ProposalItemTable(props: Props) {
  return props.kind === "option" ? <OptionComparison {...props} /> : <QuestionTable {...props} />;
}
