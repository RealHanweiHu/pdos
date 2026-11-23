"use client";

import { useRef, type ReactNode } from "react";
import { DotsThree } from "@phosphor-icons/react";

/** Secondary page actions behind one "…" button, so headers keep a single visible action. */
export function OverflowMenu({ label = "更多操作", children }: { label?: string; children: ReactNode }) {
  const menu = useRef<HTMLDetailsElement>(null);
  return <details ref={menu} className="workspace-overflow" onKeyDown={event => { if (event.key === "Escape" && menu.current) { menu.current.open = false; menu.current.querySelector("summary")?.focus(); } }} onBlur={event => { if (menu.current && !menu.current.contains(event.relatedTarget as Node | null)) menu.current.open = false; }}>
    <summary aria-label={label} title={label}><DotsThree size={18} weight="bold" aria-hidden="true"/></summary>
    <div role="menu" onClick={() => { if (menu.current) menu.current.open = false; }}>{children}</div>
  </details>;
}
