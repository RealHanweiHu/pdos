"use client";

import { useMemo, useState } from "react";
import { ArrowsInSimple, ArrowsOutSimple, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { Xiaopai } from "@/features/xiaopai/xiaopai";
import { PersonalXiaopai } from "@/features/categories/create/personal-xiaopai";
import { ContextPicker, type SelectedPaiContext } from "@/features/xiaopai/context-picker";
import type { MaterialContext } from "../categories/category-material-editor";
import type { CreatedCategory } from "@/features/categories/create/contracts";
import styles from "./pai-conversation.module.css";

export type PaiSource = { id: string; title: string; revision: number; status: string };
export type PaiContext = { categoryId: string; categoryName?: string; productId: string; projectId?: string; projectName?: string; sources: PaiSource[]; material?: MaterialContext; promptRevision?: number };

/** 全局入口是个人对话；只有用户选择的对象或历史运行提供业务范围。 */
export function PaiRail({ open, onClose, onExpandWorkspace, categoryName, paiContext, focusRun, session, onCreated, categoryGuide, standalone = false }: {
  standalone?: boolean;
  categoryGuide?: boolean;
  open: boolean; onClose: () => void;
  onExpandWorkspace?: () => void;
  categoryName: string;
  paiContext: PaiContext | null;
  focusRun: { runId: string; categoryId: string } | null;
  session: { name: string; principal_id: string };
  onCreated: (category: CreatedCategory) => void;
}) {
  const [compose, setCompose] = useState<{ scope: string; open: boolean }>({ scope: "", open: false });
  const [expanded, setExpanded] = useState(false);
  const categoryId = focusRun?.categoryId ?? paiContext?.categoryId ?? "";
  const pageScope = `${session.principal_id}:${categoryId}:${paiContext?.projectId ?? ""}:${focusRun?.runId ?? ""}`;
  const [selection, setSelection] = useState<{ pageScope: string; value: SelectedPaiContext | null } | null>(null);
  const chosen = selection?.pageScope === pageScope ? selection.value : undefined;
  const selectedCategoryId = chosen === undefined ? categoryId : chosen?.categoryId ?? "";
  const selectedCategoryName = chosen === undefined ? paiContext?.categoryName || categoryName : chosen?.categoryName ?? "";
  const transport = useMemo(() => selectedCategoryId ? categoryTransport(selectedCategoryId, browserApi) : null, [selectedCategoryId]);
  const inContext = chosen === undefined ? paiContext?.categoryId === categoryId ? paiContext : null : chosen ? { ...chosen, sources: [] } : null;
  const focusRunId = chosen === undefined && focusRun && focusRun.categoryId === categoryId ? focusRun.runId : undefined;
  const scope = `${selectedCategoryId}:${inContext?.projectId ?? ""}:${focusRunId ?? ""}`;
  const composeOpen = compose.scope === scope && compose.open;

  const contextControl = <ContextPicker key={pageScope} linked={!!selectedCategoryId} projectId={inContext?.projectId} onChange={value => setSelection({ pageScope, value })}/>;
  const headerActions = standalone ? null : <><Button size="icon" variant="ghost" aria-label={expanded ? "缩回小Pai 工作栏" : "展开小Pai 对话工作区"} aria-pressed={expanded} onClick={() => { if (onExpandWorkspace) onExpandWorkspace(); else setExpanded(value => !value); }}>{expanded ? <ArrowsInSimple/> : <ArrowsOutSimple/>}</Button><Button size="icon" variant="ghost" aria-label="关闭小Pai 工作栏" onClick={onClose}><X/></Button></>;
  return <aside className={`workspace-pai-rail ${styles.rail}${expanded ? ` ${styles.expanded}` : ""}${standalone ? ` ${styles.standalone}` : ""}`} aria-label={expanded ? "小Pai 对话工作区" : "小Pai 工作栏"} hidden={!open}>
    <div className={`workspace-pai-rail-body ${styles.railBody}`}>
      {transport
        ? <Xiaopai fullPage={standalone || expanded} contextControl={contextControl} headerActions={headerActions} key={`rail:${session.principal_id}:${selectedCategoryId}:${inContext?.projectId ?? ""}:${focusRunId ?? ""}:${inContext && "promptRevision" in inContext ? inContext.promptRevision ?? 0 : 0}`} api={transport} categoryId={selectedCategoryId} categoryName={selectedCategoryName} principalId={session.principal_id} productId={inContext?.productId ?? ""} projectId={inContext?.projectId} projectName={inContext?.projectName} sources={inContext?.sources ?? []} materialContext={inContext && "material" in inContext ? inContext.material : undefined} composeOpen={composeOpen} onComposeChange={next => setCompose({ scope, open: next })} initialRunId={focusRunId} onBackground={onClose} />
        : <PersonalXiaopai categoryGuide={chosen === undefined && categoryGuide} fullPage={standalone || expanded} contextControl={contextControl} headerActions={headerActions} key={`rail-personal:${session.principal_id}:${chosen === undefined && focusRun && !focusRun.categoryId ? focusRun.runId : ""}`} principalId={session.principal_id} onCreated={onCreated} initialRunId={chosen === undefined && focusRun && !focusRun.categoryId ? focusRun.runId : undefined} initialPrompt={chosen === undefined && !selectedCategoryId ? paiContext?.material?.request : undefined} onBackground={onClose} />}
    </div>
  </aside>;
}
