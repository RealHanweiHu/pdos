"use client";

import { useCallback, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowsInSimple, ArrowsOutSimple, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import type { PaiConversation } from "@/features/xiaopai/lib/pai-session-presentation";
import type { MaterialContext } from "../categories/category-material-editor";
import type { CreatedCategory } from "@/features/categories/create/contracts";
import styles from "./pai-conversation.module.css";

const panelLoading = () => <div className="p-4"><ListSkeleton label="正在载入对话…" rows={4}/></div>;
const Xiaopai = dynamic(() => import("@/features/xiaopai/xiaopai").then(m => m.Xiaopai), { loading: panelLoading });
const PersonalXiaopai = dynamic(() => import("@/features/categories/create/personal-xiaopai").then(m => m.PersonalXiaopai), { loading: panelLoading });

export type PaiSource = { id: string; title: string; revision: number; status: string };
export type PaiContext = { categoryId: string; categoryName?: string; productId: string; projectId?: string; projectName?: string; sources: PaiSource[]; material?: MaterialContext; promptRevision?: number };

type SelectedConversation = {
  principalId: string;
  runId: string;
  categoryId: string;
  categoryName?: string;
  productId?: string;
  projectId?: string;
  projectName?: string;
  proposalId?: string;
};

/** P249: 统一连续对话入口——侧栏与全屏共用一份全量会话历史，后台静默代入当前页面上下文，不向用户拆分聊天类型或暴露品类权限选单。 */
export function PaiRail({ open, onClose, onExpandWorkspace, categoryName, paiContext, pageContext, focusRun, session, onCreated, categoryGuide, standalone = false }: {
  standalone?: boolean;
  categoryGuide?: boolean;
  open: boolean; onClose: () => void;
  onExpandWorkspace?: () => void;
  categoryName: string;
  paiContext: PaiContext | null;
  /** Current page's readable project/category context, silently carried as default background without splitting chat types. */
  pageContext?: PaiContext | null;
  focusRun: { runId: string; categoryId: string } | null;
  session: { name: string; principal_id: string };
  onCreated: (category: CreatedCategory) => void;
}) {
  const [compose, setCompose] = useState<{ scope: string; open: boolean }>({ scope: "", open: false });
  const [expanded, setExpanded] = useState(false);
  const [pickedConversation, setPickedConversation] = useState<SelectedConversation | null>(null);
  const [dismissedPageKey, setDismissedPageKey] = useState<string>("");

  const explicitCategoryId = focusRun?.categoryId ?? paiContext?.categoryId ?? "";
  const pageKey = `${session.principal_id}:${pageContext?.categoryId ?? ""}:${pageContext?.projectId ?? ""}`;
  const autoPageContext = !explicitCategoryId && !focusRun && !categoryGuide && pageContext?.categoryId && dismissedPageKey !== pageKey ? pageContext : null;
  const activePick = pickedConversation?.principalId === session.principal_id ? pickedConversation : null;

  const effectiveCategoryId = activePick ? activePick.categoryId : explicitCategoryId || autoPageContext?.categoryId || "";
  const effectiveCategoryName = activePick
    ? (activePick.categoryName || "")
    : (paiContext?.categoryName || autoPageContext?.categoryName || categoryName || "");
  const inContext = activePick
    ? (activePick.categoryId ? {
        categoryId: activePick.categoryId,
        categoryName: activePick.categoryName,
        productId: activePick.productId ?? "",
        projectId: activePick.projectId,
        projectName: activePick.projectName,
        sources: [] as PaiSource[],
      } : null)
    : (paiContext?.categoryId === effectiveCategoryId ? paiContext : autoPageContext);
  const focusRunId = activePick ? activePick.runId : (focusRun && focusRun.categoryId === effectiveCategoryId ? focusRun.runId : undefined);
  const transport = useMemo(() => effectiveCategoryId ? categoryTransport(effectiveCategoryId, browserApi) : null, [effectiveCategoryId]);
  const scope = `${effectiveCategoryId}:${inContext?.projectId ?? ""}:${focusRunId ?? ""}`;
  const composeOpen = compose.scope === scope && compose.open;

  const handleSelectConversation = useCallback((item: PaiConversation) => {
    setPickedConversation({
      principalId: session.principal_id,
      runId: item.latest_run.run_id,
      categoryId: item.scope.category_id ?? "",
      categoryName: item.context_label ?? "",
      productId: item.scope.product_id ?? "",
      projectId: item.scope.project_id ?? undefined,
      projectName: item.scope.project_id ? (item.context_label ?? undefined) : undefined,
      proposalId: item.scope.proposal_id ?? undefined,
    });
  }, [session.principal_id]);

  const handleClearAutoContext = useCallback(() => {
    setPickedConversation(null);
    setDismissedPageKey(pageKey);
  }, [pageKey]);

  const autoContextHint = autoPageContext && !activePick ? (
    <button type="button" className={styles.autoContextClear} title="不再限定当前页面，改回全局上下文" aria-label="清除当前页面上下文" onClick={handleClearAutoContext}>
      <X size={11} aria-hidden="true" />
    </button>
  ) : undefined;

  const headerActions = standalone ? null : <>
    <Button size="sm" variant="ghost" className={styles.toolbarButton} aria-label={expanded ? "缩回小Pai 工作栏" : "展开小Pai 对话工作区"} title={expanded ? "缩回小Pai 工作栏" : "展开小Pai 对话工作区"} aria-pressed={expanded} onClick={() => { if (onExpandWorkspace) onExpandWorkspace(); else setExpanded(value => !value); }}>{expanded ? <ArrowsInSimple size={16}/> : <ArrowsOutSimple size={16}/>}</Button>
    <Button size="sm" variant="ghost" className={styles.toolbarButton} aria-label="关闭小Pai 工作栏" title="关闭小Pai（Esc）" onClick={onClose}><X size={16}/></Button>
  </>;

  return <aside className={`workspace-pai-rail ${styles.rail}${expanded ? ` ${styles.expanded}` : ""}${standalone ? ` ${styles.standalone}` : ""}`} aria-label={expanded ? "小Pai 对话工作区" : "小Pai 工作栏"} hidden={!open}>
    <div className={`workspace-pai-rail-body ${styles.railBody}`}>
      {transport
        ? <Xiaopai fullPage={standalone || expanded} unifiedHistory onSelectConversation={handleSelectConversation} contextControl={autoContextHint} headerActions={headerActions} key={`rail:${session.principal_id}:${effectiveCategoryId}:${inContext?.projectId ?? ""}:${focusRunId ?? ""}:${inContext && "promptRevision" in inContext ? inContext.promptRevision ?? 0 : 0}`} api={transport} categoryId={effectiveCategoryId} categoryName={effectiveCategoryName} principalId={session.principal_id} productId={inContext?.productId ?? ""} projectId={inContext?.projectId} projectName={inContext?.projectName} proposalId={activePick?.proposalId} sources={inContext?.sources ?? []} materialContext={inContext && "material" in inContext ? inContext.material : undefined} composeOpen={composeOpen} onComposeChange={next => setCompose({ scope, open: next })} initialRunId={focusRunId} onBackground={onClose} />
        : <PersonalXiaopai categoryGuide={!activePick && categoryGuide} fullPage={standalone || expanded} unifiedHistory onSelectConversation={handleSelectConversation} headerActions={headerActions} key={`rail-personal:${session.principal_id}:${activePick ? activePick.runId : (focusRun && !focusRun.categoryId ? focusRun.runId : "")}`} principalId={session.principal_id} onCreated={onCreated} initialRunId={activePick ? activePick.runId : (focusRun && !focusRun.categoryId ? focusRun.runId : undefined)} initialPrompt={!activePick && !effectiveCategoryId ? paiContext?.material?.request : undefined} onBackground={onClose} />}
    </div>
  </aside>;
}
