"use client";

import { ChatCircleDots, PencilSimple, X } from "@phosphor-icons/react";
import { useEffect, useRef, useState } from "react";
import styles from "./question-card.module.css";

export type Question = {
  id: string; question: string; why: string; options: { value: string; label: string }[];
  recommended?: { value: string; reason: string } | null; depends_on?: string[]; allow_free_text: boolean;
};
/** Visibility is checked when an unseen interrupt arrives, never on later focus. */
export function panelVisible(panel: HTMLElement | null): boolean {
  if (!panel || !panel.isConnected || panel.ownerDocument.visibilityState !== "visible") return false;
  const view = panel.ownerDocument.defaultView;
  if (!view || panel.closest("[hidden], [aria-hidden='true']")) return false;
  if (typeof panel.checkVisibility === "function" && !panel.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
  const rect = panel.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.right > 0
    && rect.top < view.innerHeight && rect.left < view.innerWidth;
}

export function QuestionCardHeading({ onClose, progress }: { onClose: () => void; progress?: string }) {
  return <div className={styles.heading}><ChatCircleDots size={16} aria-hidden="true"/>提问
    {progress && <small>{progress}</small>}
    <button type="button" className={styles.close} aria-label="稍后回答" onClick={onClose}><X size={16} aria-hidden="true"/></button>
  </div>;
}

export function QuestionCard({ questions, answers, open, disabled, onAnswer, onSubmit, onClose }: {
  questions: Question[]; answers: Record<string, string>; open: boolean; disabled: boolean;
  onAnswer: (id: string, value: string) => void; onSubmit: (values: Record<string, string>) => void; onClose: () => void;
}) {
  const [index, setIndex] = useState(0);
  const [text, setText] = useState("");
  const title = useRef<HTMLHeadingElement>(null);
  const question = questions[index];
  useEffect(() => {
    const heading = title.current;
    if (!open || !heading) return;
    const doc = heading.ownerDocument;
    if (doc.activeElement === doc.body || heading.closest("[aria-label='小Pai工作区']")?.contains(doc.activeElement)) {
      heading.focus({ preventScroll: true });
    }
  }, [open]);
  if (!open || !question) return null;
  const options = question.options.filter(option => !question.allow_free_text || !/^(other|others)$/i.test(option.value));
  function confirm(answer: string) {
    const value = answer.trim();
    if (disabled || !value) return;
    onAnswer(question.id, value);
    if (index + 1 === questions.length) onSubmit({ ...answers, [question.id]: value });
    else {
      setIndex(index + 1);
      setText("");
      title.current?.focus({ preventScroll: true });
    }
  }
  return <div className={styles.dock}>
    <section role="dialog" aria-label={question.question} className={styles.card} onKeyDown={event => {
      if (event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
        event.stopPropagation(); onClose();
      }
    }}>
      <QuestionCardHeading onClose={onClose} progress={questions.length > 1 ? `${index + 1} / ${questions.length}` : undefined}/>
      <h3 ref={title} tabIndex={-1} className={styles.title}>{question.question}</h3>
      <div className={styles.choices}>{options.map((option, i) =>
        <button type="button" key={option.value} className={styles.choice} disabled={disabled} onClick={() => confirm(option.value)}>
          <span className={styles.number} aria-hidden="true">{i + 1}</span><span>{option.label}</span>
          {option.value === question.recommended?.value && <small>推荐</small>}
        </button>)}</div>
      {(question.why || question.recommended?.reason || !!question.depends_on?.length) && <details key={question.id} className={styles.reason}>
        <summary>{question.recommended?.reason ? "推荐理由" : "提问原因"}</summary>
        {question.why && <p>{question.why}</p>}{question.recommended?.reason && <p>{question.recommended.reason}</p>}
        {!!question.depends_on?.length && <p>相关问题：{question.depends_on.map(id => questions.find(q => q.id === id)?.question ?? id).join("、")}</p>}
      </details>}
      {question.allow_free_text && <label className={styles.custom}><PencilSimple size={17} aria-hidden="true"/>
        <input type="text" aria-label="直接输入答复" placeholder="都不合适？直接输入你的答复，按回车发送" enterKeyHint="send" value={text} disabled={disabled}
          onChange={event => setText(event.target.value)} onKeyDown={event => {
            if (event.key !== "Enter" || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
            event.preventDefault(); if (!event.repeat) confirm(text);
          }}/></label>}
    </section>
  </div>;
}
