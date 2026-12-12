"""Versioned stage paths; a stage decision never substitutes professional approval."""

from copy import deepcopy

STAGES = {
    "concept": ("概念", ["g0"]),
    "planning": ("计划", ["baseline"]),
    "design": ("设计", ["engineering"]),
    # P277 B-22: tooling/tool_trial/certification (portable_inflator) are gated by the
    # approved plan baseline plus their stage-specific outcomes (T0/T1/certification reports),
    # rather than falling back to a premature formal engineering release package.
    "tooling": ("开模", ["baseline"]),
    "tool_trial": ("试模", ["baseline"]),
    "certification": ("认证", ["baseline"]),
    "evt": ("EVT", ["engineering"]),
    "dvt": ("DVT", ["engineering", "manufacturing"]),
    "prototype_validation": ("样机验证", ["engineering", "manufacturing"]),
    "pvt": ("PVT", ["engineering", "manufacturing", "delivery"]),
    "mp": ("量产导入", ["engineering", "manufacturing", "delivery"]),
}
TEMPLATES = {
    "standard@1": ("完整开发", ["concept", "planning", "design", "evt", "dvt", "pvt", "mp"]),
    "derivative@1": ("派生项目", ["planning", "design", "dvt", "pvt"]),
    "small-change@1": ("小改项目", ["planning", "design", "dvt"]),
}
ENTRY = {
    "concept": ["g0"],
    "planning": ["g0"],
    "design": ["baseline"],
    "tooling": ["baseline"],
    "tool_trial": ["baseline"],
    "certification": ["baseline"],
    "evt": ["engineering"],
    "dvt": ["engineering"],
    "prototype_validation": ["engineering"],
    "pvt": ["manufacturing"],
    "mp": ["manufacturing", "delivery"],
}
LABELS = {
    "g0": "立项决定与定义来源",
    "baseline": "当前计划的具名批准基线",
    "engineering": "当前用途的工程签核与产品验证条件",
    "manufacturing": "当前用途的制造签核与准备条件",
    "delivery": "交付数量、地点或地区与适用范围",
}


def templates():
    return [
        {
            "id": key,
            "name": name,
            "stages": [
                {"key": s, "name": STAGES[s][0], "rules": STAGES[s][1], "entry_rules": ENTRY[s]}
                for s in keys
            ],
        }
        for key, (name, keys) in TEMPLATES.items()
    ]


def aggregate(states):
    for state in ("BLOCKED", "UNKNOWN", "READY_WITH_CONDITIONS"):
        if state in states:
            return state
    return "READY" if states else "UNKNOWN"


# Project health (P17, P61, revised by P141): five tiers, deterministic rule-only projection.
# Gate readiness stays strict on exit checks; execution health surfaces overdue tasks (P253
# step 3: past their due date, never a gate block) and milestone slip ahead of in-progress
# stage outcomes.
HEALTH_RULES = (
    {
        "id": "project.health.blocked",
        "version": 1,
        "state": "blocked",
        "label": "有阻塞",
        "when": "当前出口有硬阻塞（门禁聚合为 BLOCKED）",
    },
    {
        "id": "project.health.unknown",
        "version": 2,
        "state": "unknown",
        "label": "待核对",
        "when": "未采用阶段路径、固定立项/定义依据失效，或规划及后续阶段尚无批准基线",
    },
    {
        "id": "project.health.risk",
        "version": 4,
        "state": "risk",
        "label": "有风险",
        "when": (
            "有任务或阶段遗留条件逾期、下一阶段节点预测晚于基线或承诺，"
            "或出口带固定例外条件（READY_WITH_CONDITIONS）"
        ),
    },
    {
        "id": "project.health.pending_approval",
        "version": 1,
        "state": "pending_approval",
        "label": "待批准",
        "when": "当前评审已提交且无阻塞与风险，等待具名阶段决定",
    },
    {
        "id": "project.health.normal",
        "version": 3,
        "state": "normal",
        "label": "正常",
        "when": "阶段在途正常推进，核心固定依据与基线有效且无阻塞、逾期任务或节点延期",
    },
)
_RULES = {rule["state"]: rule for rule in HEALTH_RULES}


def _tier(state, reason):
    rule = _RULES[state]
    return {
        "state": state,
        "label": rule["label"],
        "reason": reason,
        "rule": {"id": rule["id"], "version": rule["version"]},
    }


def health(
    *,
    gate_state,
    overdue,
    pending,
    adopted,
    slipped=False,
    setup_incomplete=None,
    overdue_conditions=0,
):
    # P141: overdue tasks and milestone slip are never masked by uncompleted in-stage
    # exit outcomes, and healthy mid-stage execution is Normal rather than permanently Unknown.
    if gate_state == "BLOCKED":
        return _tier("blocked", "当前出口存在硬阻塞")
    if overdue_conditions:
        return _tier("risk", f"{overdue_conditions} 项阶段遗留条件已过期，等待核销")
    if overdue:
        return _tier("risk", f"{overdue} 项任务过了截止日期仍未完成")
    if slipped:
        return _tier("risk", "下一阶段节点预测晚于基线或未履行承诺")
    if gate_state == "READY_WITH_CONDITIONS":
        return _tier("risk", "当前出口仍受固定例外条件约束")
    if not adopted:
        return _tier("unknown", "尚未采用阶段模板")
    if pending and gate_state == "READY":
        return _tier("pending_approval", "出口条件已具备，等待具名阶段决定")
    if pending and gate_state == "UNKNOWN":
        return _tier("unknown", "阶段评审已提交但当前出口依据尚未齐备")
    if setup_incomplete is None:
        setup_incomplete = gate_state == "UNKNOWN"
    if setup_incomplete:
        return _tier("unknown", "当前必需依据不完整、已失效或尚无批准基线")
    return _tier("normal", "阶段在途正常推进，无已知阻塞、逾期任务或节点延期")


def stable(value):
    """Strip computation timestamps only; retain expiry/validity and all evidence."""
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in {"checked_at", "as_of"}}
    if isinstance(value, list):
        return [stable(v) for v in value]
    return deepcopy(value)
