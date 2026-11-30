"""Server-selected, standalone dialogue. No tool, history or business context is admitted."""

import re
from hashlib import sha256

PROFILE = "daily-text/v1"
SYSTEM = (
    "你是小Pai。用对方的语言直接回答当前问题，先给结论，只补充必要解释。"
    "问候只回一句。本轮只能使用通用知识和问题中给出的文字；涉及公司记录、"
    "实时信息或实际操作时，说明需要查询或办理。不要声称已查阅、记住或执行。"
)
SCHEMA = {"type": "string", "title": "PaiDailyText"}
_DIGEST = sha256(SYSTEM.encode()).hexdigest()
IDENTITY = {"key": "xiaopai.daily", "version": "1.0.0", "content_digest": _DIGEST,
            "system_digest": _DIGEST}

_GREETING = re.compile(
    r"(?:你好(?:呀|啊)?|您好|早上好|下午好|晚上好|谢谢(?:你)?|嗨|小[Pp]ai你好|你是谁|hello|hi|hey|thanks)"
    r"[！!。？?~～. ]*", re.I,
)
_GENERAL = re.compile(
    r"(?:请(?:问|帮我)?|麻烦)?(?:解释(?:一下)?|什么是|科普(?:一下)?|介绍一下|换算(?:一下)?|"
    r"翻译(?:成[中英日法德]文|一下)?[：:]|润色[：:]|总结[：:]|用一句话解释|通用问答[：:]|"
    r"what (?:is|are) |explain |convert |translate )|"
    r"(?:BOM|RFQ|NPI|SOP|EVT|DVT|PVT|FMEA|PPAP|ISO\s*\d+|IP[X0-9]\d)"
    r"\s*(?:是什么|是什么意思|什么意思|的全称)|"
    r"(?:请问|算一下)?\s*\d+(?:\.\d+)?\s*[+×÷*/减乘加除-]\s*\d+(?:\.\d+)?"
    r"\s*(?:等于多少|是多少|=|[？?。]|$)|"
    r"\d+(?:\.\d+)?\s*(?:毫米|厘米|米|英寸|千克|公斤|克|分钟|小时|cm|mm|kg)"
    r"\s*(?:等于|是|换算|有|in )", re.I,
)
_CONTEXT = re.compile(
    r"公司|我们|本厂|项目|提案|订单|系统中|审批|工单|这个|那个|刚说|上一|之前|上述|这条|"
    r"文件|工厂|台账|型号|客户|供应商|库存|负责人|刚才|上次|前面|记住|以后|附件|"
    r"材料里|这份|这次|我的|查阅|查找|搜索|最新|实时|今天|批准|发布|提交|保存|删除|"
    r"记录|这一页|本页|刚刚|前文|上文|谁批准|查一下|查询|生效日|上月|上个月|上季度|"
    r"写入|登记到|日历里|按排期|根据排期|"
    r"发到|发送|转发|发给|代发|群发|发出去|发群|并发给|"
    r"(?<![A-Z0-9])[A-Z]{1,8}(?:-[A-Z0-9]{1,8})*-\d{2,}(?![A-Z0-9])|"
    r"\b(?:our|my|we|previous|attached|latest|current|project|approve|submit|save|"
    r"send|forward|publish|file|record|database|look up|last month|last quarter|"
    r"proposal|attachment|supplier|approval|this page|the report|the factory|the order|"
    r"what we discussed|as above|that again|it again)\b", re.I,
)

