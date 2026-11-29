"""Deterministic CSV/XLSX competitor & voice table importer (P212).

Mirrors bom_import.py: reads only an already-uploaded, virus-scanned, isolated-parsed
Artifact and its cell/line locator map — never raw file bytes. Zero LLM conversion;
unknown/unparseable numbers or dates stay null with exact cell/line diagnostics.
Outputs verified category.knowledge.add candidate payloads ready for T1 confirmation.
"""

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from pdos_next.core.schema_base import StrictModel
from pdos_next.domain.builds.configurations.bom_import import (
    HEADER_SCAN_ROWS,
    XLSX,
    Table,
    _csv_table,
    _xlsx_table,
)
from pdos_next.errors import DomainError

CONVERTER = "market-import.v1"
MAX_ROWS = 500
_NORMALISE = re.compile(r"[\s_\-.:：()（）\[\]【】/]+")
_CURRENCY_SYMBOLS = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "CNY", "￥": "CNY"}
_DATE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")

COMPETITOR_SYNONYMS: dict[str, tuple[str, ...]] = {
    "brand": ("品牌", "品牌名", "厂商", "brand", "manufacturer", "maker"),
    "model": (
        "型号",
        "产品型号",
        "品名",
        "产品名",
        "标题",
        "商品名",
        "model",
        "sku",
        "asin",
        "product",
        "productname",
        "title",
    ),
    "price": ("价格", "售价", "零售价", "当前价", "price", "retailprice", "saleprice"),
    "currency": ("币种", "货币", "currency"),
    "region": ("地区", "站点", "市场", "国家", "region", "market", "marketplace", "country"),
    "channel": ("渠道", "平台", "来源平台", "店铺", "channel", "platform", "store"),
    "observed_on": (
        "采集日期",
        "观察日期",
        "抓取日期",
        "日期",
        "date",
        "observedon",
        "collectedon",
        "crawldate",
    ),
    "price_type": ("价格类型", "是否促销", "促销", "pricetype", "promo"),
    "rating": ("评分", "星级", "平均分", "rating", "stars", "score"),
    "review_count": ("评论数", "评价数", "评分数", "reviews", "reviewcount", "ratingcount"),
    "monthly_sales": ("月销量", "销量", "预估月销", "monthlysales", "sales", "units"),
    "notes": ("备注", "卖点", "特点", "摘要", "说明", "notes", "note", "highlights", "summary"),
}

VOICE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "quote": (
        "评论内容",
        "评论正文",
        "评价内容",
        "原文",
        "原声",
        "反馈内容",
        "内容",
        "review",
        "reviewtext",
        "comment",
        "body",
        "text",
        "content",
        "quote",
    ),
    "label": ("主题", "痛点", "分类", "标签", "问题分类", "theme", "label", "category", "topic"),
    "rating": ("评分", "星级", "rating", "stars", "score"),
    "platform": ("平台", "渠道", "来源", "站点", "platform", "source", "channel"),
    "date": ("评论日期", "日期", "时间", "date", "reviewdate", "createdat"),
    "model": ("型号", "产品", "商品", "asin", "sku", "model", "product"),
}


def _norm(text: str) -> str:
    return _NORMALISE.sub("", text.strip().casefold())


COMPETITOR_LOOKUP = {
    _norm(word): key for key, words in COMPETITOR_SYNONYMS.items() for word in words
}
VOICE_LOOKUP = {_norm(word): key for key, words in VOICE_SYNONYMS.items() for word in words}


class ParameterColumnMap(StrictModel):
    column_name: str = Field(min_length=1, max_length=200)
    parameter_id: UUID
    unit: str | None = None
    condition_note: str | None = None
    nature: Literal["measured", "claimed", "inferred", "unknown"] = "claimed"


