"""Recovery hints for domain-owned validation failures."""

from pdos_next.agent.kernel.tool_failures import classify as classify_generic

BY_REASON = {
    "category_competitor_research_required": (
        "change_approach",
        "查看本轮 research.fanout 台账；证据不足先调研。用实际型号、公开观察、"
        "对本品类的意义和对应原文重新提交。找不到可核实的型号时说明缺口。",
    ),
    "category_candidate_source_invalid": (
        "stop",
        "服务器无法核对原模型调用与候选的绑定。请保留草稿并说明原因；公开搜索不能修复这项核对。",
    ),
}
# The enterprise-search ledger refuses citations that this run never read.
CITATION_PREFIX = "assistant_"
CITATION_HINT = "引用编号只能取自本次运行实际读取返回的结果，按原样使用，不要改写或自造。"


def classify(error):
    detail = error.get("detail")
    if isinstance(detail, dict):
        for key in (detail.get("reason_key"), detail.get("reason")):
            if isinstance(key, str) and key in BY_REASON:
                return BY_REASON[key]
        reason = detail.get("reason_key")
        if (
            error.get("code") == "FORBIDDEN_SCOPE"
            and isinstance(reason, str)
            and reason.startswith(CITATION_PREFIX)
        ):
            return "fix_arguments", CITATION_HINT
    return classify_generic(error)
