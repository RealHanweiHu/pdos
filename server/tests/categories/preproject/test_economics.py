"""D980: proposal margin and tooling payback, computed once with decimals."""

from decimal import Decimal

import pytest

from pdos_next.domain.categories.preproject.economics import economics


def money(amount, currency="CNY"):
    return {"amount": amount, "currency": currency}


def doc(*targets, entry_kind="new_product"):
    return {
        "entry_kind": entry_kind,
        "items": [{"kind": "commercial_target", "content": content} for content in targets],
    }


def test_margin_payback_and_total_from_net_price():
    result = economics(doc({
        "net_price": money("130"), "cost": money("85"), "tooling": money("450000"),
        "volume": {"amount": "20000"},
    }))
    assert result == {
        "unit_margin": money("45"), "margin_percent": "34.6", "payback_units": 10000,
        "total_margin": money("900000"), "notes": [],
    }


def test_exact_division_does_not_add_a_unit():
    # 2.11 - 0.91 is 1.1999999999999997 in floats, which rounded payback up to 25001.
    result = economics(doc({
        "net_price": money("2.11"), "cost": money("0.91"), "tooling": money("30000"),
    }))
    assert result["unit_margin"] == money("1.2") and result["payback_units"] == 25000
    over = economics(doc({
        "net_price": money("2.11"), "cost": money("0.91"), "tooling": money("30000.01"),
    }))
    assert over["payback_units"] == 25001


def test_values_may_be_stored_as_numbers():
    result = economics(doc({"net_price": money(2.11), "cost": money(Decimal("0.91"))}))
    assert result["unit_margin"] == money("1.2")


@pytest.mark.parametrize(
    ("content", "kind", "note"),
    [
        ({"target_price": money("199"), "cost": money("85")}, "new_product", "目标零售价含渠道"),
        ({"target_price": money("30", "USD")}, "customer_request", "客户目标价含渠道"),
        ({"cost": money("85")}, "derivative", "填上到手净价和单件目标成本"),
        ({"net_price": money("130")}, "new_product", "缺单件目标成本"),
        ({"net_price": money("20", "USD"), "cost": money("85")}, "new_product", "币种不同"),
    ],
)
def test_says_why_margin_is_not_computed(content, kind, note):
    result = economics(doc(content, entry_kind=kind))
    assert result["unit_margin"] is None and result["payback_units"] is None
    assert note in result["notes"][0]


def test_a_loss_and_a_foreign_tooling_currency_have_no_payback():
    loss = economics(doc({
        "net_price": money("80"), "cost": money("85"), "tooling": money("1000"),
    }))
    assert loss["unit_margin"] == money("-5") and loss["margin_percent"] == "-6.3"
    assert loss["payback_units"] is None and "不赚钱" in loss["notes"][0]
    foreign = economics(doc({
        "net_price": money("130"), "cost": money("85"), "tooling": money("1000", "USD"),
    }))
    assert foreign["payback_units"] is None and "币种不同" in foreign["notes"][0]


def test_two_different_values_are_never_silently_picked():
    first = {"net_price": money("130"), "cost": money("85"), "volume": {"amount": "100"}}
    result = economics(doc(first, {"cost": money("90")}))
    assert result["unit_margin"] is None
    assert "单件目标成本登记了不同的值" in result["notes"][0]
    result = economics(doc(first, {"volume": {"amount": "200"}, "tooling": money("450")}))
    assert result["unit_margin"] == money("45") and result["payback_units"] == 10
    assert result["total_margin"] is None and "预计销量登记了不同的值" in result["notes"][0]


def test_no_commercial_target_yet():
    assert "还没有商业目标" in economics(doc())["notes"][0]
