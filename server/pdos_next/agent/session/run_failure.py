"""Why a 小Pai run failed, in words its requester can act on.

11-19 preview (P0-02, P1-01): a new member's first question failed in a second, the
conversation said "具体原因可在运行记录中查看", and the record held only an id and a
UTC timestamp. The close Activity now stores the node's registered reason, its stage
and the server's own message under ``result.failure``; this module turns that, or the
public category alone for older runs, into a cause, a next step and whether sending the
same request again can help. Text is derived at read time, so it can improve without
rewriting terminal runs.
"""

STAGES = {
    "open": "启动运行",
    "prepare_context": "整理上下文",
    "model": "调用模型",
    "route": "安排下一步",
    "tools": "执行工具",
    "collect_subtasks": "汇总子任务",
    "await_resolution": "等待核对",
    "verify": "核对结果",
    "finalize": "保存结果",
}

# reason -> (cause, next step, retry helps)
BY_REASON = {
    "PERSONAL_BUDGET_MISSING": (
        "你还没有可用的个人模型预算。",
        "请联系租户管理员为你分配模型预算后再试。",
        False,
    ),
    "PERSONAL_BUDGET_EXHAUSTED": (
        "你的个人模型预算（费用、调用次数或 token）已用完。",
        "请联系租户管理员调整预算后再继续。",
        False,
    ),
    "RUN_BUDGET_EXHAUSTED": (
        "本次运行的 token 额度已用完。",
        "可以继续追问，从已完成的部分接着做。",
        True,
    ),
    "MODEL_PROVIDER_RATE_LIMITED": (
        "模型服务暂时限流。",
        "请稍等一两分钟后重新发送。",
        True,
    ),
    "SKILL_NOT_ENABLED": (
        None,
        "请租户管理员在「设置 → 小Pai与模型 → 技能与资格」启用后再试，或在对应页面手工办理。",
        False,
    ),
    "MODEL_NOT_CONFIGURED": (
        "租户还没有配置可用的模型。",
        "请联系租户管理员在「设置 → 小Pai与模型」完成模型配置。",
        False,
    ),
    "MODEL_DISABLED": (
        "租户当前的模型已停用。",
        "请联系租户管理员在「设置 → 小Pai与模型」启用或更换模型。",
        False,
    ),
    "MODEL_BUDGET_REQUIRED": (
        "租户还没有为模型调用设置预算。",
        "请联系租户管理员在「设置 → 小Pai与模型」设置预算。",
        False,
    ),
    "MODEL_BUDGET_EXCEEDED": (
        "本轮查找或思考步骤已达上限。",
        "可以缩小问题范围后继续追问，或换个更具体的对象再问。",
        True,
    ),
    "MODEL_REPLY_UNAVAILABLE": (
        "模型这次没有返回可用回复。",
        "请重新发送一次；若多次出现，请联系管理员检查模型连接。",
        True,
    ),
    "CONTEXT_INCOMPLETE": (
        "本次携带的对话历史或资料超出了单轮上下文容量。",
        "建议新开一段对话，或精简附带资料后再试。",
        True,
    ),
    "CONVERSATION_HISTORY_REVOKED": (
        "这段对话早期引用的部分资料权限已变化，无法继续沿用旧上下文。",
        "请新开一段对话重新提问。",
        False,
    ),
    "PROVIDER_OUTPUT_TRUNCATED": (
        "模型回复过长，在输出中途被截断。",
        "可以请小Pai 分段输出，或把问题拆小一点再试。",
        True,
    ),
    "PROVIDER_REFUSAL": (
        "当前模型拒绝回答这个请求。",
        "请调整提问表述后再试，或联系管理员确认模型策略。",
        False,
    ),
    "EXTERNAL_OUTCOME_UNKNOWN": (
        "上一次调用结果尚待系统核对，为避免重复提交已暂停。",
        "请先核对当前结果或稍后刷新状态，不要重复提交。",
        False,
    ),
}

# public category -> (cause, next step, retry helps), for runs without a stored reason
BY_CATEGORY = {
    "RATE_LIMITED": (
        "模型额度用完或服务限流。",
        "稍后重新发送；如果是个人预算用完，请联系租户管理员调整。",
        True,
    ),
    "SOURCE_UNAVAILABLE": (
        "所需的模型、服务或资料暂时不可用。",
        "稍后重新发送；仍然失败时，请联系租户管理员检查模型与服务配置。",
        True,
    ),
    "FORBIDDEN_SCOPE": (
        "当前权限或运行范围不允许这一步。",
        "请由有权限的人办理，或联系管理员调整授权。",
        False,
    ),
    "QUALIFICATION_REQUIRED": (
        "这项能力在当前租户还没有通过资格核对。",
        "请联系租户管理员完成资格核对。",
        False,
    ),
    "VALIDATION_FAILED": (
        "模型返回的内容没有通过系统核对。",
        "可以重新发送一次；再失败请把运行编号告诉管理员。",
        True,
    ),
    "VERSION_CONFLICT": (
        "运行期间相关资料或配置已经变化。",
        "重新发送后会按最新版本处理。",
        True,
    ),
    "SOURCE_STALE": (
        "运行期间相关资料已经变化。",
        "重新发送后会按最新版本处理。",
        True,
    ),
    "MISSING_REQUIRED_EVIDENCE": (
        "缺少完成这一步所需的资料。",
        "补充资料后重新发送。",
        True,
    ),
    "INTERNAL_ERROR": (
        "这一步遇到系统错误，已记录给管理员；已提交的结果都已保留。",
        "可以换个问法或稍后再问；如需排查，请把下方运行编号告诉管理员。",
        False,
    ),
}
DEFAULT = (
    "执行没有完成，已提交的结果都已保留。",
    "可以换个问法或稍后再试；再失败请把运行编号告诉管理员。",
    True,
)


def describe(run):
    """The failure view of a failed run, or None for any other state."""
    if run.state != "failed":
        return None
    stored = (run.result or {}).get("failure") if isinstance(run.result, dict) else None
    stored = stored if isinstance(stored, dict) else {}
    reason = stored.get("reason") if isinstance(stored.get("reason"), str) else None
    message = stored.get("message") if isinstance(stored.get("message"), str) else None
    stage = stored.get("stage") if stored.get("stage") in STAGES else None
    cause, next_step, retry = BY_REASON.get(reason) or BY_CATEGORY.get(run.error_code) or DEFAULT
    if reason in BY_REASON:
        cause = cause or message
    elif message:
        # The server's own sentence is more specific than the category's.
        cause = message
    return {
        "run_id": str(run.id) if getattr(run, "id", None) is not None else None,
        "category": run.error_code,
        "reason": reason,
        "stage": stage,
        "stage_label": STAGES.get(stage),
        "cause": cause or DEFAULT[0],
        "next_step": next_step,
        "retry": retry,
    }
