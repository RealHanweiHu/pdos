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
    # D745: rfq round 10 A2 wrote the version row's id as parameter_id for all 10 spec
    # items; SOURCE_UNAVAILABLE alone told the model to retry unchanged.
    "parameter_unreadable": (
        "fix_arguments",
        "parameter_id 填 category.parameters.list 每项的 parameter_id（不是该项的 id），"
        "parameter_version 填它的 version；字典里没有对应参数就留待映射。",
    ),
    "read_tool_isolation_mismatch": (
        "change_approach",
        "当前门面模式下底层只读工具已收敛：对象查询请改调 "
        "workspace.inspect(kind=..., params={...})，检索请改调 "
        "workspace.search(kind=..., query=...)。",
    ),
    # D838: 12-06 baseline BIZ-04 had only public research, sent assistant.extract ids that
    # enterprise search never issued, got the generic "use ids as returned" hint and tried
    # again; both refusals turned a correct answer partial.
    "assistant_citation_not_issued": (
        "change_approach",
        "assistant.extract / assistant.compare 只接受本运行 workspace.search(kind=enterprise) "
        "返回的企业资料 citation_id，原样使用。公开网页的调研结果已在 research.fanout 的返回里，"
        "直接据此作答或登记快照，不要再用 assistant.extract；需要企业资料就先检索。",
    ),
    # D838: three of the 12-06 baseline scenarios sent an attached material's id as
    # assistant_citations.reference_id; the generic hint did not say where it belongs.
    "assistant_citation_not_in_lineage": (
        "change_approach",
        "kind=assistant_citations 的 reference_id 只能填本会话先前回答给出的 citation_id；"
        "不传则列出全部先前引用。本轮附带的资料用 kind=assistant_materials 并传 artifact_ids，"
        "查企业资料用 workspace.search(kind=enterprise)。",
    ),
    "assistant_citation_is_bound_material": (
        "change_approach",
        "这个编号是本轮绑定的资料，不是引用：改调 workspace.inspect(kind=assistant_materials, "
        "params={artifact_ids: [该编号]}) 读取它。",
    ),
    "human_source_invalid": (
        "fix_arguments",
        "source_refs 中 type='human' 须填真实可读人员 UUID 与非空 statement；"
        "无已读人员 ID 时不要伪造 human 引用，请直接传 source_refs=[]。",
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
