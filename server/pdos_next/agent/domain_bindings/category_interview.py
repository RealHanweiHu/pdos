"""Recover a missed scope question when a guided draft expands a bare product name."""

import re

from pdos_next.agent.kernel.types import ClarifyQuestion

RESEARCH_ENTRY = "创建品类并调研竞品"
RESEARCH_INSTRUCTION = (
    "本人仅提问时直接回答。起草或修订品类候选时，本次选择了创建前调研。"
    "每次用 needs_input 问一个会改变品类边界、目标用户或目标市场的决定；"
    "从原话、已答问题和当前草案沿用已知范围。市场未知且会改变选品或售价时，先问首发地区，"
    "允许多地区或暂不限地区。本人说过的决定不再问，不把尚未问过的关键决定写成待办。"
    "用已启用的 public_research，在 research.fanout 中实际读取代表产品的公开页面。"
    "优先核对不同品牌的可比型号、主要规格与适用工况；有价格时注明市场、币种、渠道和日期。"
    "为每个可核对型号填写 competitor 的 content.brand/model"
    "、observation（来源支持的特点、规格或适用工况）"
    "和 comparison（结合本品类用途解读差异、取舍或应验证的条件）。有多款时在共同维度比较；"
    "只有一款时说明覆盖局限。初始品类还没有已发布参数，先用上述文字字段，勿虚构 parameter_id。"
    "把支持观察的本轮实际原文放在该条目的 source_refs，并附对应 snapshot_refs。"
    "多个市场分别列出；厂家标称、独立实测与待验证项分开。遇到读取失败可用其他公开来源，"
    "尚无可核对的型号与比较观察时不要提交骨架冒充调研草案，说明已查的范围和缺口。用户明确不允许联网时尊重其选择，提示可关闭创建前调研后起草。"
)


def research_requested(goal):
    return goal.partition("\n")[0] == RESEARCH_ENTRY


def run_requires_research(run):
    return (
        research_requested(run.goal)
        or (run.versions or {}).get("category_research_required") is True
    )


def _product_name(value):
    return "".join(char for char in value.casefold() if char.isalnum())


def scope_question(goal, calls):
    entry, _, brief = goal.partition("\n")
    if entry not in {"创建品类", "引导创建品类", RESEARCH_ENTRY} or not brief.strip():
        return None
    # Compare names, not the number of words. A stated use, exclusion, or instruction
    # to go straight to a draft remains part of the brief and bypasses this fallback.
    brief = re.sub(
        r"^(?:请帮我|帮我|我们想|我想要|我想|我要)?(?:开发|创建|新建|建立|做)?(?:一个|一款|一种)?",
        "", brief.strip(),
    )
    name = _product_name(brief.removesuffix("品类"))
    for call in calls:
        if call.name != "category.create":
            continue
        draft = call.arguments
        identities = [_product_name(v) for v in (draft.get("name"), draft.get("key"))
                      if isinstance(v, str)]
        if not name or name not in identities:
            continue
        groups = draft.get("groups")
        knowledge = groups.get("knowledge") if isinstance(groups, dict) else None
        for row in knowledge if isinstance(knowledge, list) else ():
            if not isinstance(row, dict) or row.get("kind") != "boundary":
                continue
            content = row.get("content")
            if not isinstance(content, dict):
                continue
            includes, definition = content.get("includes"), content.get("definition")
            if (not isinstance(includes, list) or len(includes) < 2
                    or not isinstance(definition, str) or not definition.strip()):
                continue
            return ClarifyQuestion(
                id="category_scope",
                question=("你想把哪些产品算进这个品类？"
                          f"我暂拟的范围是「{definition.strip()[:240]}」。"),
                why="这个选择决定后面的用户场景和测试参数。",
                options=[{"value": "as_proposed", "label": "采用这个范围"},
                         {"value": "undecided", "label": "先作为假设，继续起草"}],
                allow_free_text=True,
            )
    return None


class CategoryInterview:
    def on_prepare_messages(self, scope, goal):
        if scope.isolation != "main":
            return ()
        if research_requested(goal):
            return (RESEARCH_INSTRUCTION,)
        if scope.category_id is None:
            return ("品类查重读取品类目录（workspace.inspect 的 categories，"
                    "旧版工具为 category.list）。"
                    "按本人提供的信息起草时，用目录查重即可。企业文档检索会把命中的资料带入这次办理；"
                    "如确实需要依据已登记资料起草，请本人先选择相关资料和办理目标。",)
        return ()

    def intercept_tool_calls(self, scope, goal, calls, state):
        if (
            scope.isolation == "main"
            and scope.category_id is None
            and not state.get("answered_question")
        ):
            return scope_question(goal, calls)
        return None