class MarketImportPreviewInput(StrictModel):
    artifact_id: UUID
    expected_revision: int = Field(gt=0)
    mode: Literal["competitor", "voice"]
    sheet: str | None = None
    header_row: int | None = Field(default=None, gt=0)
    column_overrides: dict[str, str] = Field(default_factory=dict)
    parameter_columns: list[ParameterColumnMap] = Field(default_factory=list, max_length=20)
    default_region: str | None = None
    default_channel: str | None = None
    default_currency: str | None = None
    default_observed_on: str | None = None
    max_rows: int = Field(default=100, ge=1, le=MAX_ROWS)


def _column_letter(index: int) -> str:
    result = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result.append(chr(65 + rem))
    return "".join(reversed(result))


def _cell_locator(table: Table, sheet: str | None, row_num: int, col_num: int | None) -> str:
    if table.format == "xlsx" and sheet is not None and col_num is not None:
        return f"cell:[{sheet!r},{_column_letter(col_num)}{row_num}]"
    return f"line:{row_num}"


def _parse_price(raw: str, default_currency: str | None) -> tuple[Decimal | None, str | None]:
    text = raw.strip()
    if not text or text in {"-", "/", "N/A", "n/a", "未知", "无"}:
        return None, default_currency
    currency = default_currency
    for sym, code in _CURRENCY_SYMBOLS.items():
        if sym in text:
            currency = code
            text = text.replace(sym, "")
    for code in ("USD", "EUR", "GBP", "CNY", "RMB", "JPY"):
        if code in text.upper():
            currency = "CNY" if code == "RMB" else code
            text = re.sub(code, "", text, flags=re.I)
    cleaned = text.replace(",", "").strip()
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None, currency
    if not value.is_finite() or value < 0:
        return None, currency
    return value, currency


def _parse_date(raw: str | None) -> str | None:
    if not raw:
        return None
    match = _DATE_RE.match(raw.strip())
    if not match:
        return None
    year, month, day = map(int, match.groups())
    if not (1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def _parse_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.strip().replace(",", "")
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1].strip()
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _parse_price_type(raw: str | None) -> Literal["retail", "promo", "unknown"]:
    if not raw:
        return "retail"
    low = raw.strip().casefold()
    if low in {"promo", "促销", "活动价", "秒杀", "deal", "discount", "是", "yes", "true"}:
        return "promo"
    if low in {"retail", "日常", "日常价", "原价", "常规", "否", "no", "false"}:
        return "retail"
    return "unknown"


def _detect_header(rows: dict, lookup: dict[str, str], forced_row: int | None) -> int | None:
    if forced_row is not None:
        return forced_row if forced_row in rows else None
    best_row, best_hits = None, 0
    for row_num in sorted(rows)[:HEADER_SCAN_ROWS]:
        hits = {
            lookup[_norm(cell.text)]
            for cell in rows[row_num].values()
            if _norm(cell.text) in lookup
        }
        if len(hits) > best_hits:
            best_row, best_hits = row_num, len(hits)
    return best_row if best_hits >= 1 else None


def _build_mapping(
    header_cells: dict, lookup: dict[str, str], overrides: dict[str, str]
) -> tuple[dict[str, int], dict[int, str]]:
    headers = {col: cell.text.strip() for col, cell in sorted(header_cells.items())}
    mapping: dict[str, int] = {}
    for col, title in headers.items():
        field = lookup.get(_norm(title))
        if field and field not in mapping:
            mapping[field] = col
    norm_headers = {_norm(title): col for col, title in headers.items()}
    for field, target_header in overrides.items():
        col = norm_headers.get(_norm(target_header))
        if col is not None:
            mapping[field] = col
    return mapping, headers


def _verbatim_quote(cell_text: str, raw_lines: list[str] | None, line_no: int) -> str:
    """Return a non-empty verbatim substring guaranteed to match lines[line_no - 1]."""
    candidate = next(
        (part.strip() for part in cell_text.splitlines() if part.strip()),
        cell_text.strip(),
    )[:500]
    if raw_lines is not None and 1 <= line_no <= len(raw_lines):
        raw_line = raw_lines[line_no - 1]
        if candidate and candidate in raw_line:
            return candidate
        fallback = raw_line[:500].strip()
        if fallback and fallback in raw_line:
            return fallback
        return raw_line[:500]
    return candidate


