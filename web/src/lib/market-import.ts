import type { CategoryParameter, MaterialCommand, MaterialRef } from "./category-materials";
import type { PaiInputSource } from "./pai-sources";

export type MarketImportMode = "competitor" | "voice";
export type MetricNature = "measured" | "claimed" | "inferred" | "unknown";

export type ParameterColumnMap = {
  column_name: string;
  parameter_id: string;
  unit: string | null;
  condition_note: string | null;
  nature: MetricNature;
};

export type MarketImportPreviewRequest = {
  artifact_id: string;
  expected_revision: number;
  mode: MarketImportMode;
  sheet: string | null;
  header_row: number | null;
  column_overrides: Record<string, string>;
  parameter_columns: ParameterColumnMap[];
  default_region: string | null;
  default_channel: string | null;
  default_currency: string | null;
  default_observed_on: string | null;
  max_rows: number;
};

export type MarketImportIssue = {
  code: string;
  row?: number;
  locator?: string;
  column_name?: string;
  message: string;
};

export type MarketImportCompetitorRow = {
  row: number;
  locator: string;
  brand: string;
  model: string;
  price: string | null;
  currency: string | null;
  metrics_count: number;
};

export type MarketImportVoiceRow = {
  row: number;
  locator: string;
  label: string;
  platform: string;
  rating: string | null;
  date: string | null;
  model: string | null;
};

export type MarketImportVoiceGroup = {
  label: string;
  source_platform: string;
  sample_size: number;
  rated_count: number;
  avg_rating: string | null;
};

export type MarketImportDraft = {
  kind: "competitor" | "voice";
  content: Record<string, unknown>;
  regions: string[];
  source_refs: MaterialRef[];
};

export type MarketImportPreviewResponse = {
  converter: string;
  mode: MarketImportMode;
  format?: "csv" | "xlsx";
  sheets?: string[];
  source_visibility?: string | null;
  artifact_id: string;
  artifact_revision: number;
  sheet: string | null;
  header_row: number;
  headers: Record<string, string>;
  mapping: Record<string, string>;
  rows: (MarketImportCompetitorRow | MarketImportVoiceRow)[];
  drafts: MarketImportDraft[];
  issues: MarketImportIssue[];
  summary: {
    total_rows: number;
    imported_rows: number;
    skipped_rows: number;
    truncated: boolean;
    group_count?: number;
    groups?: MarketImportVoiceGroup[];
  };
};

export type FieldSpec = { key: string; label: string; required?: boolean };

export const COMPETITOR_FIELDS: readonly FieldSpec[] = [
  { key: "brand", label: "品牌", required: true },
  { key: "model", label: "型号 / 商品名", required: true },
  { key: "price", label: "价格" },
  { key: "currency", label: "币种" },
  { key: "region", label: "地区 / 站点" },
  { key: "channel", label: "渠道 / 平台" },
  { key: "observed_on", label: "采集日期" },
  { key: "price_type", label: "价格类型" },
  { key: "rating", label: "评分" },
  { key: "review_count", label: "评论数" },
  { key: "monthly_sales", label: "月销量" },
  { key: "notes", label: "备注 / 卖点" },
];

export const VOICE_FIELDS: readonly FieldSpec[] = [
  { key: "quote", label: "评论正文 / 原声", required: true },
  { key: "label", label: "主题 / 痛点分类" },
  { key: "platform", label: "来源平台" },
  { key: "rating", label: "评分 / 星级" },
  { key: "date", label: "评论日期" },
  { key: "model", label: "关联型号" },
];

export const METRIC_NATURES: readonly { value: MetricNature; label: string }[] = [
  { value: "claimed", label: "宣传" },
  { value: "measured", label: "实测" },
  { value: "inferred", label: "推断" },
  { value: "unknown", label: "未知" },
];

export const MARKET_IMPORT_MAX_ROWS = 500;
export const MARKET_TABLE_ACCEPT = ".csv,.xlsx";

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const clean = (value: string | null | undefined): string | null => {
  const trimmed = value?.trim() ?? "";
  return trimmed ? trimmed : null;
};

export function isMarketTableFilename(filename: string): boolean {
  return /\.(csv|xlsx)$/i.test(filename.trim());
}

/** Category-level CSV/XLSX originals split into ready-to-preview vs pending/unavailable. */
export function partitionMarketSources(sources: readonly PaiInputSource[]): {
  ready: PaiInputSource[];
  pending: PaiInputSource[];
} {
  const ready: PaiInputSource[] = [];
  const pending: PaiInputSource[] = [];
  for (const item of sources) {
    if (item.product_id !== null || !item.original) continue;
    if (!isMarketTableFilename(item.original.filename)) continue;
    if (item.availability.available && item.original.parse_status === "parsed") {
      ready.push(item);
    } else {
      pending.push(item);
    }
  }
  return { ready, pending };
}

