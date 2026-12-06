"use client";

import type { DragEvent, ReactNode, RefObject } from "react";
import { ArrowUp, Square, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import styles from "./pai-conversation.module.css";

function autoSizeTextarea(el: HTMLTextAreaElement | null) {
  if (!el || typeof window === "undefined") return;
  if (el.dataset.lastSizedValue === el.value) return;
  el.dataset.lastSizedValue = el.value;
  el.style.height = "auto";
  el.style.height = `${Math.min(160, Math.max(48, el.scrollHeight))}px`;
}

function bindComposerBox(box: HTMLDivElement | null) {
  if (!box || typeof document === "undefined") return;
  const dismissOutside = (event: PointerEvent) => {
    if (!(event.target instanceof Node) || box.contains(event.target)) return;
    box.querySelectorAll<HTMLDetailsElement>("details[open]").forEach(el => { el.open = false; });
  };
  document.addEventListener("pointerdown", dismissOutside);
  return () => document.removeEventListener("pointerdown", dismissOutside);
}

export function PaiComposer({
  value,
  onChange,
  onSubmit,
  onStop,
  awaitingUser = false,
  sendWhileRunning = false,
  disabled = false,
  busy = false,
  inputDisabled = false,
  sendDisabled = false,
  maxLength = 8000,
  placeholder = "发消息给小Pai…",
  hint,
  tools,
  recovery,
  inputRef,
  background,
  attachments,
  onFileDrop,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop?: () => void;
  /** The run is paused for the person, not generating: the control ends the task instead of stopping a reply. */
  awaitingUser?: boolean;
  /** P180: the run takes messages while it works; typed text turns the primary control into send while keeping stop reachable. */
  sendWhileRunning?: boolean;
  disabled?: boolean;
  busy?: boolean;
  inputDisabled?: boolean;
  sendDisabled?: boolean;
  maxLength?: number;
  placeholder?: string;
  hint?: string;
  tools?: ReactNode;
  recovery?: ReactNode;
  inputRef?: RefObject<HTMLTextAreaElement | null>;
  background?: ReactNode;
  /** Chips for what this turn carries, shown inside the box above the text (B14). */
  attachments?: ReactNode;
  /** F12: a file dropped on the box goes to the upload path; it is never sent directly. */
  onFileDrop?: (file: File) => void;
}) {
  const locked = disabled || busy;
  const files = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes("Files");
  const mark = (event: DragEvent<HTMLDivElement>, on: boolean) => { if (on) event.currentTarget.dataset.dragging = "true"; else delete event.currentTarget.dataset.dragging; };
  const bindRef = (el: HTMLTextAreaElement | null) => {
    if (inputRef) inputRef.current = el;
    autoSizeTextarea(el);
  };
  return <>
    {recovery}
    {background}
    <form onSubmit={event => { event.preventDefault(); if (!locked && !sendDisabled && value.trim()) onSubmit(); }}>
      <div ref={bindComposerBox} className={styles.composerBox}
        onKeyDown={event => {
          if (event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
            event.currentTarget.querySelectorAll<HTMLDetailsElement>("details[open]").forEach(el => { el.open = false; });
          }
        }}
        onDragOver={onFileDrop && !locked ? event => { if (!files(event)) return; event.preventDefault(); mark(event, true); } : undefined}
        onDragLeave={onFileDrop ? event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) mark(event, false); } : undefined}
        onDrop={onFileDrop && !locked ? event => { if (!files(event)) return; event.preventDefault(); mark(event, false); const [file] = Array.from(event.dataTransfer.files); if (file) onFileDrop(file); } : undefined}>
        {onFileDrop && <div className={styles.dropHint} aria-hidden="true">松开即放到上传区，确认后随本条发送</div>}
        {attachments}
        <div className={styles.inputRow}>
          <textarea ref={bindRef} aria-label="发消息给小Pai" required minLength={1} maxLength={maxLength} rows={2}
            value={value} disabled={locked || inputDisabled} placeholder={placeholder}
            onChange={event => { autoSizeTextarea(event.currentTarget); onChange(event.target.value); }}
            onPaste={onFileDrop && !locked ? event => {
              const items = Array.from(event.clipboardData?.items ?? []);
              const fileItem = items.find(item => item.kind === "file");
              const pasted = fileItem?.getAsFile() ?? event.clipboardData?.files?.[0];
              if (pasted) {
                event.preventDefault();
                onFileDrop(pasted);
              }
            } : undefined}
            onKeyDown={event => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
                event.preventDefault();
                if (!locked && !sendDisabled && value.trim()) event.currentTarget.form?.requestSubmit();
              }
            }} />
          <div className={styles.composerActions}>
            {onStop && !(sendWhileRunning && !awaitingUser && value.trim()) ? awaitingUser
              ? <Button type="button" variant="outline" className={`${styles.send} ${styles.end}`} aria-label="结束本次任务" title="结束本次任务（不再等待你的答复）" disabled={disabled || busy} onClick={onStop}><X size={14} aria-hidden="true"/></Button>
              : <Button type="button" className={`${styles.send} ${styles.stop}`} aria-label="停止回复" title="停止回复" disabled={disabled || busy} onClick={onStop}><Square size={12} weight="fill" aria-hidden="true"/></Button>
              : <Button className={styles.send} aria-label="发送消息" title="发送消息" disabled={locked || sendDisabled || !value.trim()}><ArrowUp size={17} aria-hidden="true"/></Button>}
          </div>
        </div>
        {tools && <div className={styles.composerTools}>{tools}{onStop && sendWhileRunning && !awaitingUser && value.trim() && <Button type="button" size="sm" variant="ghost" className={styles.inlineStop} aria-label="停止当前回复" title="停止当前回复" disabled={disabled || busy} onClick={onStop}><Square size={11} weight="fill" aria-hidden="true"/>停止</Button>}</div>}
      </div>
      <div className={styles.composerFooter}>{hint ?? "Enter 发送 · Shift Enter 换行"}</div>
    </form>
  </>;
}
