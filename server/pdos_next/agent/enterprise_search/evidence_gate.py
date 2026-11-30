"""Deterministic Evidence Gate metadata for assistant.search (P224).

Evaluates hit sufficiency, staleness/coverage caveats, and bounded follow-up rounds
(at most 2 additional search rounds after the initial search) without calling any LLM.
"""

from __future__ import annotations

MAX_ADDITIONAL_SEARCH_ROUNDS = 2
EXACT_CHANNELS = frozenset({"exact_id", "exact_code", "code_family"})
STALE_STATUSES = frozenset({"stale", "superseded", "archived", "historical"})


def evaluate(result: dict, *, search_round: int = 1) -> dict:
    items = result.get("items") or ()
    direct = [row for row in items if row.get("channel") != "relation"]
    exact_hits = sum(1 for row in direct if row.get("channel") in EXACT_CHANNELS)
    current_hits = sum(
        1
        for row in direct
        if row.get("is_current", True) and row.get("read_basis_status") not in STALE_STATUSES
    )
    stale_count = len(direct) - current_hits
    source_types = sorted({row["source_type"] for row in direct if row.get("source_type")})
    coverage_partial = (result.get("coverage") or {}).get("status") == "partial"

    round_num = max(1, int(search_round))
    remaining = max(0, (1 + MAX_ADDITIONAL_SEARCH_ROUNDS) - round_num)

    if exact_hits > 0 or current_hits >= 1:
        sufficiency = "sufficient"
        caveat = ""
        if stale_count > 0 or coverage_partial:
            caveat = "（含部分历史或待复核来源，回答时须标注时效边界）"
        guidance = f"当前已命中有效现行依据，可直接摘录或回答{caveat}。"
    elif remaining > 0:
        sufficiency = "insufficient_retry_allowed"
        guidance = f"当前未命中充分现行依据，可换词或调整范围最多再追加检索 {remaining} 轮。"
    else:
        sufficiency = "exhausted"
        guidance = (
            "已达最多追加 2 轮检索上限且仍未命中充分依据，"
            "请直接向用户说明未查到及已检索范围，不要继续重复检索。"
        )

    return {
        "sufficiency": sufficiency,
        "direct_hit_count": len(direct),
        "current_hit_count": current_hits,
        "exact_hit_count": exact_hits,
        "stale_count": stale_count,
        "coverage_partial": coverage_partial,
        "source_types_covered": source_types,
        "search_round": round_num,
        "max_additional_rounds": MAX_ADDITIONAL_SEARCH_ROUNDS,
        "remaining_additional_rounds": remaining,
        "guidance": guidance,
    }