# Strip presentation requests only after checking the entire original for business context.
_COURTESY = re.compile(
    r"^(?:(?:请问|麻烦你?|请)(?:帮我)?|帮我|"
    r"(?:(?:hi|hello|hey)[,，! ]+\s*)?(?:can|could|would) you\s+(?:please\s+)?|please\s+)",
    re.I,
)
_LENGTH = r"[一二两三四五六七八九十\d]+(?:到[一二两三四五六七八九十\d]+)?"
_NEW_TOPIC = re.compile(
    r"(?:(?:什么是|解释(?:一下)?|介绍一下)\s*[A-Z][A-Z0-9-]{1,12}"
    r"|[A-Z][A-Z0-9-]{1,12}\s*(?:是什么意思|是什么|什么意思|的全称)"
    r"|(?:算一下)?\s*\d+(?:\.\d+)?\s*[+×÷*/减乘加除-]\s*\d+(?:\.\d+)?"
    r"\s*(?:等于多少|是多少|=)?)[？?。.!！ ]*"
)
_EXPLANATION = re.compile(
    rf"(?:用{_LENGTH}句话?|简单|简要|通俗地?|用通俗的?话)\s*(?:解释|说明|介绍|说说|讲讲)"
    r"(?:一下)?\s*(?:什么是|[A-Z]{2,12}(?![A-Z0-9-])|[\u4e00-\u9fff]{1,16}的(?:含义|定义|原理))|"
    r"what does [A-Z][A-Z0-9-]{1,12} (?:mean|stand for)[?.! ]*$|"
    r"(?:[A-Z][A-Z0-9-]{1,12})\s*(?:是什么|是什么意思|什么意思|代表什么|的全称)[？?。. ]*$",
    re.I,
)
_INLINE_EDIT = re.compile(
    r"(?:(?:把|将)?(?:下面|以下|这)?(?:的|这)?(?:一)?(?:句|段)(?:话|文字|文本|内容)?"
    r"|(?:把|将)?(?:以下|下面)(?:的)?(?:文字|文本|内容))\s*"
    rf"(?:(?:翻译?|译)(?:为|成)[中英日法德][文语]|(?:压缩|精简|缩写|概括|总结)(?:成|为){_LENGTH}句话?)"
    r"\s*[：:]\s*\S.*",
)
_NOTICE = re.compile(
    rf"(?:起草|草拟|写|拟)(?:一[条份则个封]|个)?\s*(?:{_LENGTH}\s*字(?:以内|左右|内)?的?)?"
    r"(?:简短的?|一[条份则封])?(?:群|会议|评审)?通知(?:草稿|文案)?\s*[：:，,]\s*\S.*",
)
_EN_INLINE = re.compile(
    r"(?:summari[sz]e|condense|shorten|rewrite)\s+(?:(?:this|the following) (?:text|passage)"
    r"|this|the following)(?: (?:in|into) (?:one|two|a single) sentences?)?"
    r"|(?:draft|write) (?:a |an )?(?:(?:short|brief|team|meeting) )*(?:announcement|notice)",
    re.I,
)


def standalone(goal):
    text = goal.strip()
    if not text or len(text) > 500 or "\n" in text or _CONTEXT.search(text):
        return False
    if _GREETING.fullmatch(text):
        return True
    request = _COURTESY.sub("", text, count=1).strip()
    instruction, _, material = request.partition(":")
    return bool(_GENERAL.match(request) or _EXPLANATION.match(request)
                or _INLINE_EDIT.fullmatch(request) or _NOTICE.fullmatch(request)
                or (material.strip() and _EN_INLINE.fullmatch(instruction.strip())))


def eligible(data, run, *, parent=None):
    # An unrecognized request or an attached context always takes the full path.
    daily_parent = (parent is not None and parent.state == "completed"
                    and parent.versions.get("reply_profile") == PROFILE)
    if data.continue_from_run_id:
        # A request to explain or revise something may refer to the preceding reply
        # even without a pronoun. Only unambiguous new topics may omit the history.
        request = _COURTESY.sub("", run.goal.strip(), count=1).strip()
        if not daily_parent or not (_GREETING.fullmatch(request)
                                    or _NEW_TOPIC.fullmatch(request)):
            return False
    return (standalone(run.goal) and run.trigger == "conversation"
            and not any((run.private_context, run.read_sources, run.customer_identities,
                         run.product_id, run.proposal_id, run.project_id, data.session_id,
                         data.restart_from_run_id, data.context_revision,
                         data.category_revision, data.requested_skills, data.verification_action,
                         data.work_followup_action, data.sources, data.lookup_depth,
                         data.search_preferences)))
