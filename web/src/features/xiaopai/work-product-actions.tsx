"use client";

import { FileText, Table as TableIcon } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { latestWorkProduct, type WorkProduct, type WorkProductRun } from "@/features/xiaopai/lib/work-products";

export function WorkProductActions({ run, items, busy, onOpen }: {
  run: WorkProductRun;
  items: WorkProduct[];
  busy: boolean;
  onOpen: (product: WorkProduct) => void;
}) {
  if (run.reverted) return null;
  const document = latestWorkProduct(items, run.run_id, "document");
  const table = latestWorkProduct(items, run.run_id, "table");
  if (!document && !table) return null;
  return <div className="flex flex-wrap gap-2" aria-label="打开回复成果">
    {document && <Button size="sm" variant="ghost" disabled={busy} onClick={() => onOpen(document)}><FileText size={14} aria-hidden="true" />{document.title}</Button>}
    {table && <Button size="sm" variant="ghost" disabled={busy} onClick={() => onOpen(table)}><TableIcon size={14} aria-hidden="true" />{table.title}</Button>}
  </div>;
}
