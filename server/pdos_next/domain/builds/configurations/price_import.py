"""F6 (D811): unit prices read from an uploaded XLSX/CSV for the cost form (READ only).

The same reader as the BOM import (bom_import.read_table): an uploaded, scanned and
parsed original, through the requester's current access. Columns are recognised by exact
header words only; the conversion is code, never a model guess. Each row keeps the line
its price cell sits on, so a price the person saves cites that very cell. Nothing is
written: the person reviews the rows in the cost form and saves them with the ordinary
cost command.
"""

import re
from decimal import Decimal
from uuid import UUID

from pydantic import Field

from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

from .bom_import import HEADER_SCAN_ROWS, _decimal, _norm, read_table

MAX_ROWS = 2000
IDENTITY_FIELDS = ("key", "internal_number", "erp_number", "name")
PRICE_FIELDS = ("unit_price", "unit_price_inclusive", "unit_price_exclusive")
SYNONYMS = {
    "key": ("行标识", "行号", "项次", "序号", "item", "itemno", "findnumber", "findno", "line"),
    "internal_number": (
        "内部研发编号", "研发编号", "内部编号", "物料编码", "物料编号", "料号", "零件号",
        "partnumber", "partno", "p/n", "pn", "internalnumber",
    ),
    "erp_number": ("erp料号", "erp编号", "erp编码", "erp", "erpnumber", "erpp/n"),
    "name": ("物料名称", "名称", "品名", "描述", "物料描述", "name", "partname", "description"),
    "unit_price": ("单价", "价格", "采购单价", "报价", "unitprice", "price", "unitcost"),
    "unit_price_inclusive": ("含税单价", "含税价", "含税价格", "pricewithtax", "grossprice"),
    "unit_price_exclusive": (
        "未税单价", "不含税单价", "不含税价", "未税价", "净价", "netprice", "pricewithouttax",
    ),
    "currency": ("币种", "货币", "币别", "currency", "ccy"),
    "price_unit": ("计价单位", "价格单位", "单位", "uom", "unit", "priceunit"),
    "denominator": ("计价数量", "每多少", "priceper", "perquantity", "priceqty"),
}
LOOKUP = {_norm(word): name for name, words in SYNONYMS.items() for word in words}
TAX = {
    "unit_price": "unknown",
    "unit_price_inclusive": "inclusive",
    "unit_price_exclusive": "exclusive",
}
CURRENCY_WORDS = {"人民币": "CNY", "rmb": "CNY", "元": "CNY", "美元": "USD", "us$": "USD",
                  "欧元": "EUR", "日元": "JPY", "港币": "HKD", "港元": "HKD"}


class PriceImportRequest(StrictModel):
    """READ request: read unit prices from one parsed original (not a command)."""

    artifact_id: UUID
    expected_revision: int = Field(ge=1)
    sheet: str | None = Field(default=None, min_length=1, max_length=200)
    header_row: int | None = Field(default=None, ge=1, le=100_000)


def _columns(header_cells):
    chosen, used = {}, set()
    for column in sorted(header_cells):
        name = LOOKUP.get(_norm(header_cells[column].text))
        if name and name not in used:
            used.add(name)
            chosen[name] = column
    return chosen


def _header(rows):
    best, best_score = None, 0
    for number in sorted(rows)[:HEADER_SCAN_ROWS]:
        found = set(_columns(rows[number]))
        score = len(found) if found & set(IDENTITY_FIELDS) and found & set(PRICE_FIELDS) else 0
        if score > best_score:
            best, best_score = number, score
    return best


def _currency(text):
    value = (text or "").strip()
    if not value:
        return None
    word = CURRENCY_WORDS.get(value.lower()) or CURRENCY_WORDS.get(value)
    if word:
        return word
    upper = value.upper()
    return upper if len(upper) == 3 and upper.isalpha() else None


THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def _price(text):
    cleaned = (text or "").strip()
    for mark in ("¥", "￥", "$", "€"):
        cleaned = cleaned.replace(mark, "")
    cleaned = cleaned.strip()
    # A comma is a thousands separator only in the standard grouping (1,280.50); anything
    # else (0,08) could be a decimal comma, so it is not guessed.
    if THOUSANDS.fullmatch(cleaned):
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned or "，" in cleaned:
        return None
    value = _decimal(cleaned) if cleaned else None
    if value is None or value < 0:
        return None
    return value


def inputs(s, ctx, product_id, request: PriceImportRequest) -> dict:
    from .service import _human

    _human(s, ctx, product_id)
    table = read_table(s, ctx, product_id, request.artifact_id, request.expected_revision)
    if table.format == "xlsx":
        sheet = request.sheet or next(
            (name for name in table.sheets if _header(table.cells[name])), table.sheets[0]
        )
        if sheet not in table.cells:
            raise DomainError("VALIDATION_FAILED", "所选工作表不在原件中。", 422)
    else:
        if request.sheet is not None:
            raise DomainError("VALIDATION_FAILED", "CSV 原件没有工作表。", 422)
        sheet = None
    rows = table.cells[sheet]
    header_row = request.header_row or _header(rows)
    columns = _columns(rows.get(header_row, {})) if header_row else {}
    identity = [name for name in IDENTITY_FIELDS if name in columns]
    price = next((name for name in PRICE_FIELDS if name in columns), None)
    if not identity or price is None:
        raise DomainError(
            "VALIDATION_FAILED",
            "没认出价格表的表头：需要一列物料（料号、物料编码、行号或物料名称）和一列单价"
            "（单价、含税单价或未税单价）。",
            422,
            detail={"reason_key": "price_header_not_found"},
        )
    found, issues = [], []
    for number in sorted(row for row in rows if row > header_row):
        cells = rows[number]
        if len(found) >= MAX_ROWS:
            issues.append({"row": number, "code": "too_many_rows",
                           "message": f"一次最多读取 {MAX_ROWS} 行，其余未读。"})
            break
        names = {
            name: cells[columns[name]].text.split("\n", 1)[0].strip()
            for name in identity
            if columns[name] in cells and cells[columns[name]].text.strip()
        }
        cell = cells.get(columns[price])
        if not names and cell is None:
            continue
        if not names:
            issues.append({"row": number, "code": "identity_missing",
                           "message": f"第 {number} 行有单价但没有物料编号或名称。"})
            continue
        amount = _price(cell.text) if cell else None
        if amount is None:
            if cell is not None:
                issues.append({"row": number, "code": "price_unreadable",
                               "message": f"第 {number} 行的单价不是数字：{cell.text[:40]}"})
            continue

        def text(name, cells=cells):
            value = cells.get(columns[name]) if name in columns else None
            return value.text.split("\n", 1)[0].strip() if value and value.text.strip() else None

        denominator = _decimal(text("denominator")) if text("denominator") else None
        quote = cell.text.split("\n", 1)[0].strip()
        found.append({
            "row": number,
            **{name: names.get(name) for name in IDENTITY_FIELDS},
            "amount": format(amount, "f"),
            "currency": _currency(text("currency")),
            "unit": text("price_unit"),
            "denominator": format(denominator, "f") if denominator and denominator > Decimal(0)
            else None,
            "tax": TAX[price],
            "source": {
                "artifact_id": str(table.artifact_id),
                "expected_revision": table.artifact_revision,
                "line": cell.line,
                "quote": quote[:4000],
            },
        })
    return {
        "format": table.format,
        "sheets": [name for name in table.sheets if name is not None],
        "sheet": sheet,
        "header_row": header_row,
        "columns": [{"field": name, "column": column} for name, column in columns.items()],
        "rows": found,
        "issues": issues,
    }