def _row_ref(
    artifact_id: UUID,
    artifact_revision: int,
    line: int,
    quote: str,
    raw_lines: list[str] | None = None,
) -> dict:
    return {
        "type": "artifact",
        "id": str(artifact_id),
        "version": artifact_revision,
        "line": line,
        "quote": _verbatim_quote(quote, raw_lines, line),
    }


def parse_market_table(
    table: Table,
    *,
    mode: Literal["competitor", "voice"],
    sheet: str | None = None,
    header_row: int | None = None,
    column_overrides: dict[str, str] | None = None,
    parameter_columns: list[dict] | None = None,
    default_region: str | None = None,
    default_channel: str | None = None,
    default_currency: str | None = None,
    default_observed_on: str | None = None,
    max_rows: int = 100,
    raw_lines: list[str] | None = None,
    source_visibility: str | None = None,
) -> dict:
    """Pure deterministic conversion from a parsed Table into preview rows & KnowledgeAdd drafts."""
    selected_sheet = sheet if sheet in table.cells else (table.sheets[0] if table.sheets else None)
    if selected_sheet not in table.cells:
        raise DomainError("EMPTY_CONTENT", "指定工作表不存在或没有单元格。", 422)
    rows = table.cells[selected_sheet]
    lookup = COMPETITOR_LOOKUP if mode == "competitor" else VOICE_LOOKUP
    hdr_num = _detect_header(rows, lookup, header_row)
    if hdr_num is None:
        raise DomainError("VALIDATION_FAILED", "未识别到可导入的表头行，请指定 header_row。", 422)

    mapping, headers = _build_mapping(rows[hdr_num], lookup, column_overrides or {})
    issues = list(table.issues)
    data_row_nums = [r for r in sorted(rows) if r > hdr_num]
    truncated = len(data_row_nums) > max_rows
    data_row_nums = data_row_nums[:max_rows]

    norm_headers = {_norm(title): col for col, title in headers.items()}
    param_cols = []
    for item in parameter_columns or ():
        col = norm_headers.get(_norm(item["column_name"]))
        if col is None:
            issues.append(
                {
                    "code": "parameter_column_not_found",
                    "column_name": item["column_name"],
                    "message": f"未在表头中找到参数列 {item['column_name']!r}。",
                }
            )
            continue
        param_cols.append({**item, "col": col})

    def cell_val(row_cells, field):
        col = mapping.get(field)
        return row_cells.get(col) if col is not None else None

    if mode == "competitor":
        parsed_rows, drafts = [], []
        for row_num in data_row_nums:
            row_cells = rows[row_num]
            brand_cell = cell_val(row_cells, "brand")
            model_cell = cell_val(row_cells, "model")
            brand = brand_cell.text.strip() if brand_cell else ""
            model = model_cell.text.strip() if model_cell else ""
            if not brand or not model:
                issues.append(
                    {
                        "code": "missing_identity",
                        "row": row_num,
                        "locator": _cell_locator(
                            table, selected_sheet, row_num, mapping.get("model")
                        ),
                        "message": f"第 {row_num} 行缺少品牌或型号，已跳过，不捏造身份。",
                    }
                )
                continue
            row_quote = (
                raw_lines[model_cell.line - 1].strip()
                if table.format == "csv"
                and raw_lines is not None
                and 1 <= model_cell.line <= len(raw_lines)
                and raw_lines[model_cell.line - 1].strip()
                else model_cell.text.strip()
            )
            ref = _row_ref(
                table.artifact_id, table.artifact_revision, model_cell.line, row_quote, raw_lines
            )

            prices = []
            price_cell = cell_val(row_cells, "price")
            currency_cell = cell_val(row_cells, "currency")
            region_cell = cell_val(row_cells, "region")
            channel_cell = cell_val(row_cells, "channel")
            date_cell = cell_val(row_cells, "observed_on")
            ptype_cell = cell_val(row_cells, "price_type")

            cur_hint = (
                (currency_cell.text.strip().upper() if currency_cell else None) or default_currency
            )
            region = (region_cell.text.strip() if region_cell else None) or default_region
            channel = (channel_cell.text.strip() if channel_cell else None) or default_channel
            observed_on = _parse_date(date_cell.text if date_cell else None) or _parse_date(
                default_observed_on
            )
            if date_cell and _parse_date(date_cell.text) is None:
                issues.append(
                    {
                        "code": "invalid_date",
                        "row": row_num,
                        "locator": _cell_locator(
                            table, selected_sheet, row_num, mapping.get("observed_on")
                        ),
                        "message": f"第 {row_num} 行日期无法解析，保留为空。",
                    }
                )
            if price_cell:
                amount, resolved_cur = _parse_price(price_cell.text, cur_hint)
                if amount is None:
                    issues.append(
                        {
                            "code": "invalid_price",
                            "row": row_num,
                            "locator": _cell_locator(
                                table, selected_sheet, row_num, mapping.get("price")
                            ),
                            "message": f"第 {row_num} 行价格无法解析，保留为空。",
                        }
                    )
                else:
                    price_type = _parse_price_type(ptype_cell.text if ptype_cell else None)
                    prices.append(
                        {
                            "amount": format(amount, "f"),
                            "currency": resolved_cur,
                            "observed_on": observed_on,
                            "price_type": price_type,
                            "includes_tax": None,
                            "includes_shipping": None,
                            "channel": channel,
                            "region": region,
                            "source_ref": _row_ref(
                                table.artifact_id,
                                table.artifact_revision,
                                price_cell.line,
                                price_cell.text,
                                raw_lines,
                            ),
                        }
                    )

            metrics = []
            for pcol in param_cols:
                pcell = row_cells.get(pcol["col"])
                if not pcell or not pcell.text.strip():
                    continue
                dec = _parse_decimal(pcell.text)
                metrics.append(
                    {
                        "parameter_id": str(pcol["parameter_id"]),
                        "parameter_version": int(pcol["parameter_version"]),
                        "value": format(dec, "f") if dec is not None else pcell.text.strip(),
                        "unit": pcol.get("unit"),
                        "condition_note": pcol.get("condition_note"),
                        "nature": pcol.get("nature", "claimed"),
                        "source_ref": _row_ref(
                            table.artifact_id,
                            table.artifact_revision,
                            pcell.line,
                            pcell.text,
                            raw_lines,
                        ),
                    }
                )

            obs_parts = []
            for label_zh, fkey in (
                ("评分", "rating"),
                ("评论数", "review_count"),
                ("月销量", "monthly_sales"),
                ("备注", "notes"),
            ):
                c = cell_val(row_cells, fkey)
                if c and c.text.strip():
                    obs_parts.append(f"{label_zh}: {c.text.strip()}")

            content: dict = {
                "brand": brand,
                "model": model,
                "metrics": metrics,
                "features": [],
                "prices": prices,
            }
            if obs_parts:
                content["observation"] = "; ".join(obs_parts)[:1000]
            draft = {
                "kind": "competitor",
                "content": content,
                "regions": [region] if region else [],
                "source_refs": [ref],
            }
            parsed_rows.append(
                {
                    "row": row_num,
                    "locator": _cell_locator(table, selected_sheet, row_num, mapping.get("model")),
                    "brand": brand,
                    "model": model,
                    "price": prices[0]["amount"] if prices else None,
                    "currency": prices[0]["currency"] if prices else cur_hint,
                    "metrics_count": len(metrics),
                }
            )
            drafts.append(draft)
        return {
            "converter": CONVERTER,
            "mode": mode,
            "format": table.format,
            "sheets": [s for s in table.sheets if s is not None],
            "source_visibility": source_visibility,
            "artifact_id": str(table.artifact_id),
            "artifact_revision": table.artifact_revision,
            "sheet": selected_sheet,
            "header_row": hdr_num,
            "headers": headers,
            "mapping": {k: headers[v] for k, v in mapping.items()},
            "rows": parsed_rows,
            "drafts": drafts,
            "issues": issues,
            "summary": {
                "total_rows": len(data_row_nums),
                "imported_rows": len(drafts),
                "skipped_rows": len(data_row_nums) - len(drafts),
                "truncated": truncated,
            },
        }

    # mode == "voice"
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    parsed_rows = []
    for row_num in data_row_nums:
        row_cells = rows[row_num]
        qcell = cell_val(row_cells, "quote")
        quote = qcell.text.strip() if qcell else ""
        if not quote:
            issues.append(
                {
                    "code": "missing_quote",
                    "row": row_num,
                    "locator": _cell_locator(table, selected_sheet, row_num, mapping.get("quote")),
                    "message": f"第 {row_num} 行缺少评论原文，已跳过。",
                }
            )
            continue
        lcell = cell_val(row_cells, "label")
        pcell = cell_val(row_cells, "platform")
        rcell = cell_val(row_cells, "rating")
        dcell = cell_val(row_cells, "date")
        mcell = cell_val(row_cells, "model")

        label = (lcell.text.strip() if lcell and lcell.text.strip() else "未分类用户反馈")
        platform = (
            pcell.text.strip()
            if pcell and pcell.text.strip()
            else (default_channel or "imported_reviews")
        )
        rating = _parse_decimal(rcell.text if rcell else None)
        if rcell and rating is None:
            issues.append(
                {
                    "code": "invalid_rating",
                    "row": row_num,
                    "locator": _cell_locator(table, selected_sheet, row_num, mapping.get("rating")),
                    "message": f"第 {row_num} 行评分无法解析，保留为空。",
                }
            )
        ref = _row_ref(table.artifact_id, table.artifact_revision, qcell.line, quote, raw_lines)
        entry = {
            "row": row_num,
            "locator": _cell_locator(table, selected_sheet, row_num, mapping.get("quote")),
            "label": label,
            "platform": platform,
            "rating": format(rating, "f") if rating is not None else None,
            "date": _parse_date(dcell.text if dcell else None),
            "model": mcell.text.strip() if mcell and mcell.text.strip() else None,
            "ref": ref,
        }
        grouped[(label, platform)].append(entry)
        parsed_rows.append({k: v for k, v in entry.items() if k != "ref"})

    drafts = []
    group_stats = []
    for (label, platform), items in sorted(grouped.items()):
        refs = [item["ref"] for item in items]
        ratings = [Decimal(item["rating"]) for item in items if item["rating"] is not None]
        drafts.append(
            {
                "kind": "voice",
                "content": {
                    "label": label,
                    "representative_refs": refs[:20],
                    "source_platform": platform,
                },
                "regions": [default_region] if default_region else [],
                "source_refs": refs[:20],
            }
        )
        group_stats.append(
            {
                "label": label,
                "source_platform": platform,
                "sample_size": len(items),
                "rated_count": len(ratings),
                "avg_rating": (
                    format((sum(ratings) / Decimal(len(ratings))).quantize(Decimal("0.01")), "f")
                    if ratings
                    else None
                ),
            }
        )
    return {
        "converter": CONVERTER,
        "mode": mode,
        "format": table.format,
        "sheets": [s for s in table.sheets if s is not None],
        "source_visibility": source_visibility,
        "artifact_id": str(table.artifact_id),
        "artifact_revision": table.artifact_revision,
        "sheet": selected_sheet,
        "header_row": hdr_num,
        "headers": headers,
        "mapping": {k: headers[v] for k, v in mapping.items()},
        "rows": parsed_rows,
        "drafts": drafts,
        "issues": issues,
        "summary": {
            "total_rows": len(data_row_nums),
            "imported_rows": len(parsed_rows),
            "skipped_rows": len(data_row_nums) - len(parsed_rows),
            "group_count": len(drafts),
            "groups": group_stats,
            "truncated": truncated,
        },
    }


