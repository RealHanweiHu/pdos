"use client";

import { formatMoment } from "@/lib/format-time";
import Link from "next/link";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useRef, useState } from "react";
import { Dialog } from "radix-ui";
import { ArrowLeft, ArrowUpRight, ArrowClockwise, Sparkle, CheckCircle, WarningCircle, PencilSimple, Plus, FileText } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { Person } from "@/components/ui/list-rows";
import { ProposalViews } from "@/features/categories/preproject/proposal-views";
import type { MaterialContext } from "@/features/categories/category-material-editor";
import { ScopeNotesSection } from "@/features/scope-notes/scope-notes-section";
import { ProposalItemTable, type NewQuestion } from "./proposal-item-table";
import { DispositionBatch, TargetPricePicker, type TargetPriceChoice } from "./g0-disposition-batch";
import { proposalDraftPatches } from "@/lib/proposal-spec-editor";
import type { ProposalPatch, ProposalRowDraft, ProposalDrafts } from "@/lib/proposal-spec-editor";
import styles from "./proposal-document.module.css";
import type { G0Decision } from "@/features/categories/lib/proposal-handoff";
import type { ProposalShareReceipt } from "@/features/categories/preproject/proposal-share";
import { AddCommercialGoals, CommercialSummary, EditCommercialGoals, IsoDateInput } from "../proposals/commercial-goals";
import { framing, type Economics } from "@/lib/proposal-brief";
import { ProposalBrief } from "./proposal-brief";
import { isProposalViewResponse, matchesProposalDocument } from "@/features/categories/preproject/proposal-view-contracts";
import type { ProposalViewDocument, ProposalViewName, ProposalViewResponse } from "@/features/categories/preproject/proposal-view-contracts";

// Keep heavy non-default tabs, drawers, and the Xiaopai assistant (~350 KiB) out of the initial proposal chunk.
const ProposalPai = dynamic(() => import("@/features/categories/preproject/proposal-pai").then(m => m.ProposalPai));
const ProposalShare = dynamic(() => import("@/features/categories/preproject/proposal-share").then(m => m.ProposalShare));
const ProposalHandoff = dynamic(() => import("@/features/categories/preproject/proposal-handoff").then(m => m.ProposalHandoff));
const ProposalSourceInspector = dynamic(() => import("@/features/categories/preproject/proposal-source-inspector").then(m => m.ProposalSourceInspector));
const ProposalVoices = dynamic(() => import("@/features/categories/preproject/proposal-voices").then(m => m.ProposalVoices));
const ProposalSpecEditor = dynamic(() => import("./proposal-spec-editor").then(m => m.ProposalSpecEditor));

type Item = { item_id: string; version: number; kind: string; content: Record<string, unknown>; source_refs: unknown[]; origin: string };
type Person = { id: string; name: string; reviewer_eligible: boolean; solo_self_review?: boolean; can_write: boolean; can_read_proposal?: boolean };
type Disposition = { subject_type: string; subject_id: string; title: string; suggested?: { kind: string; owner_id: string | null; due_date: string } };
type Proposal = {
  id: string; title: string; brief: string; owner_id: string; revision: number; status: string;
  visibility: string; private_source_count: number; items: Item[];
  document_identity: ProposalViewDocument;
  display_document: { title: string; brief: string; items: Item[]; entry_kind: "customer_request" | "new_product" | "derivative"; target_kind: "new_product" | "new_variant"; baseline_product_id?: string | null; baseline_definition_revision?: number | null };
  maturity: { missing_submission_inputs?: string[]; spec_count: number; option_count: number; required_dispositions: Disposition[]; target_price_choices?: TargetPriceChoice[]; freeze_blockers: Item[] };
  economics: Economics;
  submission: { id: string; reviewer_id: string; can_decide?: boolean; missing_inputs_reason?: string | null; no_alternative_reason?: string | null; frozen_document: { items: Item[] } | null } | null;
  decision: G0Decision | null;
};
type Command = { command_id: string; idempotency_key: string; category_id: string; product_id: null; operation: string; expected_revision: number; source_read_set: unknown[]; payload: Record<string, unknown> };
type Prepared = { command: Command; review: { effect?: string; on_behalf_of?: string; target_kind?: string; identity_name?: string; variant_kind?: string; dispositions?: { note: string; audience_added: boolean }[]; project_owner_audience_added?: boolean; project_team?: { id: string; name: string }[] } };
type Assignment = { kind: string; owner_id: string; due_date: string };

const statuses: Record<string, string> = { draft: "草稿", returned: "退回修改", in_review: "评审中", approved: "已立项", rejected: "不立项", withdrawn: "已撤回" };
const decisionNames: Record<string, string> = { approved: "批准立项", returned: "退回修改", rejected: "不立项" };
const sourceTypeNames: Record<string, string> = { artifact: "原文材料", original: "原件", snapshot: "网页快照", knowledge: "品类资料", claim: "事实陈述", human: "本人说明", definition: "产品定义", parameter: "参数字典" };
const entryNames: Record<string, string> = { customer_request: "客户需求", new_product: "自主新品", derivative: "派生迭代" };

const variantNames: Record<string, string> = { customer: "客户变体", region: "地区变体", configuration: "配置变体" };
/* Five views (2026-11-24): options, questions and risks read on 立项书; 规格 / 功能 switch inside 对标;
   named trade-off notes sit with the G0 decision under 证据与决定. */
const documentTabs = [
  { id: "narrative", label: "正文" }, { id: "benchmark", label: "对标" }, { id: "voice", label: "用户声音" },
  { id: "maturity", label: "成熟度" }, { id: "evidence", label: "证据与决定" },
] as const;
type DocumentTab = typeof documentTabs[number]["id"];
const sectionNames: Record<string, string> = { worth_it: "为什么值得做", target_customer_market_channel: "目标用户、市场与渠道", features_in_out: "做成什么样", certification_regions: "认证地区", launch_window: "上市窗口" };
const itemNames: Record<string, string> = { option: "方案对比", question: "待决问题", risk: "风险", assumption: "待验证假设", difference: "派生差异", commercial_target: "商业目标", decision_note: "取舍记录" };
const readableSources = (item: Item) => item.source_refs.filter((source): source is Record<string, unknown> => source !== null && typeof source === "object" && !Array.isArray(source));
/** P256: 为什么值得做 / 做成什么样 read as 为什么接这单 / 客户要什么 for a customer order, and so on. */
const sectionLabel = (key: string, kind: unknown) => key === "worth_it" ? framing(kind).worthIt : key === "features_in_out" ? framing(kind).features : sectionNames[key];
const isWorthIt = (item: Pick<Item, "kind" | "content">) => item.kind === "section" && item.content.key === "worth_it";


