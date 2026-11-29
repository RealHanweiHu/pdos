"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowClockwise,
  CheckCircle,
  FileArrowUp,
  Plus,
  ShieldCheck,
  Trash,
  UploadSimple,
  WarningCircle,
} from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import type { browserApi } from "@/lib/browser-api";
import {
  validMaterialPreview,
  validMaterialReceipt,
  type CategoryParameter,
  type MaterialCommand,
  type MaterialPreview,
} from "@/lib/category-materials";
import {
  COMPETITOR_FIELDS,
  MARKET_IMPORT_MAX_ROWS,
  MARKET_TABLE_ACCEPT,
  METRIC_NATURES,
  VOICE_FIELDS,
  buildMarketDraftCommand,
  buildMarketImportRequest,
  draftTitle,
  isMarketTableFilename,
  isValidMarketPreview,
  orderedHeaders,
  parameterUnitFor,
  partitionMarketSources,
  type MarketImportCompetitorRow,
  type MarketImportMode,
  type MarketImportPreviewResponse,
  type MetricNature,
  type ParameterColumnMap,
} from "@/lib/market-import";
import { readInputSources, type PaiInputSource } from "@/lib/pai-sources";
import {
  MAX_UPLOAD_BYTES,
  createUploadIntent,
  paiUploadApi,
  readUploadReceipt,
  readUploadTarget,
  uploadOriginal,
  type PaiUploadApi,
  type PaiUploadPointer,
  type PaiUploadReceipt,
  type PaiUploadVisibility,
} from "@/lib/pai-upload";
import { parseStateNames, scanReplyNames } from "@/lib/original-security";
import styles from "./market-import-sheet.module.css";

type Api = typeof browserApi;
type RowStatus =
  | { state: "idle" }
  | { state: "previewed"; preview: MaterialPreview }
  | { state: "saving" }
  | { state: "saved"; version: number; entryId: string }
  | { state: "error"; message: string };

type Props = {
  categoryId: string;
  categoryName: string;
  initialMode: MarketImportMode;
  parameters: CategoryParameter[];
  api: Api;
  uploadApi?: PaiUploadApi;
  onClose: () => void;
  onImported: () => void;
};

type ScopeInfo = { principalId: string; categoryRevision: number };

const CURRENCIES = ["", "USD", "CNY", "EUR", "GBP", "JPY"] as const;

function text(value: unknown, fallback = ""): string {
  if (typeof value === "string" && value.trim()) return value.trim();
  if (typeof value === "number") return String(value);
  return fallback;
}

