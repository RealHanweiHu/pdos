"""F6 (D811): unit prices read from an uploaded price table, by code, citing each cell.

The same real upload, synthetic scan and isolated parser as the BOM import; the read
writes nothing and the saved price goes through the ordinary cost command.
"""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pdos_next.core.models import Receipt
from tests.builds.test_bom_import_pg import bom_work as bom_work  # noqa: F401
from tests.builds.test_bom_import_pg import parsed_original, root, xlsx


def read(work, source, headers=None, **request):
    return work.client.post(
        f"{root(work)}/configurations/price-import/inputs",
        headers=headers or work.setup.headers,
        json={**source, **request},
    )


def receipts(work):
    with Session(work.setup.admin) as session:
        return session.scalar(
            select(func.count()).select_from(Receipt).where(Receipt.tenant_id == work.setup.tenant)
        )


def test_prices_are_read_by_code_with_the_cell_each_one_cites(bom_work):
    work = bom_work
    content = xlsx(
        [
            ["RD-100", "Housing", "12.50", "CNY", "pcs"],
            ["RD-200", "Resistor 10k", "¥1,280.50", "人民币", "pcs"],
            ["RD-250", "Spring", "0,08", "CNY", "pcs"],
            ["RD-300", "Capacitor", "n/a", "CNY", "pcs"],
            ["", "", "3.00", "CNY", "pcs"],
            ["RD-400", "Motor", "-1", "USD", "pcs"],
        ],
        header=["料号", "名称", "含税单价", "币种", "单位"],
    )
    source = parsed_original(work, content, filename="prices.xlsx")
    before = receipts(work)
    response = read(work, source)
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["format"] == "xlsx" and value["sheet"] == "BOM" and value["header_row"] == 2
    rows = {row["internal_number"]: row for row in value["rows"]}
    assert set(rows) == {"RD-100", "RD-200"}
    assert Decimal(rows["RD-100"]["amount"]) == Decimal("12.5")
    assert rows["RD-100"]["currency"] == "CNY"
    assert rows["RD-100"]["tax"] == "inclusive" and rows["RD-100"]["unit"] == "pcs"
    assert Decimal(rows["RD-200"]["amount"]) == Decimal("1280.5")
    assert rows["RD-200"]["currency"] == "CNY"
    cited = rows["RD-100"]["source"]
    assert cited["artifact_id"] == source["artifact_id"]
    assert cited["expected_revision"] == source["expected_revision"] and cited["line"] >= 1
    assert Decimal(cited["quote"]) == Decimal("12.5")
    codes = {issue["code"] for issue in value["issues"]}
    assert codes == {"price_unreadable", "identity_missing"}
    # Reading prices writes nothing.
    assert receipts(work) == before


def test_csv_prices_and_a_table_without_price_column_is_refused(bom_work):
    work = bom_work
    csv = "物料编码,物料名称,未税单价,币种\nRD-100,Housing,9.9,USD\n".encode()
    source = parsed_original(work, csv, filename="prices.csv")
    response = read(work, source)
    assert response.status_code == 200, response.text
    [row] = response.json()["rows"]
    assert (row["internal_number"], row["amount"], row["currency"], row["tax"]) == (
        "RD-100",
        "9.9",
        "USD",
        "exclusive",
    )
    assert read(work, source, sheet="BOM").status_code == 422
    plain = parsed_original(work, "料号,名称\nRD-100,Housing\n".encode(), filename="no-price.csv")
    refused = read(work, plain)
    assert refused.status_code == 422
    assert refused.json()["detail"]["reason_key"] == "price_header_not_found"


def test_another_tenant_cannot_read_the_price_table(bom_work):
    work = bom_work
    source = parsed_original(
        work,
        xlsx([["RD-100", "Housing", "1"]], header=["料号", "名称", "单价"]),
        filename="prices.xlsx",
    )
    outsider = {"Authorization": f"Bearer {work.setup.tokens[work.setup.other_human]}"}
    assert read(work, source, headers=outsider).status_code in {403, 404}


def compare(work, quotes, headers=None):
    return work.client.post(
        f"{root(work)}/configurations/quote-comparison",
        headers=headers or work.setup.headers,
        json={"quotes": quotes},
    )


def test_d325_quotes_are_compared_item_by_item_without_writing(bom_work):
    work = bom_work
    header = ["料号", "名称", "含税单价", "币种", "单位", "交期"]
    first = parsed_original(
        work,
        xlsx(
            [
                ["RD-100", "Housing", "12.00", "CNY", "pcs", "15天"],
                ["RD-200", "Resistor", "1.00", "CNY", "pcs", "2周"],
                ["RD-300", "Spring", "0.50", "USD", "pcs", ""],
            ],
            header=header,
        ),
        filename="supplier-a.xlsx",
    )
    second = parsed_original(
        work,
        xlsx(
            [
                ["RD-100", "Housing", "15.00", "CNY", "pcs", "30"],
                ["RD-300", "Spring", "3.20", "CNY", "pcs", ""],
            ],
            header=header,
        ),
        filename="supplier-b.xlsx",
    )
    before = receipts(work)
    response = compare(work, [{"label": "甲", **first}, {"label": "乙", **second}])
    assert response.status_code == 200, response.text
    value = response.json()
    items = {item["key"]: item for item in value["items"]}
    housing = items["RD-100"]
    assert housing["comparable"] is True
    assert Decimal(housing["spread"]) == Decimal("3") and housing["spread_ratio"] == "0.2500"
    assert [offer["lowest"] for offer in housing["offers"]] == [True, False]
    assert housing["lead_time_spread_days"] == 15
    assert housing["offers"][0]["source"]["artifact_id"] == first["artifact_id"]
    # Only quote 甲 covers RD-200; its lead time "2周" reads as 14 days.
    assert (
        items["RD-200"]["missing"] == ["乙"]
        and items["RD-200"]["offers"][0]["lead_time_days"] == 14
    )
    # Different currencies are not compared; nothing is converted.
    spring = items["RD-300"]
    assert spring["comparable"] is False and spring["spread"] is None
    assert spring["not_comparable_reason"] == "币种、含税口径、单位或计价数量不一致"
    assert value["missing_count"] == 1 and receipts(work) == before
    # Same label twice, or a single quote, is refused.
    assert compare(work, [{"label": "甲", **first}, {"label": "甲", **second}]).status_code == 422
    assert compare(work, [{"label": "甲", **first}]).status_code == 422