def _read_category_table_with_meta(
    session, ctx, artifact_id: UUID, expected_revision: int
) -> tuple[Table, list[str], str]:
    """Read a category-visible uploaded CSV/XLSX original through ACL and security checks."""
    from pdos_next.core.service import source_for
    from pdos_next.originals.access import require_original
    from pdos_next.originals.security import require_safe

    artifact = source_for(session, ctx, None, artifact_id, expected_revision)
    if artifact.revision != expected_revision:
        raise DomainError("SOURCE_STALE", "导入原件的派生资料已有新版本，请重新选择。")
    if artifact.original_id is None:
        raise DomainError(
            "ORIGINAL_REQUIRED", "市场表格导入须来自已上传的原件，手写资料不能替代。", 422
        )
    original = require_original(session, ctx, None, artifact.original_id)
    require_safe(session, ctx, original, lock=not session.info.get("read_snapshot", False))
    if original.status != "parsed":
        raise DomainError("SOURCE_UNAVAILABLE", "原件尚未形成可定位的解析结果。")
    lines = artifact.content.splitlines()
    if original.media_type == XLSX:
        table = _xlsx_table(lines, original.locator_map)
    elif original.media_type in {"text/plain", "text/csv"} and original.filename.lower().endswith(
        ".csv"
    ):
        table = _csv_table(lines)
    else:
        raise DomainError("UNSUPPORTED_MEDIA_TYPE", "市场表格导入只接受 XLSX 或 CSV 原件。", 422)
    if not any(table.cells.values()):
        raise DomainError("EMPTY_CONTENT", "原件没有可导入的单元格。", 422)
    table.artifact_id, table.artifact_revision = artifact.id, artifact.revision
    return table, lines, original.visibility


