"""Which preset process template fits a category (P254 item 1).

A deterministic rule over the category's own name and purpose, never a model: each preset has
words that point to it, checked in a fixed order from the most specific (pumps and moulded
parts, then strict safety) to the most general. The result says which words decided it, so the
person can see why and pick another one. When nothing matches, the general powered-appliance
process is suggested and the result says so.
"""

from .starter import PRESET_CATALOG

FALLBACK = "smart_appliance"
# Most specific first; the first preset with a hit wins.
RULES = (
    ("portable_inflator", ("充气泵", "打气泵", "气泵", "充气", "打气", "轮胎", "开模件")),
    ("regulated_safety", (
        "医疗", "安规", "涉水", "涉压", "压力容器", "高压", "防水", "燃气", "加压", "母婴",
    )),
    ("iot_connected", (
        "联网", "物联网", "iot", "wifi", "wi-fi", "蓝牙", "穿戴", "手表", "手环", "耳机",
        "音箱", "声学", "智能终端", "摄像", "app",
    )),
    ("structural_accessory", (
        "配件", "五金", "支架", "耗材", "外壳", "收纳", "无源", "结构件", "包装", "挂钩",
        "滤网", "刷头",
    )),
    ("smart_appliance", (
        "家电", "电器", "清洁", "吸尘", "扫地", "厨房", "个护", "吹风", "电动", "锂电", "加热",
        "净化器", "净化", "加湿", "除湿", "风扇", "空调", "灯", "电源",
    )),
)


def recommend(name: str | None, purpose: str | None = None) -> dict:
    """The suggested preset for this category, with the words that decided it.

    The name speaks first: a purpose that merely mentions a part (“滤网”) must not turn an
    air purifier into an accessory. Only when the name has no clue is the purpose read.
    """
    names = {item["key"]: item["name"] for item in PRESET_CATALOG}
    for label, text in (("名称", (name or "").lower()), ("说明", (purpose or "").lower())):
        for key, words in RULES:
            hits = [word for word in words if word in text]
            if hits:
                return {
                    "key": key,
                    "name": names[key],
                    "matched": hits,
                    "reason": f"品类{label}提到“{'”“'.join(hits[:3])}”，建议用“{names[key]}”。",
                }
    return {
        "key": FALLBACK,
        "name": names[FALLBACK],
        "matched": [],
        "reason": f"品类名称和说明里没有明确线索，先用通用的“{names[FALLBACK]}”，可换成其他模板。",
    }
