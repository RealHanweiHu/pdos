"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import styles from "./task-view.module.css";

/** Focusable entries of a menu panel, in order; arrow keys move between them. */
export const menuItems = (root: HTMLElement | null) =>
  Array.from(root?.querySelectorAll<HTMLElement>("[data-menu-item]") ?? []).filter(node => !node.hasAttribute("disabled") && node.offsetParent !== null);

export function focusFirst(root: HTMLElement | null) {
  const target = root?.querySelector<HTMLElement>("[data-autofocus]") ?? menuItems(root)[0];
  target?.focus();
}

type Props = {
  /** Trigger content. */
  label: ReactNode;
  /** Accessible name of the trigger when its visible text is not enough. */
  triggerLabel?: string;
  triggerClassName?: string;
  /** Marks the trigger as carrying a non-default setting. */
  active?: boolean;
  panelLabel: string;
  role?: "menu" | "dialog";
  align?: "start" | "end";
  panelClassName?: string;
  children: (close: (restoreFocus?: boolean) => void) => ReactNode;
};

/**
 * A small popover anchored under its trigger: Escape closes and returns focus, a click outside or
 * tabbing away closes, arrow keys walk the `[data-menu-item]` entries, and the panel is nudged to
 * stay inside the viewport on narrow screens.
 */
export function ToolbarMenu({ label, triggerLabel, triggerClassName, active, panelLabel, role = "menu", align = "start", panelClassName, children }: Props) {
  // `restore` asks for focus to go back to the trigger once the panel has closed.
  const [{ open, restore }, setMenu] = useState({ open: false, restore: false });
  const wrapper = useRef<HTMLSpanElement>(null), trigger = useRef<HTMLButtonElement>(null), panel = useRef<HTMLDivElement>(null), id = useId();
  const close = useCallback((restoreFocus = true) => setMenu({ open: false, restore: restoreFocus }), []);
  useEffect(() => { if (!open && restore) trigger.current?.focus(); }, [open, restore]);

  useLayoutEffect(() => {
    if (!open || !panel.current || !wrapper.current) return;
    // Measured from the anchor and the panel's layout width, not its rect: the opening scale would skew that.
    const anchor = wrapper.current.getBoundingClientRect(), size = panel.current.offsetWidth, edge = 8, width = document.documentElement.clientWidth;
    const left = align === "end" ? anchor.right - size : anchor.left, right = left + size;
    let next = 0;
    if (right > width - edge) next = width - edge - right;
    if (left + next < edge) next = edge - left;
    // Written straight to the element: the nudge is measured layout, not render state.
    panel.current.style.translate = next ? `${next}px 0` : "";
    focusFirst(panel.current);
  }, [open, align]);

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => { if (!wrapper.current?.contains(event.target as Node)) close(false); };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open, close]);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(true); return; }
    const typing = event.target instanceof HTMLInputElement;
    const forward = event.key === "ArrowDown" || (!typing && event.key === "ArrowRight" && !(event.target as HTMLElement).hasAttribute("aria-haspopup"));
    const backward = event.key === "ArrowUp" || (!typing && event.key === "ArrowLeft");
    if (!forward && !backward && event.key !== "Home" && event.key !== "End") return;
    if (typing && (event.key === "Home" || event.key === "End")) return;
    const items = menuItems(panel.current);
    if (!items.length) return;
    event.preventDefault();
    const index = items.indexOf(document.activeElement as HTMLElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : forward ? (index + 1) % items.length : (index <= 0 ? items.length - 1 : index - 1);
    items[next].focus();
  }

  return <span className={styles.menu} ref={wrapper} onBlur={event => { if (open && !wrapper.current?.contains(event.relatedTarget as Node | null) && event.relatedTarget) close(false); }}>
    <button type="button" ref={trigger} className={`${styles.trigger} ${triggerClassName ?? ""}`} aria-haspopup={role === "menu" ? "menu" : "dialog"} aria-expanded={open} aria-controls={open ? id : undefined} aria-label={triggerLabel} data-active={active || undefined} onClick={() => setMenu(value => ({ open: !value.open, restore: false }))}
      onKeyDown={event => { if (!open && event.key === "ArrowDown") { event.preventDefault(); setMenu({ open: true, restore: false }); } }}>{label}</button>
    {open && <div id={id} ref={panel} role={role} aria-label={panelLabel} className={`${styles.panel} ${panelClassName ?? ""}`} data-align={align} onKeyDown={onKeyDown}>{children(close)}</div>}
  </span>;
}