def read_category_table(session, ctx, artifact_id: UUID, expected_revision: int) -> Table:
    """Read a category-visible uploaded CSV/XLSX original through ACL and security checks."""
    table, _, _ = _read_category_table_with_meta(session, ctx, artifact_id, expected_revision)
    return table


def preview_market_import(session, ctx, payload: MarketImportPreviewInput) -> dict:
    from .category_models import ParameterCurrent, ParameterVersion

    table, raw_lines, source_visibility = _read_category_table_with_meta(
        session, ctx, payload.artifact_id, payload.expected_revision
    )
    resolved_params = []
    if payload.parameter_columns:
        current = {
            row.parameter_id: row.current_version
            for row in session.scalars(
                select(ParameterCurrent).where(ParameterCurrent.category_id == ctx.category_id)
            )
        }
        units = {
            (row.parameter_id, row.version): row.unit
            for row in session.scalars(
                select(ParameterVersion).where(
                    ParameterVersion.category_id == ctx.category_id,
                    ParameterVersion.parameter_id.in_(list(current)),
                )
            )
        } if current else {}
        for spec in payload.parameter_columns:
            version = current.get(spec.parameter_id)
            if version is None:
                raise DomainError(
                    "FORBIDDEN_SCOPE",
                    f"参数 {spec.parameter_id} 不属于当前品类的已发布参数字典。",
                    403,
                )
            canonical_unit = units.get((spec.parameter_id, version))
            resolved_unit = canonical_unit if spec.unit is None else spec.unit
            if resolved_unit != canonical_unit:
                raise DomainError("VALIDATION_FAILED", "单位与所引参数版本不一致。", 422)
            resolved_params.append(
                {
                    "column_name": spec.column_name,
                    "parameter_id": spec.parameter_id,
                    "parameter_version": version,
                    "unit": resolved_unit,
                    "condition_note": spec.condition_note,
                    "nature": spec.nature,
                }
            )
    return parse_market_table(
        table,
        mode=payload.mode,
        sheet=payload.sheet,
        header_row=payload.header_row,
        column_overrides=payload.column_overrides,
        parameter_columns=resolved_params,
        default_region=payload.default_region,
        default_channel=payload.default_channel,
        default_currency=payload.default_currency,
        default_observed_on=payload.default_observed_on,
        max_rows=payload.max_rows,
        raw_lines=raw_lines,
        source_visibility=source_visibility,
    )