export function orderedHeaders(headers: Record<string, string>): { column: string; title: string }[] {
  return Object.entries(headers)
    .sort(([a], [b]) => Number(a) - Number(b))
    .map(([column, title]) => ({ column, title }));
}

export function buildMarketImportRequest(input: {
  artifactId: string;
  artifactRevision: number;
  mode: MarketImportMode;
  sheet?: string | null;
  headerRow?: number | null;
  columnOverrides?: Record<string, string>;
  parameterColumns?: ParameterColumnMap[];
  defaultRegion?: string | null;
  defaultChannel?: string | null;
  defaultCurrency?: string | null;
  defaultObservedOn?: string | null;
  maxRows?: number;
}): MarketImportPreviewRequest {
  const overrides: Record<string, string> = {};
  for (const [field, header] of Object.entries(input.columnOverrides ?? {})) {
    const trimmed = header.trim();
    if (trimmed) overrides[field] = trimmed;
  }
  const parameterColumns =
    input.mode === "competitor"
      ? (input.parameterColumns ?? [])
          .filter((item) => item.column_name.trim() && item.parameter_id.trim())
          .map((item) => ({
            column_name: item.column_name.trim(),
            parameter_id: item.parameter_id.trim(),
            unit: clean(item.unit),
            condition_note: clean(item.condition_note),
            nature: item.nature,
          }))
      : [];
  const rawMax = Number(input.maxRows ?? 100);
  const maxRows =
    Number.isInteger(rawMax) && rawMax >= 1 && rawMax <= MARKET_IMPORT_MAX_ROWS ? rawMax : 100;
  const headerRow =
    input.headerRow !== null &&
    input.headerRow !== undefined &&
    Number.isInteger(input.headerRow) &&
    input.headerRow > 0
      ? input.headerRow
      : null;

  return {
    artifact_id: input.artifactId,
    expected_revision: input.artifactRevision,
    mode: input.mode,
    sheet: clean(input.sheet),
    header_row: headerRow,
    column_overrides: overrides,
    parameter_columns: parameterColumns,
    default_region: clean(input.defaultRegion),
    default_channel: clean(input.defaultChannel),
    default_currency: clean(input.defaultCurrency)?.toUpperCase() ?? null,
    default_observed_on: clean(input.defaultObservedOn),
    max_rows: maxRows,
  };
}

export function isValidMarketPreview(value: unknown): value is MarketImportPreviewResponse {
  if (!record(value)) return false;
  if (
    typeof value.converter !== "string" ||
    (value.mode !== "competitor" && value.mode !== "voice") ||
    typeof value.artifact_id !== "string" ||
    typeof value.artifact_revision !== "number" ||
    typeof value.header_row !== "number" ||
    !record(value.headers) ||
    !record(value.mapping) ||
    !Array.isArray(value.rows) ||
    !Array.isArray(value.drafts) ||
    !Array.isArray(value.issues) ||
    !record(value.summary)
  ) {
    return false;
  }
  const summary = value.summary;
  return (
    typeof summary.total_rows === "number" &&
    typeof summary.imported_rows === "number" &&
    typeof summary.skipped_rows === "number" &&
    typeof summary.truncated === "boolean"
  );
}

/** Build a human-confirmed category.knowledge.add command for one deterministic draft. */
export function buildMarketDraftCommand(
  categoryId: string,
  categoryRevision: number,
  draft: MarketImportDraft,
): MaterialCommand {
  return {
    command_id: crypto.randomUUID(),
    idempotency_key: crypto.randomUUID(),
    category_id: categoryId,
    product_id: null,
    operation: "category.knowledge.add",
    expected_revision: categoryRevision,
    source_read_set: [],
    payload: {
      kind: draft.kind,
      content: structuredClone(draft.content),
      regions: [...draft.regions],
      source_refs: structuredClone(draft.source_refs),
      supersedes: null,
    },
  };
}

export function draftTitle(draft: MarketImportDraft): string {
  if (draft.kind === "competitor") {
    const brand = typeof draft.content.brand === "string" ? draft.content.brand : "";
    const model = typeof draft.content.model === "string" ? draft.content.model : "";
    return `${brand} ${model}`.trim() || "未命名竞品";
  }
  const label = typeof draft.content.label === "string" ? draft.content.label : "未分类用户反馈";
  const platform =
    typeof draft.content.source_platform === "string" ? draft.content.source_platform : "";
  return platform ? `${label} · ${platform}` : label;
}

export function parameterUnitFor(
  parameters: readonly CategoryParameter[],
  parameterId: string,
): string | null {
  return parameters.find((item) => item.parameter_id === parameterId)?.unit ?? null;
}