export function MarketImportSheet({
  categoryId,
  categoryName,
  initialMode,
  parameters,
  api,
  uploadApi = paiUploadApi,
  onClose,
  onImported,
}: Props) {
  const [mode, setMode] = useState<MarketImportMode>(initialMode);
  const [scope, setScope] = useState<ScopeInfo | null>(null);
  const [sources, setSources] = useState<PaiInputSource[]>([]);
  const [sourcesLoaded, setSourcesLoaded] = useState(false);
  const [selectedArtifactId, setSelectedArtifactId] = useState("");
  const [loadingSources, setLoadingSources] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Inline CSV/XLSX upload state
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadSourceLabel, setUploadSourceLabel] = useState("");
  const [uploadVisibility, setUploadVisibility] = useState<PaiUploadVisibility>("category");
  const [uploading, setUploading] = useState(false);
  const [uploadPointer, setUploadPointer] = useState<PaiUploadPointer | null>(null);
  const [uploadReading, setUploadReading] = useState<PaiUploadReceipt | null>(null);
  const [scanningOriginal, setScanningOriginal] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Preview options & overrides
  const [sheet, setSheet] = useState<string | null>(null);
  const [headerRow, setHeaderRow] = useState("");
  const [maxRows, setMaxRows] = useState("100");
  const [defaultRegion, setDefaultRegion] = useState("");
  const [defaultChannel, setDefaultChannel] = useState("");
  const [defaultCurrency, setDefaultCurrency] = useState("");
  const [defaultObservedOn, setDefaultObservedOn] = useState("");
  const [columnOverrides, setColumnOverrides] = useState<Record<string, string>>({});
  const [paramColumns, setParamColumns] = useState<ParameterColumnMap[]>([]);

  // Preview result & confirmation state
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState<MarketImportPreviewResponse | null>(null);
  const [selectedDrafts, setSelectedDrafts] = useState<Record<number, boolean>>({});
  const [rowStatus, setRowStatus] = useState<Record<number, RowStatus>>({});
  const [confirmReady, setConfirmReady] = useState(false);
  const [confirmEffect, setConfirmEffect] = useState("");
  const [committing, setCommitting] = useState(false);
  const [progressText, setProgressText] = useState("");

  const aliveRef = useRef(true);
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const loadSources = useCallback(
    async (knownScope?: ScopeInfo, autoSelectArtifactId?: string) => {
      setLoadingSources(true);
      setError("");
      try {
        let activeScope = knownScope ?? scope;
        if (!activeScope) {
          const [session, categories] = await Promise.all([
            api<{ principal_id: string }>("v1/session"),
            api<{ id: string; revision: number }[]>("v1/categories"),
          ]);
          const cat = categories.find((item) => item.id === categoryId);
          if (!cat) throw new Error("当前品类不可读，请返回刷新。");
          activeScope = { principalId: session.principal_id, categoryRevision: cat.revision };
          if (!aliveRef.current) return;
          setScope(activeScope);
        }
        const all: PaiInputSource[] = [];
        let cursor: string | null = null;
        for (let pageIndex = 0; pageIndex < 4; pageIndex++) {
          const page = await readInputSources(
            api,
            {
              principalId: activeScope.principalId,
              categoryId,
              productId: null,
              proposalId: null,
            },
            { pageSize: 50, cursor },
          );
          if (!aliveRef.current) return;
          all.push(...page.items);
          cursor = page.next_cursor;
          if (!cursor) break;
        }
        setSources(all);
        setSourcesLoaded(true);
        const { ready } = partitionMarketSources(all);
        if (autoSelectArtifactId && ready.some((item) => item.artifact_id === autoSelectArtifactId)) {
          setSelectedArtifactId(autoSelectArtifactId);
        } else {
          setSelectedArtifactId((current) => {
            if (current && ready.some((item) => item.artifact_id === current)) return current;
            return ready[0]?.artifact_id ?? "";
          });
        }
      } catch (failure) {
        if (aliveRef.current) setError((failure as Error).message || "无法读取品类原件列表。");
      } finally {
        if (aliveRef.current) setLoadingSources(false);
      }
    },
    [api, categoryId, scope],
  );

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => {
      if (active) return loadSources();
    });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- initial load for this category
  }, [categoryId]);

  const { ready: readySources, pending: pendingSources } = partitionMarketSources(sources);
  const selectedSource = readySources.find((item) => item.artifact_id === selectedArtifactId) ?? null;

  function resetPreviewState() {
    setPreview(null);
    setSelectedDrafts({});
    setRowStatus({});
    setConfirmReady(false);
    setConfirmEffect("");
    setProgressText("");
  }

  function switchMode(next: MarketImportMode) {
    if (next === mode) return;
    setMode(next);
    setColumnOverrides({});
    setParamColumns([]);
    resetPreviewState();
    setError("");
    setNotice("");
  }

  function chooseSource(artifactId: string) {
    setSelectedArtifactId(artifactId);
    setSheet(null);
    setHeaderRow("");
    setColumnOverrides({});
    setParamColumns([]);
    resetPreviewState();
    setError("");
    setNotice("");
  }

  function handleChooseFile(file: File | null) {
    if (!file) {
      setUploadFile(null);
      return;
    }
    if (!isMarketTableFilename(file.name)) {
      setError("市场表格导入只接受 .csv 或 .xlsx 文件。");
      setUploadFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    if (file.size < 1 || file.size > MAX_UPLOAD_BYTES) {
      setError("文件须非空且不超过 8 MiB。");
      setUploadFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setError("");
    setNotice("");
    setUploadFile(file);
    setUploadTitle(file.name);
    setUploadSourceLabel((current) =>
      current || (mode === "competitor" ? "竞品清册表格导出" : "用户评论表格导出"),
    );
  }

  async function handleUpload() {
    if (!scope || !uploadFile || uploading) return;
    if (!uploadTitle.trim() || !uploadSourceLabel.trim()) {
      setError("请填写资料标题和来源说明。");
      return;
    }
    setUploading(true);
    setError("");
    setNotice("");
    const uploadScope = {
      principalId: scope.principalId,
      categoryId,
      productId: null,
      proposalId: null,
    };
    try {
      const target = await readUploadTarget(api, uploadScope);
      if (!target.authorization.can_write) {
        throw new Error("当前身份没有品类写入权限，无法上传原件。");
      }
      const intent = await createUploadIntent(
        uploadFile,
        {
          title: uploadTitle.trim(),
          sourceLabel: uploadSourceLabel.trim(),
          visibility: uploadVisibility,
        },
        target,
        uploadPointer ?? undefined,
      );
      if (!aliveRef.current) return;
      setUploadPointer(intent.pointer);
      const result = await uploadOriginal(uploadApi, uploadScope, intent);
      if (!aliveRef.current) return;
      setUploadReading(result.reading);
      if (result.reading.state === "committed") {
        setUploadFile(null);
        if (fileInputRef.current) fileInputRef.current.value = "";
        if (result.reading.source?.availability.available) {
          setNotice("原件已上传、扫描并解析完成，已自动选中，可直接点击「确定性解析并预览」。");
          setUploadPointer(null);
          await loadSources(scope, result.reading.source.artifact_id);
        } else {
          setNotice("原件已保存，等待安全扫描与表格解析完成；可点击下方按钮请求扫描或刷新状态。");
          await loadSources(scope);
        }
      } else if (result.postError) {
        setError(result.postError.message);
      } else {
        setNotice("原件上传状态待核对，请点击「核对解析状态」回读同一请求。");
      }
    } catch (failure) {
      if (aliveRef.current) setError((failure as Error).message || "上传原件失败。");
    } finally {
      if (aliveRef.current) setUploading(false);
    }
  }

  async function handleRefreshUploadStatus() {
    if (!scope || !uploadPointer || uploading) return;
    setUploading(true);
    setError("");
    const uploadScope = {
      principalId: scope.principalId,
      categoryId,
      productId: null,
      proposalId: null,
    };
    try {
      const reading = await readUploadReceipt(api, uploadScope, uploadPointer);
      if (!aliveRef.current) return;
      setUploadReading(reading);
      if (reading.state === "committed" && reading.source?.availability.available) {
        setNotice("原件已完成安全扫描与解析，已自动选中，可开始预览。");
        setUploadPointer(null);
        await loadSources(scope, reading.source.artifact_id);
      } else {
        await loadSources(scope);
      }
    } catch (failure) {
      if (aliveRef.current) setError((failure as Error).message || "核对原件状态失败。");
    } finally {
      if (aliveRef.current) setUploading(false);
    }
  }

  async function handleRequestScan() {
    const original = uploadReading?.original;
    if (!original || scanningOriginal) return;
    setScanningOriginal(true);
    setError("");
    try {
      await api(`v1/categories/${categoryId}/originals/${original.id}/scan`, {
        expected_epoch: original.security.epoch,
        idempotency_key: crypto.randomUUID(),
      });
      if (!aliveRef.current) return;
      setNotice("已提交安全扫描请求，请点击「核对解析状态」查看最新解析进度。");
      if (uploadPointer) await handleRefreshUploadStatus();
    } catch (failure) {
      if (aliveRef.current) setError((failure as Error).message || "提交扫描请求失败。");
    } finally {
      if (aliveRef.current) setScanningOriginal(false);
    }
  }

  async function runPreview(overrides?: {
    sheet?: string | null;
    columnOverrides?: Record<string, string>;
    paramColumns?: ParameterColumnMap[];
  }) {
    if (!selectedSource || previewing) {
      if (!selectedSource) setError("请先选择一个已解析的 CSV 或 XLSX 原件。");
      return;
    }
    setPreviewing(true);
    setError("");
    setNotice("");
    setConfirmReady(false);
    setConfirmEffect("");
    const parsedHeader = headerRow.trim() ? Number(headerRow.trim()) : null;
    if (headerRow.trim() && (!Number.isInteger(parsedHeader) || (parsedHeader ?? 0) <= 0)) {
      setPreviewing(false);
      setError("表头行号须为正整数，或留空自动识别。");
      return;
    }
    const parsedMax = Number(maxRows.trim() || "100");
    if (!Number.isInteger(parsedMax) || parsedMax < 1 || parsedMax > MARKET_IMPORT_MAX_ROWS) {
      setPreviewing(false);
      setError(`最大解析行数须在 1 到 ${MARKET_IMPORT_MAX_ROWS} 之间。`);
      return;
    }
    const req = buildMarketImportRequest({
      artifactId: selectedSource.artifact_id,
      artifactRevision: selectedSource.artifact_revision,
      mode,
      sheet: overrides?.sheet !== undefined ? overrides.sheet : sheet,
      headerRow: parsedHeader,
      columnOverrides: overrides?.columnOverrides ?? columnOverrides,
      parameterColumns: overrides?.paramColumns ?? paramColumns,
      defaultRegion,
      defaultChannel,
      defaultCurrency,
      defaultObservedOn,
      maxRows: parsedMax,
    });
    try {
      const result = await api<unknown>(`v1/categories/${categoryId}/market-imports/preview`, req);
      if (!aliveRef.current) return;
      if (!isValidMarketPreview(result)) {
        throw new Error("预览结果格式不完整，请重试。");
      }
      setPreview(result);
      setSheet(result.sheet);
      const initialSelected: Record<number, boolean> = {};
      const initialStatus: Record<number, RowStatus> = {};
      result.drafts.forEach((_, idx) => {
        initialSelected[idx] = true;
        initialStatus[idx] = { state: "idle" };
      });
      setSelectedDrafts(initialSelected);
      setRowStatus(initialStatus);
    } catch (failure) {
      if (aliveRef.current) setError((failure as Error).message || "表格解析预览失败。");
    } finally {
      if (aliveRef.current) setPreviewing(false);
    }
  }

  function addParamColumn() {
    if (!preview || !parameters.length) return;
    const headerList = orderedHeaders(preview.headers);
    const firstHeader = headerList[0]?.title ?? "";
    const firstParam = parameters[0];
    setParamColumns((current) => [
      ...current,
      {
        column_name: firstHeader,
        parameter_id: firstParam.parameter_id,
        unit: firstParam.unit ?? null,
        condition_note: null,
        nature: "claimed",
      },
    ]);
  }

  function updateParamColumn(index: number, patch: Partial<ParameterColumnMap>) {
    setParamColumns((current) =>
      current.map((item, idx) => {
        if (idx !== index) return item;
        const next = { ...item, ...patch };
        if (patch.parameter_id !== undefined) {
          next.unit = parameterUnitFor(parameters, patch.parameter_id);
        }
        return next;
      }),
    );
  }

  function removeParamColumn(index: number) {
    setParamColumns((current) => current.filter((_, idx) => idx !== index));
  }

  const actionableIndices = (preview?.drafts ?? [])
    .map((_, idx) => idx)
    .filter((idx) => selectedDrafts[idx] && rowStatus[idx]?.state !== "saved");

  async function prepareConfirmation() {
    if (!scope || !preview || committing || actionableIndices.length === 0) return;
    setCommitting(true);
    setError("");
    setNotice("");
    setConfirmReady(false);
    let effectText = "";
    let okCount = 0;
    let failCount = 0;
    const nextStatuses: Record<number, RowStatus> = { ...rowStatus };
    try {
      for (let i = 0; i < actionableIndices.length; i++) {
        const idx = actionableIndices[i];
        setProgressText(`正在向服务器核对第 ${i + 1} / ${actionableIndices.length} 条草稿…`);
        const command: MaterialCommand = buildMarketDraftCommand(
          categoryId,
          scope.categoryRevision,
          preview.drafts[idx],
        );
        try {
          const response = await api<unknown>(
            `v1/categories/${categoryId}/commands/preview`,
            command,
          );
          if (!aliveRef.current) return;
          if (!validMaterialPreview(response, command)) {
            throw new Error("服务器预览与草稿不一致，未准备保存。");
          }
          nextStatuses[idx] = { state: "previewed", preview: response };
          okCount++;
          if (!effectText && typeof response.review.effect === "string") {
            effectText = response.review.effect;
          }
        } catch (failure) {
          nextStatuses[idx] = {
            state: "error",
            message: (failure as Error).message || "服务器核对失败。",
          };
          failCount++;
        }
      }
      if (!aliveRef.current) return;
      setRowStatus(nextStatuses);
      setConfirmEffect(effectText || "追加共享品类资料；保留既有版本。");
      if (okCount > 0) {
        setConfirmReady(true);
        if (failCount > 0) {
          setNotice(`已完成核对：${okCount} 条可确认保存，${failCount} 条未通过核对（见行内原因）。`);
        }
      } else {
        setError("所选草稿均未通过服务器核对，请查看各行错误提示。");
      }
    } finally {
      if (aliveRef.current) {
        setCommitting(false);
        setProgressText("");
      }
    }
  }

  async function commitSelected() {
    if (!preview || committing) return;
    const readyIndices = preview.drafts
      .map((_, idx) => idx)
      .filter((idx) => selectedDrafts[idx] && rowStatus[idx]?.state === "previewed");
    if (readyIndices.length === 0) return;

    setCommitting(true);
    setError("");
    setNotice("");
    let savedCount = 0;
    let failedCount = 0;
    const nextStatuses: Record<number, RowStatus> = { ...rowStatus };
    try {
      for (let i = 0; i < readyIndices.length; i++) {
        const idx = readyIndices[i];
        const status = nextStatuses[idx];
        if (status?.state !== "previewed") continue;
        setProgressText(`正在写入第 ${i + 1} / ${readyIndices.length} 条记录…`);
        nextStatuses[idx] = { state: "saving" };
        setRowStatus({ ...nextStatuses });
        try {
          const receipt = await api<unknown>(
            `v1/categories/${categoryId}/commands`,
            status.preview.command,
          );
          if (!aliveRef.current) return;
          if (!validMaterialReceipt(receipt, status.preview.command)) {
            throw new Error("回执核对不一致，请刷新列表确认是否已写入。");
          }
          nextStatuses[idx] = {
            state: "saved",
            version: receipt.subject_revision,
            entryId: receipt.result.entry_id ?? receipt.subject_id,
          };
          savedCount++;
        } catch (failure) {
          nextStatuses[idx] = {
            state: "error",
            message: (failure as Error).message || "保存失败。",
          };
          failedCount++;
        }
        setRowStatus({ ...nextStatuses });
      }
      if (!aliveRef.current) return;
      setConfirmReady(false);
      if (savedCount > 0) {
        window.dispatchEvent(
          new CustomEvent("pdos:category-material-saved", { detail: { categoryId } }),
        );
        onImported();
        setNotice(
          failedCount > 0
            ? `已保存 ${savedCount} 条记录到「${categoryName}」，另有 ${failedCount} 条保存失败，可查看行内错误后重试。`
            : `已成功导入并保存 ${savedCount} 条${mode === "competitor" ? "竞品" : "用户声音"}记录到「${categoryName}」。`,
        );
      } else {
        setError("未能保存任何记录，请查看行内提示。");
      }
    } finally {
      if (aliveRef.current) {
        setCommitting(false);
        setProgressText("");
      }
    }
  }

  const fields = mode === "competitor" ? COMPETITOR_FIELDS : VOICE_FIELDS;
  const headersList = preview ? orderedHeaders(preview.headers) : [];
  const privateBlocked =
    Boolean(preview?.source_visibility) && preview?.source_visibility !== "category";
  const allSaved =
    !!preview &&
    preview.drafts.length > 0 &&
    preview.drafts.every((_, idx) => rowStatus[idx]?.state === "saved");
  const previewedCount = (preview?.drafts ?? []).filter(
    (_, idx) => selectedDrafts[idx] && rowStatus[idx]?.state === "previewed",
  ).length;
  const savedTotal = Object.values(rowStatus).filter((s) => s.state === "saved").length;

  function toggleAllDrafts(checked: boolean) {
    if (!preview) return;
    const next: Record<number, boolean> = { ...selectedDrafts };
    preview.drafts.forEach((_, idx) => {
      if (rowStatus[idx]?.state !== "saved") next[idx] = checked;
    });
    setSelectedDrafts(next);
    setConfirmReady(false);
  }

  return (
    <DetailSheet
      title={`导入竞品 / 评论表格 · ${categoryName}`}
      size="wide"
      onClose={onClose}
    >
      <div className={styles.root}>
        <p className={styles.intro}>
          确定性零 LLM 解析已扫描隔离解析的 CSV / XLSX 表格：无法解析的价格、日期或评分严格保留为空并标出行号定位，不捏造任何字段；确认后以人工签名写入品类共享资料库。
        </p>

        <div className={styles.modeBar} role="group" aria-label="导入类型">
          <button
            type="button"
            aria-pressed={mode === "competitor"}
            onClick={() => switchMode("competitor")}
          >
            竞品清册（CSV / XLSX）
          </button>
          <button
            type="button"
            aria-pressed={mode === "voice"}
            onClick={() => switchMode("voice")}
          >
            用户评论 / 原声（CSV / XLSX）
          </button>
          <Button
            type="button"
            size="xs"
            variant="ghost"
            className={styles.refreshBtn}
            disabled={loadingSources}
            onClick={() => void loadSources()}
          >
            <ArrowClockwise aria-hidden="true" />
            刷新原件
          </Button>
        </div>

        {error && (
          <p role="alert" className={styles.alert}>
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className={styles.notice}>
            {notice}
          </p>
        )}

        {/* Step 1: Select or Upload CSV/XLSX */}
        <section className={styles.section} aria-label="选择或上传表格原件">
          <div className={styles.sectionHead}>
            <h3>1. 选择 CSV / XLSX 原件</h3>
            <span>
              {loadingSources
                ? "正在读取品类原件…"
                : `${readySources.length} 份已解析可用`}
            </span>
          </div>

          {readySources.length > 0 ? (
            <ul className={styles.sourceList} aria-label="已解析的品类表格原件">
              {readySources.map((source) => {
                const selected = source.artifact_id === selectedArtifactId;
                return (
                  <li key={source.artifact_id}>
                    <label className={styles.sourceItem} data-selected={selected || undefined}>
                      <input
                        type="radio"
                        name="market-import-source"
                        checked={selected}
                        onChange={() => chooseSource(source.artifact_id)}
                      />
                      <span className={styles.sourceMain}>
                        <strong>{source.title}</strong>
                        <small>
                          {source.original?.filename} · 派生版本 v{source.artifact_revision} · 解析：
                          {parseStateNames[source.original?.parse_status ?? ""] ?? "已解析"}
                        </small>
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          ) : (
            sourcesLoaded && (
              <p className={styles.hint}>
                当前品类暂无已解析的 CSV / XLSX 原件，请在下方直接上传一份表格文件。
              </p>
            )
          )}

          {pendingSources.length > 0 && (
            <ul className={styles.pendingList} aria-label="待扫描或解析的表格原件">
              {pendingSources.map((source) => (
                <li key={source.artifact_id} className={styles.pendingItem}>
                  <span>
                    <strong>{source.title}</strong>（{source.original?.filename}） · 解析：
                    {parseStateNames[source.original?.parse_status ?? ""] ??
                      source.original?.parse_status}{" "}
                    · 扫描：
                    {scanReplyNames[source.original?.scan_status ?? ""] ??
                      source.original?.scan_status}
                  </span>
                </li>
              ))}
            </ul>
          )}

          <details
            className={styles.uploadBox}
            open={sourcesLoaded && readySources.length === 0}
          >
            <summary>
              <UploadSimple size={14} aria-hidden="true" />
              上传新的 CSV / XLSX 原件
            </summary>
            <div className={styles.uploadBody}>
              <p className={styles.hint}>
                导入到品类共享竞品库或用户声音库须引用「品类授权成员」可见的原件；仅用于个人预演可选择「仅自己」。支持 8 MiB 以内的 UTF-8 CSV 或 XLSX。
              </p>
              <div className={styles.grid}>
                <label className={styles.field}>
                  表格文件（.csv / .xlsx）
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept={MARKET_TABLE_ACCEPT}
                    disabled={uploading}
                    onChange={(event) => handleChooseFile(event.target.files?.[0] ?? null)}
                  />
                </label>
                <label className={styles.field}>
                  可见范围
                  <select
                    value={uploadVisibility}
                    disabled={uploading}
                    onChange={(event) =>
                      setUploadVisibility(event.target.value as PaiUploadVisibility)
                    }
                  >
                    <option value="category">品类授权成员（推荐，可保存入共享库）</option>
                    <option value="private">仅自己（仅预览，不能写入共享库）</option>
                  </select>
                </label>
                <label className={styles.field}>
                  资料标题
                  <input
                    value={uploadTitle}
                    maxLength={200}
                    disabled={uploading}
                    placeholder="例如：Amazon 便携充气泵竞品清册"
                    onChange={(event) => setUploadTitle(event.target.value)}
                  />
                </label>
                <label className={styles.field}>
                  来源说明
                  <input
                    value={uploadSourceLabel}
                    maxLength={200}
                    disabled={uploading}
                    placeholder="例如：卖家精灵 2026-11 导出"
                    onChange={(event) => setUploadSourceLabel(event.target.value)}
                  />
                </label>
              </div>
              <div className={styles.actions}>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={
                    uploading ||
                    !scope ||
                    !uploadFile ||
                    !uploadTitle.trim() ||
                    !uploadSourceLabel.trim()
                  }
                  onClick={() => void handleUpload()}
                >
                  <UploadSimple aria-hidden="true" />
                  {uploading ? "上传中…" : "确认上传原件"}
                </Button>
                {uploadPointer && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={uploading}
                    onClick={() => void handleRefreshUploadStatus()}
                  >
                    <ArrowClockwise aria-hidden="true" />
                    核对解析状态
                  </Button>
                )}
                {uploadReading?.original &&
                  !uploadReading.source?.availability.available &&
                  ["not_scanned", "failed", "scan_failed"].includes(
                    uploadReading.original.scan_status,
                  ) && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={scanningOriginal}
                      onClick={() => void handleRequestScan()}
                    >
                      <ShieldCheck aria-hidden="true" />
                      {scanningOriginal ? "提交扫描中…" : "请求安全扫描"}
                    </Button>
                  )}
              </div>
              {uploadReading?.original && (
                <p className={styles.hint}>
                  最近上传：{uploadReading.original.filename} · 解析：
                  {parseStateNames[uploadReading.original.parse_status] ??
                    uploadReading.original.parse_status}{" "}
                  · 扫描：
                  {scanReplyNames[uploadReading.original.scan_status] ??
                    uploadReading.original.scan_status}
                </p>
              )}
            </div>
          </details>
        </section>

        {/* Step 2: Parse Settings & Deterministic Preview */}
        <section className={styles.section} aria-label="解析参数与默认值">
          <div className={styles.sectionHead}>
            <h3>2. 解析设置（默认值仅补充缺失项，不覆盖表中已有值）</h3>
          </div>
          <div className={styles.grid3}>
            {preview?.format === "xlsx" && (preview.sheets?.length ?? 0) > 0 && (
              <label className={styles.field}>
                工作表（Sheet）
                <select
                  value={sheet ?? ""}
                  disabled={previewing}
                  onChange={(event) => {
                    const nextSheet = event.target.value || null;
                    setSheet(nextSheet);
                    setColumnOverrides({});
                    void runPreview({ sheet: nextSheet, columnOverrides: {} });
                  }}
                >
                  {preview.sheets!.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className={styles.field}>
              表头行号（留空自动识别）
              <input
                inputMode="numeric"
                value={headerRow}
                placeholder="自动扫描前 30 行"
                onChange={(event) => setHeaderRow(event.target.value)}
              />
            </label>
            <label className={styles.field}>
              最大解析行数（1–500）
              <input
                inputMode="numeric"
                value={maxRows}
                onChange={(event) => setMaxRows(event.target.value)}
              />
            </label>
            <label className={styles.field}>
              默认地区 / 站点（可选）
              <input
                value={defaultRegion}
                placeholder="如 US / CN / EU"
                onChange={(event) => setDefaultRegion(event.target.value)}
              />
            </label>
            <label className={styles.field}>
              {mode === "competitor" ? "默认渠道 / 平台（可选）" : "默认来源平台（可选）"}
              <input
                value={defaultChannel}
                placeholder={mode === "competitor" ? "如 Amazon / 京东" : "如 Amazon / 京东 / Reddit"}
                onChange={(event) => setDefaultChannel(event.target.value)}
              />
            </label>
            {mode === "competitor" && (
              <>
                <label className={styles.field}>
                  默认币种（可选）
                  <select
                    value={defaultCurrency}
                    onChange={(event) => setDefaultCurrency(event.target.value)}
                  >
                    {CURRENCIES.map((code) => (
                      <option key={code || "auto"} value={code}>
                        {code || "按表格货币符号自动识别"}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={styles.field}>
                  默认采集日期（可选）
                  <input
                    value={defaultObservedOn}
                    placeholder="YYYY-MM-DD"
                    onChange={(event) => setDefaultObservedOn(event.target.value)}
                  />
                </label>
              </>
            )}
          </div>
          <div className={styles.actions}>
            <Button
              type="button"
              size="sm"
              disabled={!selectedSource || previewing || committing}
              onClick={() => void runPreview()}
            >
              <FileArrowUp aria-hidden="true" />
              {previewing ? "正在确定性解析…" : preview ? "重新解析预览" : "确定性解析并预览"}
            </Button>
            {preview && (
              <span className={styles.hint}>
                已识别表头：第 {preview.header_row} 行
                {preview.sheet ? ` · 工作表「${preview.sheet}」` : ""} · {headersList.length} 列
              </span>
            )}
          </div>
        </section>

        {/* Step 3: Preview Results, Mapping Overrides, Parameter Columns & Batch Confirm */}
        {preview && (
          <section className={styles.section} aria-label="解析预览与确认写入">
            <div className={styles.sectionHead}>
              <h3>3. 核对解析结果并确认写入</h3>
              <span>
                {mode === "competitor"
                  ? `生成 ${preview.drafts.length} 条竞品草稿`
                  : `按主题与平台聚合为 ${preview.drafts.length} 条用户声音草稿`}
              </span>
            </div>

            {privateBlocked && (
              <p role="alert" className={styles.warning}>
                当前所选原件的可见范围为「{preview.source_visibility === "private" ? "仅自己" : preview.source_visibility}」，仅可用于预览。写入共享品类资料库须使用「品类授权成员」可见的原件——请在上方重新上传并选择「品类授权成员」。
              </p>
            )}

            <div className={styles.stats}>
              <div className={styles.stat}>
                <span>数据总行数</span>
                <b>{preview.summary.total_rows}</b>
              </div>
              <div className={styles.stat}>
                <span>{mode === "competitor" ? "可导入竞品" : "有效评论行"}</span>
                <b>{preview.summary.imported_rows}</b>
              </div>
              <div className={styles.stat}>
                <span>{mode === "competitor" ? "已跳过行" : "聚类主题数"}</span>
                <b>
                  {mode === "competitor"
                    ? preview.summary.skipped_rows
                    : (preview.summary.group_count ?? preview.drafts.length)}
                </b>
              </div>
              <div className={styles.stat}>
                <span>诊断提示</span>
                <b>{preview.issues.length}</b>
              </div>
            </div>

            {preview.summary.truncated && (
              <p className={styles.warning}>
                原表数据行数超过当前上限（{maxRows} 行），已按前 {maxRows} 行截断预览；可调大「最大解析行数」（最高 500）后重新解析。
              </p>
            )}

            {/* Column Overrides */}
            <details className={styles.disclosure}>
              <summary>
                列映射（已自动识别 {Object.keys(preview.mapping).length} 列，可手动覆写）
              </summary>
              <div className={styles.disclosureBody}>
                <div className={styles.grid}>
                  {fields.map((field) => {
                    const effective =
                      columnOverrides[field.key] ?? preview.mapping[field.key] ?? "";
                    return (
                      <label key={field.key} className={styles.field}>
                        <span>
                          {field.label}
                          {field.required ? " *" : ""}
                        </span>
                        <select
                          value={effective}
                          onChange={(event) => {
                            const val = event.target.value;
                            setColumnOverrides((current) => ({
                              ...current,
                              [field.key]: val,
                            }));
                          }}
                        >
                          <option value="">不映射 / 留空</option>
                          {headersList.map((header) => (
                            <option key={header.column} value={header.title}>
                              第 {header.column} 列 · {header.title}
                            </option>
                          ))}
                        </select>
                      </label>
                    );
                  })}
                </div>
                <div className={styles.actions}>
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    disabled={previewing}
                    onClick={() => void runPreview()}
                  >
                    按新列映射重新预览
                  </Button>
                </div>
              </div>
            </details>

            {/* Competitor Parameter Dictionary Column Mapping */}
            {mode === "competitor" && (
              <details className={styles.disclosure} open={paramColumns.length > 0}>
                <summary>
                  品类规格参数列映射（已配置 {paramColumns.length} 项）
                </summary>
                <div className={styles.disclosureBody}>
                  {parameters.length === 0 ? (
                    <p className={styles.hint}>
                      当前品类还没有已发布的规格字典参数；可先在「规格字典」页发布参数，再将表格列映射为结构化规格指标。
                    </p>
                  ) : (
                    <>
                      <p className={styles.hint}>
                        将表格中的规格列（如最大气压、电池容量、重量）绑定到品类参数字典，导入后会自动呈现在竞品参数分布图与对标矩阵中。
                      </p>
                      {paramColumns.map((item, idx) => (
                        <div key={idx} className={styles.paramRow}>
                          <label className={styles.field}>
                            表格列
                            <select
                              value={item.column_name}
                              onChange={(event) =>
                                updateParamColumn(idx, { column_name: event.target.value })
                              }
                            >
                              {headersList.map((header) => (
                                <option key={header.column} value={header.title}>
                                  {header.title}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className={styles.field}>
                            品类规格参数
                            <select
                              value={item.parameter_id}
                              onChange={(event) =>
                                updateParamColumn(idx, { parameter_id: event.target.value })
                              }
                            >
                              {parameters.map((param) => (
                                <option key={param.parameter_id} value={param.parameter_id}>
                                  {param.name}
                                  {param.unit ? ` (${param.unit})` : ""}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className={styles.field}>
                            数据性质
                            <select
                              value={item.nature}
                              onChange={(event) =>
                                updateParamColumn(idx, {
                                  nature: event.target.value as MetricNature,
                                })
                              }
                            >
                              {METRIC_NATURES.map((n) => (
                                <option key={n.value} value={n.value}>
                                  {n.label}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className={styles.field}>
                            工况说明（可选）
                            <input
                              value={item.condition_note ?? ""}
                              placeholder="如 空载 / 常温"
                              onChange={(event) =>
                                updateParamColumn(idx, { condition_note: event.target.value })
                              }
                            />
                          </label>
                          <Button
                            type="button"
                            size="xs"
                            variant="ghost"
                            aria-label="删除参数列映射"
                            onClick={() => removeParamColumn(idx)}
                          >
                            <Trash aria-hidden="true" />
                          </Button>
                        </div>
                      ))}
                      <div className={styles.actions}>
                        <Button
                          type="button"
                          size="xs"
                          variant="outline"
                          onClick={addParamColumn}
                        >
                          <Plus aria-hidden="true" />
                          添加参数列映射
                        </Button>
                        {paramColumns.length > 0 && (
                          <Button
                            type="button"
                            size="xs"
                            disabled={previewing}
                            onClick={() => void runPreview()}
                          >
                            应用参数映射并重新预览
                          </Button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              </details>
            )}

            {/* Diagnostics / Issues */}
            {preview.issues.length > 0 && (
              <details className={styles.disclosure} open={preview.issues.length <= 6}>
                <summary>
                  解析诊断提示 · {preview.issues.length} 项（无法解析的字段均保留为空，零捏造）
                </summary>
                <div className={styles.disclosureBody}>
                  <ul className={styles.issues}>
                    {preview.issues.map((issue, idx) => (
                      <li key={idx}>
                        {issue.locator && <span className={styles.locator}>{issue.locator}</span>}
                        {issue.message}
                      </li>
                    ))}
                  </ul>
                </div>
              </details>
            )}

            {/* Drafts Preview Table / Cards */}
            {preview.drafts.length === 0 ? (
              <p className={styles.hint}>
                本次解析未产出可导入的记录。请检查表头行号、列映射或原表内容后重试。
              </p>
            ) : mode === "competitor" ? (
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>
                        <input
                          type="checkbox"
                          aria-label="全选竞品草稿"
                          checked={
                            preview.drafts.some((_, idx) => rowStatus[idx]?.state !== "saved") &&
                            preview.drafts.every(
                              (_, idx) => rowStatus[idx]?.state === "saved" || selectedDrafts[idx],
                            )
                          }
                          disabled={committing || allSaved}
                          onChange={(event) => toggleAllDrafts(event.target.checked)}
                        />
                      </th>
                      <th>原件定位</th>
                      <th>品牌 / 型号</th>
                      <th>报价与口径</th>
                      <th>规格参数</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.drafts.map((draft, idx) => {
                      const row = preview.rows[idx] as MarketImportCompetitorRow | undefined;
                      const status = rowStatus[idx] ?? { state: "idle" };
                      const prices = Array.isArray(draft.content.prices)
                        ? (draft.content.prices as Record<string, unknown>[])
                        : [];
                      const firstPrice = prices[0];
                      const obs = text(draft.content.observation);
                      return (
                        <tr key={idx}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`选择 ${draftTitle(draft)}`}
                              checked={!!selectedDrafts[idx]}
                              disabled={committing || status.state === "saved"}
                              onChange={(event) => {
                                setSelectedDrafts((current) => ({
                                  ...current,
                                  [idx]: event.target.checked,
                                }));
                                setConfirmReady(false);
                              }}
                            />
                          </td>
                          <td className={styles.mono}>{row?.locator ?? `第 ${idx + 1} 项`}</td>
                          <td>
                            <strong>
                              {text(draft.content.brand)} · {text(draft.content.model)}
                            </strong>
                            {obs && <div className={styles.hint}>{obs}</div>}
                          </td>
                          <td className={styles.mono}>
                            {firstPrice ? (
                              <>
                                {text(firstPrice.amount)}{" "}
                                {text(firstPrice.currency, "币种未知")}
                                <div className={styles.hint}>
                                  {text(firstPrice.observed_on, "日期未知")}
                                  {firstPrice.channel ? ` · ${text(firstPrice.channel)}` : ""}
                                </div>
                              </>
                            ) : (
                              <span className={styles.hint}>价格未提供（保留为空）</span>
                            )}
                          </td>
                          <td className={styles.mono}>
                            {row?.metrics_count ?? 0} 项
                          </td>
                          <td>
                            {status.state === "saved" ? (
                              <span className={styles.badge} data-tone="ok">
                                <CheckCircle size={12} aria-hidden="true" />
                                已保存 v{status.version}
                              </span>
                            ) : status.state === "previewed" ? (
                              <span className={styles.badge} data-tone="warn">
                                待确认
                              </span>
                            ) : status.state === "saving" ? (
                              <span className={styles.badge}>写入中…</span>
                            ) : status.state === "error" ? (
                              <span className={styles.badge} data-tone="err" title={status.message}>
                                <WarningCircle size={12} aria-hidden="true" />
                                {status.message}
                              </span>
                            ) : (
                              <span className={styles.badge}>待核对</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className={styles.voiceList}>
                <div className={styles.actions}>
                  <label className={styles.hint}>
                    <input
                      type="checkbox"
                      style={{ marginRight: 6 }}
                      checked={
                        preview.drafts.some((_, idx) => rowStatus[idx]?.state !== "saved") &&
                        preview.drafts.every(
                          (_, idx) => rowStatus[idx]?.state === "saved" || selectedDrafts[idx],
                        )
                      }
                      disabled={committing || allSaved}
                      onChange={(event) => toggleAllDrafts(event.target.checked)}
                    />
                    全选用户声音分组
                  </label>
                </div>
                {preview.drafts.map((draft, idx) => {
                  const group = preview.summary.groups?.[idx];
                  const status = rowStatus[idx] ?? { state: "idle" };
                  const refs = Array.isArray(draft.content.representative_refs)
                    ? (draft.content.representative_refs as { line?: number; quote?: string }[])
                    : [];
                  return (
                    <article key={idx} className={styles.voiceCard}>
                      <div className={styles.voiceHead}>
                        <input
                          type="checkbox"
                          aria-label={`选择 ${draftTitle(draft)}`}
                          checked={!!selectedDrafts[idx]}
                          disabled={committing || status.state === "saved"}
                          onChange={(event) => {
                            setSelectedDrafts((current) => ({
                              ...current,
                              [idx]: event.target.checked,
                            }));
                            setConfirmReady(false);
                          }}
                        />
                        <strong>{text(draft.content.label, "未分类用户反馈")}</strong>
                        <span className={styles.badge}>
                          {text(draft.content.source_platform, "平台未登记")}
                        </span>
                        {status.state === "saved" ? (
                          <span className={styles.badge} data-tone="ok">
                            <CheckCircle size={12} aria-hidden="true" />
                            已保存 v{status.version}
                          </span>
                        ) : status.state === "previewed" ? (
                          <span className={styles.badge} data-tone="warn">
                            待确认
                          </span>
                        ) : status.state === "saving" ? (
                          <span className={styles.badge}>写入中…</span>
                        ) : status.state === "error" ? (
                          <span className={styles.badge} data-tone="err">
                            <WarningCircle size={12} aria-hidden="true" />
                            {status.message}
                          </span>
                        ) : (
                          <span className={styles.badge}>待核对</span>
                        )}
                      </div>
                      <div className={styles.voiceMeta}>
                        <span>样本 {group?.sample_size ?? refs.length} 条</span>
                        {group?.avg_rating && (
                          <span>
                            均分 {group.avg_rating}（{group.rated_count} 条有评分）
                          </span>
                        )}
                        <span>保留原声引文 {refs.length} 条</span>
                      </div>
                      {refs.length > 0 && (
                        <details>
                          <summary className={styles.hint} style={{ cursor: "pointer" }}>
                            查看代表性原声引文（{refs.length}）
                          </summary>
                          <ul className={styles.quotes}>
                            {refs.slice(0, 6).map((ref, rIdx) => (
                              <li key={rIdx}>
                                {ref.line ? (
                                  <span className={styles.locator}>line:{ref.line}</span>
                                ) : null}
                                {ref.quote}
                              </li>
                            ))}
                            {refs.length > 6 && (
                              <li>另有 {refs.length - 6} 条引文将随本组一并保存。</li>
                            )}
                          </ul>
                        </details>
                      )}
                    </article>
                  );
                })}
              </div>
            )}

            {/* Confirmation Step */}
            {preview.drafts.length > 0 && (
              <>
                {confirmReady && previewedCount > 0 ? (
                  <div className={styles.confirmBox} role="region" aria-label="确认写入品类资料库">
                    <h4>一次确认：写入「{categoryName}」共享资料库</h4>
                    <p>
                      {confirmEffect} 本次将保存 {previewedCount} 条已通过服务器核对的
                      {mode === "competitor" ? "竞品" : "用户声音"}记录，并附带原件精确行号引用。
                    </p>
                    <div className={styles.actions}>
                      <Button
                        type="button"
                        size="sm"
                        disabled={committing}
                        onClick={() => void commitSelected()}
                      >
                        {committing
                          ? progressText || "正在写入…"
                          : `确认写入 ${previewedCount} 条记录`}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={committing}
                        onClick={() => setConfirmReady(false)}
                      >
                        返回修改勾选
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className={styles.actions}>
                    <Button
                      type="button"
                      size="sm"
                      disabled={
                        committing ||
                        privateBlocked ||
                        actionableIndices.length === 0
                      }
                      onClick={() => void prepareConfirmation()}
                    >
                      {committing
                        ? progressText || "正在核对…"
                        : `核对并保存已选 ${actionableIndices.length} 条`}
                    </Button>
                    {savedTotal > 0 && (
                      <span className={styles.hint}>本轮已保存 {savedTotal} 条</span>
                    )}
                    <span className={styles.spacer} />
                    <Button type="button" size="sm" variant="ghost" onClick={onClose}>
                      {allSaved ? "完成并关闭" : "关闭"}
                    </Button>
                  </div>
                )}
              </>
            )}
          </section>
        )}
      </div>
    </DetailSheet>
  );
}
