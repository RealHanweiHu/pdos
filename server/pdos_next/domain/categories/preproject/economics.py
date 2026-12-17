"""立项摘要的毛利与模具回收：服务器用十进制算一次，页面与小Pai 读同一个结果（P256、D980）。

Margin and tooling payback use the net price only: a retail target price carries channel share
and tax and cannot be set against an ex-works cost. A field registered with two different
values is never silently picked; the note says which one has to be settled first.
"""

from decimal import ROUND_HALF_UP, Decimal

# (the customer-facing price, the net price) as the page's form names them for each entry.
PRICE_WORDS = {
    "customer_request": ("客户目标价", "我方报价"),
    "new_product": ("目标零售价", "到手净价"),
    "derivative": ("目标零售价", "到手净价"),
}
FIELD_WORDS = {"cost": "单件目标成本", "tooling": "模具投入", "volume": "预计销量"}


def _text(value):
    return format(value.normalize(), "f")


def economics(document):
    from pdos_next.domain.projects.tracking import commercial_goals

    result = {
        "unit_margin": None,
        "margin_percent": None,
        "payback_units": None,
        "total_margin": None,
        "notes": [],
    }
    notes = result["notes"]
    targets = [i["content"] for i in document["items"] if i["kind"] == "commercial_target"]
    if not targets:
        notes.append("还没有商业目标，算不出毛利和模具回收。")
        return result
    price_word, net_word = PRICE_WORDS.get(document.get("entry_kind"), PRICE_WORDS["new_product"])
    goals = commercial_goals(document)

    def conflicted(field):
        return field not in goals and any(
            (content.get(field) or {}).get("amount") is not None for content in targets
        )

    def money(field):
        value = goals.get(field)
        if not value or not value["currency"]:
            return None
        return Decimal(value["amount"]), value["currency"]

    for field, word in (("net_price", net_word), ("cost", FIELD_WORDS["cost"])):
        if conflicted(field):
            notes.append(f"{word}登记了不同的值，先定下一个才能算毛利。")
            return result
    net, cost = money("net_price"), money("cost")
    if net is None:
        has_price = any(
            (content.get("target_price") or {}).get("amount") is not None for content in targets
        )
        notes.append(
            f"{price_word}含渠道分成和税，不能直接和成本相减；填上{net_word}后才算毛利。"
            if has_price
            else f"填上{net_word}和单件目标成本后才算毛利。"
        )
        return result
    if cost is None:
        notes.append("缺单件目标成本，算不出毛利。")
        return result
    if net[1] != cost[1]:
        notes.append(f"净价是 {net[1]}、成本是 {cost[1]}，币种不同，暂不计算。")
        return result
    currency, unit = net[1], net[0] - cost[0]
    result["unit_margin"] = {"amount": _text(unit), "currency": currency}
    if net[0] > 0:
        result["margin_percent"] = str(
            (unit / net[0] * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        )
    if unit <= 0:
        notes.append("净价不高于成本，每卖一台都不赚钱。")
        return result
    tooling = money("tooling")
    if conflicted("tooling"):
        notes.append("模具投入登记了不同的值，未算回收台数。")
    elif tooling and tooling[0] > 0:
        if tooling[1] == currency:
            whole, rest = divmod(tooling[0], unit)
            result["payback_units"] = int(whole) + (1 if rest else 0)
        else:
            notes.append(f"模具投入是 {tooling[1]}，与净价币种不同，未算回收台数。")
    if conflicted("volume"):
        notes.append("预计销量登记了不同的值，未算总毛利。")
    elif goals.get("volume") and Decimal(goals["volume"]["amount"]) > 0:
        total = unit * Decimal(goals["volume"]["amount"])
        result["total_margin"] = {"amount": _text(total), "currency": currency}
    return result
