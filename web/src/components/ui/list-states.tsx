import type { ReactNode } from "react";

/**
 * Placeholder rows while a list is being read. The label stays in the markup
 * (visually hidden) so assistive tech and tests still read "正在读取…".
 * It fades in after a short delay so fast reads never flash.
 */
export function ListSkeleton({ label, rows = 4, heading = false }: { label: string; rows?: number; heading?: boolean }) {
  return (
    <div className="workspace-skeleton" role="status" aria-live="polite">
      <span className="sr-only">{label}</span>
      {heading && <div className="workspace-skeleton-heading" aria-hidden="true"><i /><i /></div>}
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="workspace-skeleton-row" aria-hidden="true"><i /><i /><i /></div>
      ))}
    </div>
  );
}

/** One empty state for lists: what is missing, what fills it, and the action that does (when the reader has one). */
export function EmptyState({ icon, title, hint, action, compact = false }: { icon?: ReactNode; title: string; hint?: ReactNode; action?: ReactNode; compact?: boolean }) {
  return (
    <div className="workspace-empty-state" data-compact={compact || undefined}>
      {icon && <span className="workspace-empty-state-icon" aria-hidden="true">{icon}</span>}
      <p className="workspace-empty-state-title">{title}</p>
      {hint && <p className="workspace-empty-state-hint">{hint}</p>}
      {action && <div className="workspace-empty-state-action">{action}</div>}
    </div>
  );
}