async function api<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/v1/${path}`, {
    method: body === undefined ? "GET" : "POST", cache: "no-store", signal,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await response.json();
  if (!response.ok) throw Object.assign(new Error(value.message ?? "暂未取得当前结果，请重试原操作。"), { status: response.status });
  return value;
}

/** Edits one narrative item in place, the way a description is edited: the text becomes the editor. */
function ItemEditor({ item: currentItem, save, busy, drafts = {}, onDraft, onClose }: ProposalDrafts & { item: Item; save: (item: Item, content: Record<string, unknown>) => Promise<boolean>; busy: boolean; onClose: () => void }) {
  const entry = drafts[currentItem.item_id], item = entry?.item ?? currentItem;
  const field = item.kind === "section" ? "text" : "name";
  const text = entry?.values.text ?? String(item.content[field] ?? "");
  const stale = item.version !== currentItem.version;
  return <form onSubmit={async event => { event.preventDefault(); if (await save(item, { ...item.content, [field]: text })) { onDraft?.(item.item_id, null); onClose(); } }} className={styles.itemEditor}>
    <label><span className="sr-only">{isWorthIt(item) ? sectionNames.worth_it : item.kind === "section" ? "叙述" : "方案名称"}</span><textarea autoFocus disabled={busy} required rows={Math.min(14, Math.max(4, Math.ceil(text.length / 48)))} value={text} onChange={event => onDraft?.(item.item_id, { item, values: { text: event.target.value } })} /></label>
    {stale && <p className={styles.editorNote}>版本已更新，草稿已保留；取消后重新编辑。</p>}
    <div className={styles.editorActions}><Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { onDraft?.(item.item_id, null); onClose(); }}>取消</Button><Button size="sm" disabled={busy || stale}>保存此条</Button></div>
  </form>;
}

export function ProposalDocument(props: { categoryId: string; proposalId: string; embedded?: boolean; onContextChange?: (context: MaterialContext | undefined) => void }) {
  return <ScopedProposalDocument key={`${props.categoryId}:${props.proposalId}`} {...props} />;
}

function ScopedProposalDocument({ categoryId, proposalId, embedded = false, onContextChange }: { categoryId: string; proposalId: string; embedded?: boolean; onContextChange?: (context: MaterialContext | undefined) => void }) {
  const root = `categories/${categoryId}`;
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [documentReady, setDocumentReady] = useState(false);
  const [documentError, setDocumentError] = useState("");
  // D336: a re-read keeps the current document mounted and replaces it only once the read returns.
  const [refreshing, setRefreshing] = useState(false);
  const [readVersion, setReadVersion] = useState(0);
  const [selectedView, setSelectedView] = useState<ProposalViewName>("spec-benchmark");
  const [documentTab, setDocumentTab] = useState<DocumentTab>("narrative");
  const [paiOpen, setPaiOpen] = useState<boolean | null>(null);
  const [mobileView, setMobileView] = useState<"document" | "pai">("document");
  const [reviewOpen, setReviewOpen] = useState(false);
  const [viewResult, setViewResult] = useState<ProposalViewResponse | null>(null);
  const [viewLoading, setViewLoading] = useState(true);
  const [viewError, setViewError] = useState("");
  const live = useRef(true);
  const initialized = useRef(false);
  const documentRequest = useRef(0);
  const viewRequest = useRef(0);
  const documentController = useRef<AbortController | null>(null);
  const viewController = useRef<AbortController | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [me, setMe] = useState("");
  const [error, setError] = useState("");
  const [shareReceipt, setShareReceipt] = useState<ProposalShareReceipt | null>(null);
  // D985: approving a private proposal makes its model, definition and project private too.
  const [privateAck, setPrivateAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [patchRequest, setPatchRequest] = useState<{ principalId: string; command: Command } | null>(null);
  const patchLock = useRef(false);
  const [saveNotice, setSaveNotice] = useState("");
  const [drafts, setDrafts] = useState<Record<string, ProposalRowDraft>>({});
  const [worthItDraft, setWorthItDraft] = useState("");
  const [newQuestions, setNewQuestions] = useState<NewQuestion[]>([]);
  const [editingItem, setEditingItem] = useState("");
  const [worthOpen, setWorthOpen] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [shareOpen, setShareOpen] = useState(false);
  const creatingQuestion = useRef("");
  const draftPrincipal = useRef("");
  const onDraft = (id: string, value: ProposalRowDraft | null) => setDrafts(old => { const next = { ...old }; if (value) next[id] = value; else delete next[id]; return next; });
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [g0Mode, setG0Mode] = useState<"self" | "peer">("self");
  const [reviewer, setReviewer] = useState("");
  const [missingReason, setMissingReason] = useState("");
  const [alternativeReason, setAlternativeReason] = useState("");
  const [outcome, setOutcome] = useState("approved");
  const [rationale, setRationale] = useState("");
  const [selectedOption, setSelectedOption] = useState("");
  const [projectName, setProjectName] = useState("");
  const [projectOwner, setProjectOwner] = useState("");
  const [forceFullPath, setForceFullPath] = useState(false);
  const [identityName, setIdentityName] = useState("");
  const [variantKind, setVariantKind] = useState("configuration");
  const [dispositions, setDispositions] = useState<Record<string, Assignment>>({});
  const [targetPrice, setTargetPrice] = useState("");
  const reviewTrigger = useRef<HTMLButtonElement>(null);
  const loadDocument = useCallback((settle?: () => void) => {
    if (!live.current) return;
    const request = ++documentRequest.current;
    documentController.current?.abort();
    const controller = new AbortController();
    documentController.current = controller;
    return Promise.all([
        api<Proposal>(`${root}/proposals/${proposalId}`, undefined, controller.signal),
        api<{ items: Person[] }>(`${root}/proposals/${proposalId}/participants`, undefined, controller.signal),
        api<{ principal_id: string }>("session", undefined, controller.signal),
      ]).then(([value, participants, session]) => {
      if (!live.current || controller.signal.aborted || request !== documentRequest.current) return;
      const identity = value.document_identity;
      if (value.id !== proposalId || !identity || identity.proposal_id !== proposalId
        || !Number.isSafeInteger(identity.revision) || identity.revision < 1
        || typeof identity.document_digest !== "string" || !identity.document_digest || !["frozen", "current"].includes(identity.document_mode)
        || (identity.document_mode === "frozen" ? typeof identity.submission_id !== "string" : identity.submission_id !== null)
        || !value.display_document || !Array.isArray(value.display_document.items)
        || typeof value.display_document.title !== "string" || typeof value.display_document.brief !== "string"
        || !["customer_request", "new_product", "derivative"].includes(value.display_document.entry_kind)
        || !["new_product", "new_variant"].includes(value.display_document.target_kind)
        || (value.status === "in_review" && (value.submission?.reviewer_id === session.principal_id || value.submission?.can_decide)
          && (!value.submission.frozen_document || identity.document_mode !== "frozen"))) {
        throw new Error("当前接口未提供可读的立项书文档身份，请重新读取。");
      }
      if (draftPrincipal.current && draftPrincipal.current !== session.principal_id) {
        setDrafts({}); setWorthItDraft(""); setPatchRequest(null);
      }
      draftPrincipal.current = session.principal_id;
      setProposal(value); setPeople(participants.items); setMe(session.principal_id);
      // Saved drafts leave in the same render as the document that now contains them.
      settle?.();
      if (!initialized.current) {
        setProjectName(value.display_document.title); setProjectOwner(value.owner_id); setIdentityName(value.display_document.title);
        initialized.current = true;
      }
      // A frozen identity can remain unchanged after source withdrawal or ACL changes.
      setReadVersion(previous => previous + 1);
      setDocumentReady(true); setRefreshing(false);
    }).catch(failure => {
      if (live.current && !controller.signal.aborted && request === documentRequest.current) {
        controller.abort();
        settle?.(); setRefreshing(false);
        setProposal(null); setPeople([]); setDocumentError((failure as Error).message);
        if ([401, 403, 404].includes((failure as { status?: number }).status ?? 0)) setWorthItDraft("");
        if ([401, 403].includes((failure as { status?: number }).status ?? 0)) { setDrafts({}); setPatchRequest(null); }
        setViewResult(null); setViewLoading(false);
      }
    });
  }, [root, proposalId]);
  const reload = useCallback((settle?: () => void) => {
    if (!live.current) return Promise.resolve();
    // The document stays on screen (D336). View results may quote sources whose access
    // changed, so they are still withdrawn at once and read again for the new identity.
    ++viewRequest.current; viewController.current?.abort();
    setRefreshing(true); setDocumentError("");
    setViewResult(null); setViewLoading(true); setViewError("");
    return loadDocument(settle);
  }, [loadDocument]);
  useEffect(() => {
    live.current = true;
    void loadDocument();
    return () => {
      live.current = false;
      documentController.current?.abort(); viewController.current?.abort();
    };
  }, [loadDocument]);
  useEffect(() => {
    if (!documentReady || !proposal) return;
    const request = ++viewRequest.current;
    const controller = new AbortController();
    viewController.current?.abort(); viewController.current = controller;
    const identity = proposal.document_identity;
    const query = new URLSearchParams({ proposal_id: proposalId });
    void api<unknown>(`${root}/views/${selectedView}?${query}`, undefined, controller.signal).then(value => {
      if (!live.current || controller.signal.aborted || request !== viewRequest.current) return;
      if (!isProposalViewResponse(value) || value.view !== selectedView || !matchesProposalDocument(value, identity)) {
        throw new Error("视图与当前立项书文档不一致，请刷新文档与视图。");
      }
      setViewResult(value);
    }).catch(failure => {
      if (live.current && !controller.signal.aborted && request === viewRequest.current) {
        setViewResult(null); setViewError((failure as Error).message);
      }
    }).finally(() => {
      if (live.current && !controller.signal.aborted && request === viewRequest.current) setViewLoading(false);
    });
    return () => controller.abort();
  }, [documentReady, proposal, readVersion, selectedView, root, proposalId]);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refreshVisible = () => {
      if (document.visibilityState !== "visible" || busy) return;
      clearTimeout(timer);
      timer = setTimeout(() => { void reload(); }, 0);
    };
    window.addEventListener("focus", refreshVisible);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("focus", refreshVisible);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [reload, busy]);
  function changeView(next: ProposalViewName) {
    if (next === selectedView) return;
    ++viewRequest.current; viewController.current?.abort();
    setViewResult(null); setViewError(""); setViewLoading(true); setSelectedView(next);
  }
  function command(operation: string, payload: Record<string, unknown>): Command {
    return { command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation,
      category_id: categoryId, product_id: null, expected_revision: proposal!.revision,
      source_read_set: [], payload };
  }
  async function preview(operation: string, payload: Record<string, unknown>) {
    setBusy(true); setError("");
    try { const value = await api<Prepared>(`${root}/commands/preview`, command(operation, payload)); if (live.current) setPrepared(value); }
    catch (failure) { if (live.current) setError((failure as Error).message); }
    finally { if (live.current) setBusy(false); }
  }
  async function approveDirectly() {
    if (!proposal || !me || busy) return;
    setBusy(true); setError("");
    try {
      const submitCmd = command("proposal.g0.submit", {
        proposal_id: proposalId,
        expected_revision: proposal.revision,
        reviewer_id: me,
        no_alternative_reason: options.length < 2 ? (alternativeReason.trim() || "产品经理自主通过立项") : null,
        ...(missingInputs.length ? { missing_inputs_reason: missingReason.trim() || "产品经理自主通过立项" } : {}),
      });
      const submitReceipt = await api<{
        id: string;
        subject_revision?: number;
        result?: { submission_id?: string };
      }>(`${root}/commands`, submitCmd);
      const submissionId = submitReceipt.result?.submission_id;
      if (!submissionId) throw new Error("未能取得提交记录，请刷新后重试。");
      const nextRevision = submitReceipt.subject_revision ?? proposal.revision + 1;
      const chosenOption = selectedOption || (options.length === 1 ? options[0].item_id : null);
      const decideCmd: Command = {
        command_id: crypto.randomUUID(),
        idempotency_key: crypto.randomUUID(),
        operation: "proposal.g0.decide",
        category_id: categoryId,
        product_id: null,
        expected_revision: nextRevision,
        source_read_set: [],
        payload: {
          proposal_id: proposalId,
          submission_id: submissionId,
          expected_revision: nextRevision,
          outcome: "approved",
          rationale: rationale.trim() || "产品经理自主通过立项",
          selected_option_item_id: chosenOption,
          project: { name: projectName.trim() || proposal.display_document.title, owner_id: projectOwner || proposal.owner_id },
          new_identity: { name: identityName.trim() || proposal.display_document.title, ...(variantTarget ? { variant_kind: variantKind } : {}) },
          ...(forceFullPath ? { force_full_npi_path: true } : {}),
          ...(targetPrice ? { selected_target_price_item_id: targetPrice } : {}),
          dispositions: proposal.maturity.required_dispositions.map(item => ({
            subject_type: item.subject_type,
            subject_id: item.subject_id,
            note: item.title,
            ...assignment(item),
          })),
        },
      };
      const decidePrepared = await api<Prepared>(`${root}/commands/preview`, decideCmd);
      await api(`${root}/commands`, decidePrepared.command);
      if (live.current) {
        setPrepared(null);
        setReviewOpen(false);
        setSaveNotice("已批准立项，已自动创建型号、首版定义与项目。");
        await reload();
      }
    } catch (failure) {
      if (live.current) {
        setError((failure as Error).message);
        await reload();
      }
    } finally {
      if (live.current) setBusy(false);
    }
  }
  const patchKey = `pdos-next:proposal-edit:${me}:${categoryId}:${proposalId}`;
  useEffect(() => {
    if (!me) return;
    try {
      const value = JSON.parse(localStorage.getItem(patchKey) ?? "null");
      if (value?.principalId === me && value.command?.category_id === categoryId && value.command?.operation === "proposal.item.patch" && value.command?.payload?.proposal_id === proposalId && Array.isArray(value.command.payload.ops) && typeof value.command.command_id === "string" && typeof value.command.idempotency_key === "string") {
        void Promise.resolve().then(() => { if (live.current) setPatchRequest(value); });
      }
    } catch { /* No write is attempted until the explicit save can retain its request. */ }
  }, [me, categoryId, proposalId, patchKey]);
  async function savePatch(request: { principalId: string; command: Command }): Promise<boolean> {
    if (patchLock.current || request.principalId !== me || request.command.category_id !== categoryId || request.command.payload.proposal_id !== proposalId) return false;
    patchLock.current = true; setBusy(true); setError(""); setSaveNotice("");
    try {
      localStorage.setItem(patchKey, JSON.stringify(request));
      setPatchRequest(request);
      const receipt = await api<{ id: string; operation: string }>(`${root}/commands`, request.command);
      if (!receipt.id || receipt.operation !== "proposal.item.patch") throw new Error("没能确认是否保存成功，请再试一次，不会重复保存。");
      if (!live.current) return false;
      try { localStorage.removeItem(patchKey); } catch { /* A retained successful command is safe to reconcile with its original idempotency key. */ }
      const savedOps = request.command.payload.ops as ProposalPatch[];
      const savedIds = new Set(savedOps.map(op => op.item_id));
      setPatchRequest(null); setSaveNotice("已保存，可继续与小Pai完善。");
      await reload(() => {
        setDrafts(old => Object.fromEntries(Object.entries(old).filter(([id]) => !savedIds.has(id))));
        if (savedOps.some(op => !op.item_id && isWorthIt(op))) { setWorthItDraft(""); setWorthOpen(false); }
      });
      return true;
    } catch (failure) {
      if (live.current) {
        const status = (failure as { status?: number }).status;
        if (status && status >= 400 && status < 500 && ![408, 429].includes(status)) {
          setPatchRequest(null); try { localStorage.removeItem(patchKey); } catch { /* Same original request remains server-guarded. */ }
        }
        if (status === 401 || status === 403) { setProposal(null); setPeople([]); setDrafts({}); setWorthItDraft(""); setSaveNotice(""); setDocumentReady(false); }
        setError((failure as Error).message);
      }
      return false;
    } finally { patchLock.current = false; if (live.current) setBusy(false); }
  }
  async function mutate(ops: ProposalPatch[]) {
    if (!ops.length || !documentReady || refreshing || !proposal || patchRequest || busy || prepared) return false;
    return savePatch({ principalId: me, command: command("proposal.item.patch", { proposal_id: proposalId, ops }) });
  }
  async function patch(item: Item, content: Record<string, unknown>) {
    return mutate([{ op: "upsert", item_id: item.item_id, base_version: item.version, kind: item.kind, content, source_refs: item.source_refs }]);
  }
  useEffect(() => {
    onContextChange?.(proposal && documentReady ? { kind: "proposal", id: proposalId, title: proposal.display_document.title, version: proposal.revision, draft: { unsaved_items: drafts, document: proposal.display_document } } : undefined);
  }, [proposal, documentReady, drafts, proposalId, onContextChange]);
  const owner = proposal?.owner_id === me;
  /* P251 / D819: each G0 disposition starts from the server's prefill; the project owner fills
     those without an owner of their own, and the reviewer changes only what needs changing. */
  const assignment = (item: Disposition): Assignment => dispositions[item.subject_id] ?? {
    kind: item.suggested?.kind ?? "task",
    owner_id: item.suggested?.owner_id ?? (projectOwner || proposal?.owner_id || ""),
    due_date: item.suggested?.due_date ?? "",
  };
  const targetChoices = proposal?.maturity.target_price_choices ?? [];
  const ownerCanSelfApprove = Boolean(owner && people.some(person => person.id === me && person.reviewer_eligible));
  const editable = documentReady && !patchRequest && people.some(person => person.id === me && person.can_write) && ["draft", "returned"].includes(proposal?.status ?? "");
  const deciding = proposal?.status === "in_review" && (proposal.submission?.can_decide ?? proposal.submission?.reviewer_id === me);
  const missingInputs = proposal?.maturity.missing_submission_inputs ?? [];
  const frozenAvailable = !!proposal?.submission?.frozen_document;
  const docItems = proposal?.display_document.items ?? [];
  const worthItSavingBlocked = busy || refreshing || !!prepared;
  const options = docItems.filter(item => item.kind === "option");
  const variantTarget = proposal?.display_document.target_kind === "new_variant";
  // 立项书 page shows everything except specs, options, questions and named trade-off notes, which have their own places.
  const narrativeItems = docItems.filter(item => !["spec", "option", "question", "decision_note"].includes(item.kind)).sort((a, b) => Number(isWorthIt(b)) - Number(isWorthIt(a)));
  const decisionNotes = docItems.filter(item => item.kind === "decision_note");
  const questionCount = docItems.filter(item => item.kind === "question").length;
  const ownerName = people.find(person => person.id === proposal?.owner_id)?.name;
  const reviewerName = people.find(person => person.id === (proposal?.decision?.decided_by ?? proposal?.submission?.reviewer_id))?.name;
  const kindLabel = proposal ? `${entryNames[proposal.display_document.entry_kind]} · ${variantTarget ? "新变体" : "新型号"}` : "";
  const scopeLabel = proposal?.status === "approved" ? "已立项 · 项目成员可见" : proposal?.visibility !== "private" ? "已共享" : proposal.owner_id === me ? "只有你可见" : "未共享";
  const sourceCount = docItems.reduce((total, item) => total + item.source_refs.length, 0);
  const hasWorthIt = docItems.some(isWorthIt);
  const entryKind = proposal?.display_document.entry_kind;
  const words = framing(entryKind);
  // 证据: group references by source and line, so one original cited by twelve items reads as one document.
  const sourceGroups = (() => {
    const groups = new Map<string, { key: string; label: string; version: string; lead: string; unavailable: boolean; refs: number; identity: Record<string, unknown>[]; lines: Map<string, { key: string; line: number | null; quote: string; items: string[] }> }>();
    for (const item of docItems) {
      const name = item.kind === "section" ? sectionLabel(String(item.content.key), entryKind) ?? "立项书内容" : String(item.content.parameter ?? item.content.name ?? itemNames[item.kind] ?? "立项书条目");
      for (const source of readableSources(item)) {
        const type = String(source.type ?? source.kind ?? "source"), version = String(source.version ?? "?");
        const key = `${type}:${String(source.id ?? "")}:${version}`;
        const group = groups.get(key) ?? { key, label: sourceTypeNames[type] ?? type, version, lead: "", unavailable: false, refs: 0, identity: [source], lines: new Map() };
        groups.set(key, group); group.refs++;
        const line = typeof source.line === "number" ? source.line : null, quote = typeof source.quote === "string" ? source.quote : "";
        if (line === 1 && quote) group.lead = quote;
        if (source.status === "unavailable") group.unavailable = true;
        const lineKey = line === null ? `q:${quote}:${group.lines.size}` : `l:${line}`;
        const row = group.lines.get(lineKey) ?? { key: lineKey, line, quote, items: [] };
        if (!row.items.includes(name)) row.items.push(name);
        group.lines.set(lineKey, row);
      }
    }
    return [...groups.values()].map(group => ({ ...group, lines: [...group.lines.values()].sort((a, b) => (a.line ?? Infinity) - (b.line ?? Infinity)) }));
  })();
  // U16: one wording for the count wherever it shows: how many sources, and how many places cite them.
  const sourceSummary = `${sourceGroups.length} 份来源 · ${sourceGroups.reduce((total, group) => total + group.refs, 0)} 处引用`;
  // What G0 submission still needs; the reason for a single option can also be given in the dialog.
  const readiness = editable && owner ? [
    { key: "worth", label: `写“${words.worthIt}”`, done: hasWorthIt },
    { key: "options", label: options.length >= 2 ? `${options.length} 个方案` : "两个方案，或提交时写明理由", done: options.length >= 2 },
  ] : [];
  const missing = readiness.filter(check => !check.done).length;
  const directSelfApprove = editable && ownerCanSelfApprove && g0Mode === "self";
  const eligibleReviewers = people.filter(person => person.reviewer_eligible);
  const peerReviewers = eligibleReviewers.filter(person => person.id !== me);
  const effectiveSelfOption = selectedOption || (options.length === 1 ? options[0].item_id : "");
  const returnTo = typeof window !== "undefined" && window.location ? encodeURIComponent(`${window.location.pathname}${window.location.search}`) : "";
  const inviteHref = `/?area=settings&settings=accounts${returnTo ? `&returnTo=${returnTo}` : ""}`;
  const g0Prepared = !!prepared && prepared.command.operation.startsWith("proposal.g0.");
  const g0Form = editable && owner ? (directSelfApprove ? "self_approve" : "submit") : deciding && frozenAvailable ? "decide" : owner && proposal?.status === "in_review" && !proposal?.decision ? "reassign" : "";
  const g0Title = g0Form === "self_approve" ? "批准立项" : g0Form === "submit" ? "提交立项评审" : g0Form === "decide" ? "立项评审决定" : g0Form === "reassign" ? "更换评审人" : proposal?.decision ? "立项决定" : "立项评审";
  const openWorthIt = () => { setReviewOpen(false); setDocumentTab("narrative"); setWorthOpen(true); };
  const primaryAction = !proposal ? null : proposal.decision?.project_id
    ? <Button asChild size="sm"><Link href={`/?area=cockpit&category=${categoryId}&project=${proposal.decision.project_id}`}>进入项目<ArrowUpRight size={14}/></Link></Button>
    : <Button ref={reviewTrigger} type="button" size="sm" onClick={() => setReviewOpen(true)}>{deciding ? "作出立项决定" : proposal.status === "in_review" ? "查看评审" : ownerCanSelfApprove ? "批准立项" : "提交评审"}</Button>;
  const changeTab = (tab: DocumentTab) => {
    setDocumentTab(tab);
    if (tab === "maturity") changeView("definition-maturity");
    else if (tab === "benchmark" && !["spec-benchmark", "feature-config"].includes(selectedView)) changeView("spec-benchmark");
  };
  const confirmBody = prepared && <>
      <Dialog.Title className="text-lg font-semibold">{prepared.command.operation === "proposal.g0.decide" ? "确认立项评审决定" : prepared.command.operation === "proposal.question.create" ? (prepared.command.payload.supersedes_item_id ? "确认问题的责任安排" : "确认新增问题") : proposal?.status === "in_review" ? "确认更换评审人" : "确认提交立项评审"}</Dialog.Title><Dialog.Description className="my-4">{prepared.review.effect ?? (prepared.command.operation === "proposal.question.create" ? "确认后登记问题、负责人与期限。" : proposal?.status === "in_review" ? "同一份提交内容改交新的评审人；原评审人的待办随之失效，不能再作决定。" : "提交副本将锁定，评审人获得此立项书读取权限。")}</Dialog.Description>
      {error && <p role="alert" className="mb-4 text-sm text-destructive">{error}</p>}
      {prepared.review.on_behalf_of && <p className="mb-4 text-sm">你将具名代{people.find(person => person.id === prepared.review.on_behalf_of)?.name ?? "指定评审人"}办理本次评审。</p>}
      {prepared.command.operation === "proposal.g0.submit" && <p className="mb-4 text-sm">评审人：{people.find(person => person.id === prepared.command.payload.reviewer_id)?.name}</p>}
      {prepared.command.operation === "proposal.question.create" && <div className="space-y-2 mb-4 text-sm"><p>{String(prepared.command.payload.question)}</p><p>负责人：{people.find(person => person.id === prepared.command.payload.owner_id)?.name} · 期限：{String(prepared.command.payload.due_date)}</p><p>{prepared.command.payload.supersedes_item_id ? "确认后重新标记为待答复，原问题与答复保留在版本记录中。" : "确认后新增为待答复问题，负责人可读此立项书。"}</p></div>}
      {prepared.command.operation === "proposal.g0.decide" && <><p className="mb-4 text-sm">决定：{statuses[String(prepared.command.payload.outcome)]} · {String(prepared.command.payload.rationale)}</p>
        {prepared.command.payload.outcome === "approved" && <div className="mb-4 space-y-2 text-sm"><p>选定方案：{String(options.find(item => item.item_id === prepared.command.payload.selected_option_item_id)?.content.name ?? "无方案")}</p><p>项目：{String((prepared.command.payload.project as { name: string }).name)} · 负责人：{people.find(person => person.id === (prepared.command.payload.project as { owner_id: string }).owner_id)?.name}</p>
          <p>{prepared.review.target_kind === "new_variant" ? "新变体" : "新型号"}：{prepared.review.identity_name ?? String((prepared.command.payload.new_identity as { name?: string } | undefined)?.name ?? "未提供")}{prepared.review.target_kind === "new_variant" && ` · ${variantNames[prepared.review.variant_kind ?? ""] ?? "类别待核对"}`}</p>
          {(prepared.command.payload.dispositions as (Assignment & { note: string })[]).map((item, index) => <p key={index}>{item.note} → {item.kind === "task" ? "任务" : "风险"} · {people.find(person => person.id === item.owner_id)?.name} · {item.due_date}</p>)}
        </div>}
      </>}
      {prepared.review.dispositions?.map((item, index) => <p key={index} className="mb-2 text-sm">{item.note}{item.audience_added ? "：负责人会获得型号与项目读取权限" : ""}</p>)}
      {prepared.review.project_owner_audience_added && <p className="text-sm">项目负责人会获得型号与项目读取权限。</p>}
      {!!prepared.review.project_team?.length && <p className="text-sm">批准后登记为项目团队：{prepared.review.project_team.map(person => person.name || "姓名暂不可读").join("、")}；角色由项目负责人补充。</p>}
      <div className="mt-6 flex gap-3"><Button disabled={busy} onClick={async () => {
        setBusy(true); setError("");
        try { await api(`${root}/commands`, prepared.command); if (live.current) { const op = prepared.command.operation, payload = prepared.command.payload, created = op === "proposal.question.create", done = created && !payload.supersedes_item_id ? creatingQuestion.current : ""; if (done) creatingQuestion.current = ""; setPrepared(null); if (op.startsWith("proposal.g0.")) setReviewOpen(false); const msg = op === "proposal.g0.submit" ? "已提交立项评审，等待评审人确认。" : op === "proposal.g0.decide" ? (payload.outcome === "approved" ? "已批准立项，已自动创建型号、产品定义与项目。" : payload.outcome === "returned" ? "已退回立项书完善。" : "已记录不立项决定。") : created ? "待决问题已登记。" : "已保存，可继续与小Pai完善。"; setSaveNotice(msg); await reload(() => { if (created && typeof payload.supersedes_item_id === "string") onDraft(payload.supersedes_item_id, null); if (done) setNewQuestions(rows => rows.filter(row => row.key !== done)); }); } }
        catch (failure) { if (live.current) setError((failure as Error).message); }
        finally { if (live.current) setBusy(false); }
      }}>确认办理</Button><Button variant="outline" disabled={busy} onClick={() => setPrepared(null)}>返回修改</Button></div><p className="mt-3 text-xs text-muted-foreground">没能确认是否办理成功时可以再试一次，不会重复办理。</p>
  </>;
  return <div className={styles.page} data-embedded={embedded} data-pai-open={!!paiOpen} data-mobile-view={mobileView}>
    {!embedded && <Link href={`/?area=category&category=${categoryId}&focus=proposals`} className={styles.backLink}><ArrowLeft size={13}/>全部立项书</Link>}
    {documentError && <p role="alert" className={styles.alert}>{documentError}</p>}
    {error && <div role="alert" className={styles.alert}><WarningCircle size={16} /><span>{error}</span></div>}
    {saveNotice && <p role="status" className={styles.saveNotice}>{saveNotice}</p>}
    {patchRequest?.principalId === me && <div className={styles.recovery} role="status"><p>没能确认是否保存成功，你编辑的内容还在。</p><Button size="sm" variant="outline" disabled={busy} onClick={() => void savePatch(patchRequest)}>再试一次</Button></div>}
    <div className={styles.mobileSwitch} role="group" aria-label="立项书工作区">{(["document", "pai"] as const).map(view => <Button key={view} size="sm" variant={mobileView === view ? "secondary" : "ghost"} aria-pressed={mobileView === view} onClick={() => { setMobileView(view); if (view === "pai") setPaiOpen(true); }}>{view === "document" ? "编辑立项书" : "问小Pai"}</Button>)}</div>
    <div className={styles.layout} data-mobile-view={mobileView}>
    {!proposal || !documentReady ? <p role="status" className={styles.loading}>{documentError ? "请确认你已登录并有权查看这份立项书后重新读取。" : "正在读取立项书…"}</p> : <div className={styles.document}>
      <header className={styles.documentHeader}>
        <div className={styles.heading}>
          <h1>{proposal.display_document.title}</h1>
          {proposal.display_document.brief && <p className={styles.brief}>{proposal.display_document.brief}</p>}
        </div>
        <div className={styles.headerActions}>
          {!embedded && <Button type="button" size="sm" variant="outline" aria-label="就当前立项书问小Pai" onClick={() => { setPaiOpen(true); setMobileView("pai"); }}><Sparkle/>问小Pai</Button>}
          {primaryAction}
        </div>
      </header>
      <p className={styles.documentMeta}><span className={styles.status} data-state={proposal.status}>{statuses[proposal.status] ?? proposal.status} · 第 {proposal.revision} 版</span><span>{kindLabel}</span><span>{ownerName ?? "负责人未取得姓名"}</span><span>{proposal.visibility === "private" ? "私有立项书" : "已共享"}{proposal.private_source_count > 0 ? " · 含私有来源" : ""}</span>{missing > 0 && <span className={styles.metaWarn}>提交前还差 {missing} 项</span>}</p>
      {proposal.status === "approved" && <p className={styles.frozen}>立项时的版本已固定。后续产品定义修订在项目中继续。</p>}
      {Object.keys(drafts).length > 0 && <div className={styles.draftBar}><span>有 {Object.keys(drafts).length} 条未保存编辑</span><Button size="sm" disabled={!editable || busy || refreshing || !!prepared || !!patchRequest} onClick={() => { try { void mutate(proposalDraftPatches(drafts, docItems)); } catch (failure) { setError((failure as Error).message); } }}>保存修订</Button></div>}
      <div className={styles.tabBar}>
        <nav className={styles.tabs} aria-label="立项书文档视图">
          {(editable && !docItems.length && !proposal.decision && documentTab === "narrative"
            ? documentTabs.slice(0, 1)
            : documentTabs
          ).map(tab => <button type="button" key={tab.id} className={styles.chip} aria-pressed={documentTab === tab.id} onClick={() => changeTab(tab.id)}>{tab.label}</button>)}
          {editable && !docItems.length && !proposal.decision && documentTab === "narrative" && (
            <button type="button" className={styles.chip} onClick={() => changeTab("benchmark")}>更多视图…</button>
          )}
        </nav>
        {!embedded && <Button type="button" size="icon-sm" variant="ghost" className={styles.refresh} aria-label="刷新立项书" title="刷新立项书" disabled={busy} onClick={() => { void reload(); }}><ArrowClockwise size={14}/></Button>}
      </div>
      <div className={styles.documentContent}>
        {deciding && <p className="panel text-sm">{frozenAvailable ? "当前评审的是提交时的那一版。未知规格可带入立项，须逐条明确后续处置。" : "提交副本的来源不在当前可读范围，请核对权限后刷新。"}</p>}
        {documentTab === "narrative" && proposal && docItems.length > 0 && <ProposalBrief items={docItems} economics={proposal.economics} kind={entryKind} sources={sourceSummary} missing={readiness.filter(check => !check.done).map(check => check.label)}/>}
        {documentTab === "narrative" && editable && !embedded && !docItems.length && !worthOpen && <section className={styles.starter}>
          <span aria-hidden="true"><Sparkle size={18}/></span>
          {/* PM5: the opening hint follows where the proposal came from. */}
          {proposal.display_document.entry_kind === "customer_request"
            ? <div><h2>从客户原件开始</h2><p>把询价单或规格表交给小Pai，它会逐条抽出需求和规格并标出缺口；你确认后才写进立项书。</p></div>
            : proposal.display_document.entry_kind === "derivative"
              ? <div><h2>从原型号的差异开始</h2><p>让小Pai 对照原型号的产品定义，列出这次要改的规格和原因；你确认后才写进立项书。</p></div>
              : <div><h2>从品类资料开始</h2><p>让小Pai 读本品类的竞品、用户声音和规格字典，起草为什么值得做、关键规格和方案；你确认后才写进立项书。</p></div>}
          <div className={styles.starterActions}><Button type="button" size="sm" onClick={() => { setPaiOpen(true); setMobileView("pai"); }}>让小Pai 起草</Button><Button type="button" size="sm" variant="outline" onClick={() => setWorthOpen(true)}>自己写</Button></div>
        </section>}
        {documentTab === "narrative" && editable && !hasWorthIt && <section className={styles.narrative}>
          <header className={styles.itemHeading}><h2>{words.worthIt}</h2></header>
          {worthOpen || worthItDraft ? <form className={styles.worthIt} onSubmit={event => {
            event.preventDefault();
            const text = worthItDraft.trim();
            if (text) void mutate([{ op: "upsert", kind: "section", content: { key: "worth_it", text }, source_refs: [] }]);
          }}>
            <label><span className="sr-only">{words.worthIt}</span><textarea autoFocus rows={3} required placeholder={words.worthItHint} disabled={worthItSavingBlocked} value={worthItDraft} onChange={event => setWorthItDraft(event.target.value)} /></label>
            <div className={styles.editorActions}><Button type="button" size="sm" variant="ghost" disabled={worthItSavingBlocked} onClick={() => { setWorthOpen(false); setWorthItDraft(""); }}>取消</Button><Button size="sm" disabled={worthItSavingBlocked || !worthItDraft.trim()}>保存立项理由</Button></div>
          </form> : <button type="button" className={styles.addLine} aria-label={`写${words.worthIt}`} onClick={() => setWorthOpen(true)}><Plus size={13} aria-hidden/>写一段：{words.worthItHint.split("。")[0]}</button>}
        </section>}
        {documentTab === "narrative" && editable && !docItems.some(item => item.kind === "commercial_target") &&
          <AddCommercialGoals hasLaunch={docItems.some(item => item.kind === "section" && item.content.key === "launch_window")} save={mutate} busy={worthItSavingBlocked} kind={entryKind}/>}
        {documentTab === "narrative" && editable && docItems.some(item => item.kind === "commercial_target") &&
          !docItems.some(item => item.kind === "section" && item.content.key === "launch_window") &&
          <div className={styles.narrative}>
            <label className="block max-w-xs text-sm">计划上市日期
              <IsoDateInput
                name="date"
                onChange={next => {
                  const trimmed = next.trim();
                  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed) && !worthItSavingBlocked) {
                    void mutate([{ op: "upsert", kind: "section", content: { key: "launch_window", text: trimmed }, source_refs: [] }]);
                  }
                }}
              />
            </label>
            <p className="mt-1 text-xs text-muted-foreground">选定日期（YYYY-MM-DD）后自动保存。</p>
          </div>}
        {documentTab === "narrative" && narrativeItems.map(item => {
          const canEdit = editable && ["section", "option"].includes(item.kind);
          const editing = canEdit && (editingItem === item.item_id || !!drafts[item.item_id]);
          const text = String(item.content.text ?? item.content.name ?? item.content.statement ?? item.content.summary ?? "");
          const long = text.length > 120, open = !!expanded[item.item_id];
          return <section key={`${item.item_id}:${item.version}`} className={styles.narrative}>
            <header className={styles.itemHeading}>
              <h2>{item.kind === "section" ? sectionLabel(String(item.content.key), entryKind) ?? "立项书内容" : itemNames[item.kind] ?? "立项书内容"}</h2>
              <span className={styles.itemMeta}>{[item.origin === "ai_draft" ? "AI 起草" : "", item.source_refs.length ? `${item.source_refs.length} 处引用` : ""].filter(Boolean).join(" · ")}</span>
              {canEdit && !editing && <Button type="button" size="xs" variant="ghost" className={styles.itemEdit} disabled={busy || !!prepared || !!patchRequest} onClick={() => setEditingItem(item.item_id)}><PencilSimple/>编辑</Button>}
            </header>
            {item.kind === "commercial_target" ? <><CommercialSummary content={item.content} kind={entryKind}/>
              {editable && !item.source_refs.length && <EditCommercialGoals item={item} save={mutate} kind={entryKind}/>}</> : editing
              ? <ItemEditor item={item} drafts={drafts} onDraft={onDraft} busy={busy || !!prepared || !!patchRequest} save={patch} onClose={() => setEditingItem("")}/>
              : <><p className={styles.itemText} data-clamp={long && !open ? (isWorthIt(item) ? "4" : "3") : undefined}>{text}</p>{long && <button type="button" className={styles.more} aria-expanded={open} onClick={() => setExpanded(old => ({ ...old, [item.item_id]: !open }))}>{open ? "收起" : "展开全文"}</button>}</>}
          </section>;
        })}
        {documentTab === "narrative" && <ProposalSpecEditor items={docItems.filter(item => item.kind === "spec")} categoryId={categoryId} editable={editable} drafts={drafts} onDraft={onDraft} busy={busy || !!prepared || !!patchRequest} mutate={mutate}/>}
        {documentTab === "narrative" && <div className={styles.pair} data-compact={!options.length && !questionCount && !newQuestions.length ? true : undefined}>
        {(["option", "question"] as const).map(kind => <ProposalItemTable key={kind} newQuestions={newQuestions} onNewQuestions={setNewQuestions} directQuestions={owner} onCreateQuestion={row => { if (owner) { void mutate([{ op: "upsert", kind: "question", content: { question: row.question.trim(), owner_id: row.owner_id, due_date: row.due_date, related_item_ids: [], status: "open", answer: null }, source_refs: [] }]).then(saved => { if (saved && live.current) setNewQuestions(rows => rows.filter(next => next.key !== row.key)); }); return; } creatingQuestion.current = row.key; void preview("proposal.question.create", { proposal_id: proposalId, expected_revision: proposal.revision, question: row.question.trim(), owner_id: row.owner_id, due_date: row.due_date, related_item_ids: [], status: "open", answer: null }); }} onAssignQuestion={(item, content) => { if (owner) { void mutate([{ op: "upsert", item_id: item.item_id, base_version: item.version, kind: "question", content, source_refs: item.source_refs }]); return; } creatingQuestion.current = ""; void preview("proposal.question.create", { proposal_id: proposalId, expected_revision: proposal.revision, question: content.question, owner_id: content.owner_id, due_date: content.due_date, related_item_ids: content.related_item_ids ?? [], supersedes_item_id: item.item_id, status: "open", answer: null }); }} kind={kind} items={docItems.filter(item => item.kind === kind)} people={people} editable={editable} drafts={drafts} onDraft={onDraft} busy={busy || !!prepared || !!patchRequest} mutate={mutate}/>)}
        </div>}
        {documentTab === "narrative" && <section className={styles.notes}><ScopeNotesSection categoryId={categoryId} anchor={{ kind: "proposal", id: proposalId }}/></section>}
        {documentTab === "benchmark" && <div className={styles.segmented} role="group" aria-label="对标口径">{([["spec-benchmark", "规格"], ["feature-config", "功能"]] as const).map(([view, label]) => <button type="button" key={view} aria-pressed={selectedView === view} onClick={() => changeView(view)}>{label}</button>)}</div>}
        {documentTab === "voice" && <ProposalVoices categoryId={categoryId} proposalId={proposalId} document={proposal.document_identity} readVersion={readVersion}/>}
        {documentTab === "evidence" && <section className={styles.decision} data-outcome={proposal.decision?.outcome ?? "none"} aria-label="立项决定">
          {proposal.decision ? <>
            <header><span className={styles.status} data-state={proposal.decision.outcome === "approved" ? "approved" : proposal.decision.outcome === "rejected" ? "rejected" : "returned"}>{decisionNames[proposal.decision.outcome] ?? proposal.decision.outcome}</span><small>{people.find(person => person.id === proposal.decision?.decided_by)?.name ?? "原签发人"}{proposal.decision.decided_at && <> · <time dateTime={proposal.decision.decided_at}>{formatMoment(proposal.decision.decided_at)}</time></>}</small></header>
            <p className={styles.decisionText}>{proposal.decision.rationale}</p>
            {proposal.decision.project_id && <p className={styles.decisionLink}><span>项目</span><Link href={`/?area=cockpit&category=${categoryId}&project=${proposal.decision.project_id}`}>进入项目<ArrowUpRight size={12}/></Link></p>}
          </> : <p className={styles.decisionNone}><span className={styles.status} data-state="draft">还没有立项决定</span><small>{proposal.status === "in_review" ? `评审中，等待${reviewerName ?? "评审人"}作出决定。` : "提交评审后，评审人的决定和理由会显示在这里。"}</small></p>}
        </section>}
        {documentTab === "evidence" && decisionNotes.length > 0 && <section className={styles.panel}><header className={styles.panelHeading}><h2>取舍记录</h2><span>{decisionNotes.length}</span></header>{decisionNotes.map(item => <p key={`${item.item_id}:${item.version}`} className={styles.noteRow}>{String(item.content.text ?? item.content.statement ?? item.content.summary ?? "")}</p>)}</section>}
        {documentTab === "evidence" && <section className={styles.panel} aria-label="依据">
          <header className={styles.panelHeading}><h2>依据</h2><span>{sourceGroups.length ? sourceSummary : "0"}</span></header>
          {sourceGroups.map(group => <article key={group.key} className={styles.sourceGroup}>
            <header>
              <span className={styles.sourceIcon} aria-hidden="true"><FileText size={16}/></span>
              <div><strong>{group.label} · v{group.version}</strong>{group.lead && <small>第 1 行：{group.lead}</small>}</div>
              <span>{group.unavailable ? <em>来源当前不可用</em> : `${group.refs} 处引用${group.lines.length !== group.refs ? `，出自 ${group.lines.length} 段原文` : ""}`}</span>
            </header>
            <ol>{group.lines.map(line => <li key={line.key}><span>{line.line === null ? "—" : `第 ${line.line} 行`}</span><code title={line.quote}>{line.quote || "未提供原文片段"}</code><span className={styles.sourceItems}>{line.items.map(name => <i key={name}>{name}</i>)}</span></li>)}</ol>
            <ProposalSourceInspector sources={group.identity} label="来源身份"/>
          </article>)}
          {!sourceGroups.length && <p className={styles.empty}>这份立项书没有引用原件、网页快照或品类资料。</p>}
          {sourceGroups.length > 0 && <p className={styles.note}>引用固定在所列版本。</p>}
        </section>}
        <div hidden={!["benchmark", "maturity"].includes(documentTab)}><ProposalViews navigation={false} onViewChange={changeView} view={selectedView} result={viewResult} document={proposal.document_identity} people={people} loading={viewLoading} error={viewError} onRetry={() => { void reload(); }}/></div>
      </div>
      </div>}
      {!embedded && proposal && documentReady && <aside className={styles.metadata} aria-label="立项书属性">
        <dl className={styles.properties}>
          <dt>状态</dt><dd><span className={styles.status} data-state={proposal.status}>{proposal.status === "draft" ? `草稿（已保存 ${proposal.revision} 次）` : `${statuses[proposal.status] ?? proposal.status} · 第 ${proposal.revision} 版`}</span></dd>
          <dt>负责人</dt><dd><Person name={ownerName}/></dd>
          <dt>评审人</dt><dd>{reviewerName ? <Person name={reviewerName}/> : <span className={styles.unset}>{editable && ownerCanSelfApprove ? "产品经理可直接通过" : editable && owner ? "提交时指定" : "未指定"}</span>}</dd>
          <dt>范围</dt><dd>{owner ? <button type="button" className={styles.propLink} onClick={() => setShareOpen(true)}>{scopeLabel}</button> : scopeLabel}{proposal.private_source_count > 0 && <small>含 {proposal.private_source_count} 个私有来源</small>}</dd>
          <dt>类型</dt><dd>{kindLabel}</dd>
          <dt>依据</dt><dd>{sourceCount ? <button type="button" className={styles.propLink} onClick={() => changeTab("evidence")}>{sourceGroups.length ? sourceSummary : `${sourceCount} 处引用`}<ArrowUpRight size={12}/></button> : <span className={styles.unset}>还没有来源</span>}</dd>
        </dl>
        {readiness.length > 0 && <section className={styles.readiness} aria-label={ownerCanSelfApprove ? "批准立项前" : "提交评审前"}>
          <header><h2>{ownerCanSelfApprove ? "批准立项前" : "提交评审前"}</h2><span>{missing ? `还差 ${missing} 项` : ownerCanSelfApprove ? "可以通过" : "可以提交"}</span></header>
          <div className={styles.readinessBar} aria-hidden="true">{readiness.map(check => <i key={check.key} data-done={check.done || undefined}/>)}</div>
          <ul>{readiness.map(check => <li key={check.key} data-done={check.done || undefined}>{check.key === "worth" && !check.done ? <button type="button" onClick={openWorthIt}>{check.label}</button> : check.label}</li>)}</ul>
        </section>}
      </aside>}
    </div>
    {!embedded && paiOpen !== null && proposal && me && <aside className={styles.assistant} hidden={!paiOpen}><ProposalPai key={`${me}:${categoryId}:${proposalId}`} categoryId={categoryId} proposalId={proposalId} principalId={me} proposalTitle={proposal.display_document.title} onClose={() => { setPaiOpen(false); setMobileView("document"); }} materialContext={{ kind: "proposal", id: proposalId, title: proposal.display_document.title, version: proposal.revision, draft: { unsaved_items: drafts, document: proposal.display_document } }}/></aside>}
    {shareReceipt && !owner && <p role="status" className="panel text-sm">{shareReceipt.operation === "proposal.share" ? "共享成功" : "已撤回，立项书里引用它的条目内容保留"} · 记录编号 {shareReceipt.id}</p>}
    {proposal && documentReady && <Dialog.Root open={reviewOpen || g0Prepared} onOpenChange={open => { if (!open && !busy) { setReviewOpen(false); setPrepared(null); } }}><Dialog.Portal><Dialog.Overlay className={styles.overlay} /><Dialog.Content onCloseAutoFocus={event => { event.preventDefault(); reviewTrigger.current?.focus(); }} onEscapeKeyDown={event => { if (busy) event.preventDefault(); }} onPointerDownOutside={event => { if (busy) event.preventDefault(); }} className={styles.dialog}>
      {g0Form && g0Form !== "self_approve" && <ol className={styles.steps} aria-label="办理步骤"><li aria-current={!g0Prepared ? "step" : undefined}><span>1</span>填写</li><li aria-current={g0Prepared ? "step" : undefined}><span>2</span>核对并确认</li></ol>}
      {g0Prepared ? <div className={styles.dialogBody}>{confirmBody}</div> : <div className={styles.dialogBody}>
        <Dialog.Title className={styles.dialogTitle}>{g0Title}</Dialog.Title>
        <Dialog.Description className={styles.dialogLead}>{g0Form === "self_approve" ? `将以当前版本（第 ${proposal.revision} 版）直接批准立项，并自动建立${variantTarget ? "新变体" : "新型号"}、封存首版定义与研发项目。` : g0Form === "submit" ? `提交后这一版（v${proposal.revision}）会固定下来，评审人可以读这份立项书。${proposal.private_source_count > 0 ? `你引用的 ${proposal.private_source_count} 项只有你能看的来源会对评审人开放；批准后，其中由你登记或上传的，也对项目负责人和项目团队开放。` : ""}` : g0Form === "decide" ? "你评审的是提交时的那一版。批准会建立项目；未知规格要逐条安排后续处置。" : g0Form === "reassign" ? "评审人作决定前可以改交给另一位；提交内容不变。" : "这份立项书的评审记录。"}</Dialog.Description>
        {(g0Form === "submit" || g0Form === "self_approve") && <div className={styles.checkGrid}>
          <div data-warn={!hasWorthIt || undefined}><span>为什么值得做</span>{hasWorthIt ? <strong>已写</strong> : <button type="button" onClick={openWorthIt}>还没写 · 去写</button>}</div>
          <div data-warn={options.length < 2 && g0Form === "submit" || undefined}><span>方案</span><strong>{options.length} 个{options.length < 2 && g0Form === "submit" ? " · 下面写理由" : ""}</strong></div>
          <div><span>关键规格</span><strong>{docItems.filter(item => item.kind === "spec").length} 项</strong></div>
        </div>}
        {(g0Form === "submit" || g0Form === "self_approve") && owner && proposal.visibility === "private" && <div role="note" className="mb-4 space-y-2 rounded-md border border-border bg-muted px-3 py-2 text-sm">
          {proposal.private_source_count > 0
            ? <p>这份立项书引用了 {proposal.private_source_count} 个只有你能看的来源。批准后，型号、产品定义和项目会保持私有，只对你、评审人、项目负责人和处置负责人开放；之后加入项目的同事看不到定义和试制轮次，没法参与批准和测试。要团队一起推进，请先把这些来源换成已共享的资料，再共享立项书。</p>
            : <p>这份立项书还只有你可见。照现在批准，型号、产品定义和项目也只对你、评审人、项目负责人和处置负责人开放；之后加入项目的同事看不到定义和试制轮次，没法参与批准和测试。一般应先共享给品类再{g0Form === "submit" ? "提交" : "立项"}。</p>}
          <div className="flex flex-wrap items-center gap-3">
            {proposal.private_source_count === 0 && <Button type="button" size="sm" onClick={() => { setReviewOpen(false); setShareOpen(true); }}>先共享立项书</Button>}
            <label className="flex items-center gap-2"><input type="checkbox" checked={privateAck} onChange={event => setPrivateAck(event.target.checked)} />我明白，按私有范围{g0Form === "submit" ? "提交" : "立项"}</label>
          </div>
        </div>}
        <div className={styles.reviewBody}>
        {proposal.submission?.no_alternative_reason && <p>没有替代方案的理由 · {proposal.submission.no_alternative_reason}</p>}
        {proposal.submission?.missing_inputs_reason && <p>资料待补仍提交的理由 · {proposal.submission.missing_inputs_reason}</p>}
        {editable && owner && directSelfApprove && <form className="panel space-y-3" onSubmit={event => { event.preventDefault(); void approveDirectly(); }}>
          <h2 className="font-semibold">产品经理直接通过立项</h2>
          {!hasWorthIt && <p role="alert" className="text-sm text-destructive">请先填写「为什么值得做」，再通过立项。</p>}
          <label className="block text-sm">立项说明（可选）<textarea rows={2} placeholder="默认：产品经理自主通过立项" value={rationale} onChange={event => setRationale(event.target.value)} /></label>
          <label className="block text-sm">{variantTarget ? "新变体名称" : "新型号名称"}<input required value={identityName} onChange={event => setIdentityName(event.target.value)} /></label>
          {variantTarget && <label className="block text-sm">变体类别<select value={variantKind} onChange={event => setVariantKind(event.target.value)}><option value="customer">客户变体</option><option value="region">地区变体</option><option value="configuration">配置变体</option></select></label>}
          {options.length > 0 && <label className="block text-sm">选定方案<select required value={effectiveSelfOption} onChange={event => setSelectedOption(event.target.value)}>{options.length > 1 && <option value="">选择方案</option>}{options.map(item => <option key={item.item_id} value={item.item_id}>{String(item.content.name)}</option>)}</select></label>}
          <label className="block text-sm">项目名称<input required value={projectName} onChange={event => setProjectName(event.target.value)} /></label>
          <label className="block text-sm">项目负责人<select required value={projectOwner} onChange={event => setProjectOwner(event.target.value)}>{people.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={forceFullPath} onChange={event => setForceFullPath(event.target.checked)} />
            如符合轻量路径条件，仍采用完整路径
          </label>
          <TargetPricePicker choices={targetChoices} value={targetPrice} onChange={setTargetPrice} />
          <DispositionBatch items={proposal.maturity.required_dispositions}>{item => {
            const value = assignment(item);
            const change = (key: string, next: string) => setDispositions(previous => ({ ...previous, [item.subject_id]: { ...value, [key]: next } }));
            return <fieldset key={item.subject_id} className="space-y-2 rounded-md border p-3"><legend className="text-sm">{item.title}</legend><label className="block text-sm">处置<select value={value.kind} onChange={event => change("kind", event.target.value)}><option value="task">项目任务</option><option value="risk">项目风险</option></select></label><label className="block text-sm">负责人<select required value={value.owner_id} onChange={event => change("owner_id", event.target.value)}><option value="">选择品类成员</option>{people.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label><label className="block text-sm">期限<input required type="date" value={value.due_date} onChange={event => change("due_date", event.target.value)} /></label></fieldset>;
          }}</DispositionBatch>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={busy || !hasWorthIt || (proposal.visibility === "private" && !privateAck)}>{busy ? "正在通过并建项目…" : "通过并立项"}</Button>
            {peerReviewers.length > 0 && <Button type="button" variant="outline" disabled={busy} onClick={() => { setError(""); setG0Mode("peer"); }}>改交其他产品经理评审</Button>}
          </div>
        </form>}
        {editable && owner && !directSelfApprove && <form className="panel space-y-3" onSubmit={event => { event.preventDefault(); preview("proposal.g0.submit", { proposal_id: proposalId, expected_revision: proposal.revision, reviewer_id: reviewer, no_alternative_reason: alternativeReason || null, ...(missingInputs.length ? { missing_inputs_reason: missingReason.trim() } : {}) }); }}>
          {missingInputs.length > 0 && <label className="block text-sm">尚缺{missingInputs.join("、")}，继续提交的理由<textarea required maxLength={2000} value={missingReason} onChange={event => setMissingReason(event.target.value)}/></label>}
          <h2 className="font-semibold">提交立项评审</h2>
          {eligibleReviewers.length > 0 && <label className="block text-sm">评审人
            <select required value={reviewer} onChange={event => setReviewer(event.target.value)}>
              <option value="">选择评审人</option>
              {eligibleReviewers.map(person => <option key={person.id} value={person.id}>{person.name}{person.id === me ? "（本人）" : ""}</option>)}
            </select>
          </label>}
          {options.length < 2 && <label className="block text-sm">没有替代方案的理由<textarea required value={alternativeReason} onChange={event => setAlternativeReason(event.target.value)} /></label>}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          {eligibleReviewers.length > 0 ? <div className="flex flex-wrap items-center gap-2">
            <Button disabled={busy || !!prepared || !reviewer || (proposal.visibility === "private" && !privateAck)}>提交立项评审</Button>
            {ownerCanSelfApprove && <Button type="button" variant="outline" disabled={busy} onClick={() => { setError(""); setG0Mode("self"); }}>改为自己直接通过</Button>}
          </div> : <div className="space-y-2">
            <p className="text-sm text-muted-foreground" role="status">当前品类还没有可选评审人。请在成员设置中添加租户管理员，或向成员授予产品管理权限。</p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" asChild><a href={inviteHref}>去邀请同事</a></Button>
              <Button type="button" variant="outline" asChild><a href={`/?area=category&category=${categoryId}`}>去品类页管理成员</a></Button>
            </div>
          </div>}
        </form>}
        {deciding && frozenAvailable && <form className="panel space-y-3" onSubmit={event => {
          event.preventDefault();
          preview("proposal.g0.decide", { proposal_id: proposalId, submission_id: proposal.submission!.id,
            expected_revision: proposal.revision, outcome, rationale, selected_option_item_id: selectedOption || null,
            ...(outcome === "approved" ? { project: { name: projectName, owner_id: projectOwner }, new_identity: { name: identityName, ...(variantTarget ? { variant_kind: variantKind } : {}) } } : {}),
            ...(outcome === "approved" && forceFullPath ? { force_full_npi_path: true } : {}),
            ...(outcome === "approved" && targetPrice ? { selected_target_price_item_id: targetPrice } : {}),
            dispositions: outcome === "approved" ? proposal.maturity.required_dispositions.map(item => ({
              subject_type: item.subject_type, subject_id: item.subject_id, note: item.title, ...assignment(item),
            })) : [] });
        }}>
          <h2 className="font-semibold">立项评审决定</h2><label className="block text-sm">决定<select value={outcome} onChange={event => setOutcome(event.target.value)}><option value="approved">批准立项</option><option value="returned">退回完善</option><option value="rejected">不立项</option></select></label>
          {outcome === "approved" && <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={forceFullPath} onChange={event => setForceFullPath(event.target.checked)} />
            如符合轻量路径条件，仍采用完整路径
          </label>}
          <label className="block text-sm">理由<textarea required value={rationale} onChange={event => setRationale(event.target.value)} /></label>
          {outcome === "approved" && <>
            <label className="block text-sm">{variantTarget ? "新变体名称" : "新型号名称"}<input required value={identityName} onChange={event => setIdentityName(event.target.value)} /></label>
            {variantTarget && <label className="block text-sm">变体类别<select value={variantKind} onChange={event => setVariantKind(event.target.value)}><option value="customer">客户变体</option><option value="region">地区变体</option><option value="configuration">配置变体</option></select></label>}
            {options.length > 0 && <label className="block text-sm">选定方案<select required value={selectedOption} onChange={event => setSelectedOption(event.target.value)}><option value="">选择方案</option>{options.map(item => <option key={item.item_id} value={item.item_id}>{String(item.content.name)}</option>)}</select></label>}
            <label className="block text-sm">项目名称<input required value={projectName} onChange={event => setProjectName(event.target.value)} /></label><label className="block text-sm">项目负责人<select required value={projectOwner} onChange={event => setProjectOwner(event.target.value)}>{people.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label>
            <TargetPricePicker choices={targetChoices} value={targetPrice} onChange={setTargetPrice} />
            <DispositionBatch items={proposal.maturity.required_dispositions}>{item => {
              const value = assignment(item);
              const change = (key: string, next: string) => setDispositions(previous => ({ ...previous, [item.subject_id]: { ...value, [key]: next } }));
              return <fieldset key={item.subject_id} className="space-y-2 rounded-md border p-3"><legend className="text-sm">{item.title}</legend><label className="block text-sm">处置<select value={value.kind} onChange={event => change("kind", event.target.value)}><option value="task">项目任务</option><option value="risk">项目风险</option></select></label><label className="block text-sm">负责人<select required value={value.owner_id} onChange={event => change("owner_id", event.target.value)}><option value="">选择品类成员</option>{people.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label><label className="block text-sm">期限<input required type="date" value={value.due_date} onChange={event => change("due_date", event.target.value)} /></label></fieldset>;
            }}</DispositionBatch>
          </>}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <Button disabled={busy || !!prepared}>核对评审决定</Button>
        </form>}
        {proposal.decision && <section className="panel space-y-2"><h2 className="flex items-center gap-2 font-semibold"><CheckCircle />决定记录</h2><p className="text-sm">{proposal.decision.rationale}</p><p className="subtle">评审人：{people.find(person => person.id === proposal.decision?.decided_by)?.name ?? "原签发人"}{proposal.decision.decided_at && <> · <time dateTime={proposal.decision.decided_at}>{formatMoment(proposal.decision.decided_at)}</time></>}</p></section>}
        {proposal.decision?.outcome === "approved" && <ProposalHandoff categoryId={categoryId} proposalId={proposalId} decision={proposal.decision} />}
        {/* P138: while undecided, the owner can hand the same frozen document to another reviewer. */}
        {owner && proposal.status === "in_review" && !proposal.decision && <form className="panel space-y-3" aria-label="更换评审人" onSubmit={event => { event.preventDefault(); preview("proposal.g0.submit", { proposal_id: proposalId, expected_revision: proposal.revision, reviewer_id: reviewer, no_alternative_reason: alternativeReason || null }); }}>
          <h2 className="font-semibold">更换评审人</h2>
          <p className="text-sm text-muted-foreground">当前评审人：{people.find(person => person.id === proposal.submission?.reviewer_id)?.name ?? "评审人"}。评审人尚未决定时可以改交另一位；提交内容不变，原评审人的待办随之失效。</p>
          <label className="block text-sm">新的评审人<select required value={reviewer} onChange={event => setReviewer(event.target.value)}><option value="">选择评审人</option>{people.filter(person => person.reviewer_eligible && person.id !== proposal.submission?.reviewer_id).map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label>
          {options.length < 2 && <label className="block text-sm">没有替代方案的理由<textarea required value={alternativeReason} onChange={event => setAlternativeReason(event.target.value)} /></label>}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <Button variant="outline" disabled={busy || !!prepared || !reviewer}>核对更换内容</Button>
        </form>}
        {!deciding && !(editable && owner) && !(owner && proposal.status === "in_review") && !proposal.decision && <p className={styles.empty}>当前没有本人可办理的立项动作。</p>}
        </div>
      </div>}
    </Dialog.Content></Dialog.Portal></Dialog.Root>}
    {owner && proposal && documentReady && <Dialog.Root open={shareOpen} onOpenChange={setShareOpen}><Dialog.Portal><Dialog.Overlay className={styles.overlay} /><Dialog.Content className={styles.dialog}><div className={styles.dialogBody}>
      <Dialog.Title className={styles.dialogTitle}>共享与撤回</Dialog.Title>
      <Dialog.Description className={styles.dialogLead}>{scopeLabel}{proposal.private_source_count > 0 ? ` · 含 ${proposal.private_source_count} 个私有来源` : ""}</Dialog.Description>
      <ProposalShare categoryId={categoryId} proposalId={proposalId} principalId={me} onChanged={receipt => { setShareReceipt(receipt); return reload(); }} />
    </div></Dialog.Content></Dialog.Portal></Dialog.Root>}
    {prepared && documentReady && !g0Prepared && <Dialog.Root open onOpenChange={open => { if (!open && !busy) setPrepared(null); }}><Dialog.Portal><Dialog.Overlay className={styles.overlay} /><Dialog.Content onEscapeKeyDown={event => { if (busy) event.preventDefault(); }} onPointerDownOutside={event => { if (busy) event.preventDefault(); }} className={styles.dialog}><div className={styles.dialogBody}>
      {confirmBody}
    </div></Dialog.Content></Dialog.Portal></Dialog.Root>}
  </div>;
}
