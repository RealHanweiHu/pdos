"""Minimal automation rule templates (D75, with D71 + D190), server-owned and fixed.

Deterministic templates are always on for every project: their rule owner is the
project owner (the P57 item 2 pattern), their scope is that project as the owner can
see it now (P57 item 1), and their result is the owner's attention in “要我决定”.
They never call a model, store a run or send anything. Parameters are fixed in this
minimal version (one working day, Monday-to-Friday estimate, P41-10).

Two status-update templates are rules a person instantiates, one at a time per project
(P34-6). With `status_update_publish` (P290) the report is written by rules from recorded
facts and published on the slot under the owner's name; enabling it is the authorization.
With `status_update_draft` (P65, P18) 小Pai drafts through the one registered graph and the
owner confirms: what a model wrote is never published by itself.
"""

from uuid import UUID

from sqlalchemy import select

from pdos_next.domain.projects.work import business_days
from pdos_next.domain.projects.work.status_auto import PREVIEW_HOURS
from pdos_next.domain.projects.work.status_cadence import GRACE_WORKDAYS
from pdos_next.errors import DomainError

STATUS_UPDATE = "status_update_draft"
STATUS_PUBLISH = "status_update_publish"
STATUS_TEMPLATES = frozenset({STATUS_UPDATE, STATUS_PUBLISH})
STATUS_UPDATE_SKILL = "work_management"
STATUS_UPDATE_OPERATION = "work.status_update.create"

# What enabling the rule authorizes, in the three answers the page must give (P290 item 1).
PUBLISH_PROMISE = {
    "does": ["到点以你的名义发布本项目周报，并通知能看到项目的人"],
    "prepares": [f"发布前 {PREVIEW_HOURS} 小时，把要发的内容放进“要我决定”"],
    "never": ["不改任务、计划、预测和任何状态", "不发到钉钉或公司外部", "不调用模型"],
}

_DETERMINISTIC = {
    "mode": "deterministic",
    "model_calls": False,
    "always_on": True,
    "instantiable": False,
    "rule_owner": "project_owner",
    "recipient": "project_owner",
    "queue": "decide",
    "scope": "本项目 ∩ 项目负责人当前可见范围，每次读取重新核对（P57）",
    "workdays": 1,
    "basis": business_days.BASIS,
    "basis_label": business_days.BASIS_LABEL,
}

TEMPLATES = (
    {
        **_DETERMINISTIC,
        "key": "followup_unanswered",
        "name": "分派未回复升级",
        "debt": "D71",
        "decision": "P77",
        "workdays": 2,
        "summary": (
            "任务分派后 2 个工作日仍未开始，给项目负责人一条注意项；"
            "执行人先在自己的待办里看到（P252）。"
        ),
    },
    {
        **_DETERMINISTIC,
        "key": "followup_not_progressed",
        "name": "承接未推进升级",
        "debt": "D190",
        "decision": "P77",
        "workdays": 2,
        "summary": (
            "承接（“收到”）后 1 个工作日先提醒执行人本人，2 个工作日仍未开始再给项目负责人"
            "一条注意项（P252）。"
        ),
    },
    {
        **_DETERMINISTIC,
        "key": "task_due",
        "name": "任务到期提醒",
        "debt": "D75",
        "decision": "P253",
        "workdays": 2,
        "summary": (
            "任务 1 个工作日内到截止日期时先提醒执行人本人；过了截止日期 2 个工作日仍未提交，"
            "再给项目负责人一条注意项（P252、P253）。"
        ),
    },
    {
        **_DETERMINISTIC,
        "key": "external_wait_overdue",
        "name": "外部等待升级",
        "debt": "D75",
        "decision": "P77",
        "summary": (
            "外部等待过内部检查点 1 个工作日仍未登记回复，给项目负责人一条注意项；"
            "跟进责任人自己的“等外部回复”不变。"
        ),
    },
    {
        "key": STATUS_PUBLISH,
        "name": "自动发周报",
        "debt": "D1010",
        "decision": "P290",
        "mode": "deterministic",
        "model_calls": False,
        "always_on": False,
        "instantiable": True,
        "rule_owner": "project_owner",
        "recipient": "project_owner",
        "queue": "decide",
        "scope": "本项目；规则负责人须为当前项目负责人，负责人变更后停止（P57、P290）",
        "tier": "T1",
        "operation": STATUS_UPDATE_OPERATION,
        "grace_workdays": GRACE_WORKDAYS,
        "basis": business_days.BASIS,
        "basis_label": business_days.BASIS_LABEL,
        "preview_hours": PREVIEW_HOURS,
        "promise": PUBLISH_PROMISE,
        "summary": (
            "每周到点按当时登记的事实生成周报，以项目负责人的名义发布，发布后可撤回。"
            f"发布前 {PREVIEW_HOURS} 小时在“要我决定”里给负责人看；本期有人发过或没有进展就不发。"
            "不调用模型，不花预算。"
        ),
        "defaults": {
            "name": "自动发周报",
            "goal": "按本项目已登记的事实生成周报，并以项目负责人的名义发布。",
            "purpose": "项目负责人授权按周自动发布本项目周报（P290）。",
            "stop_condition": "规则停用、负责人变更，或项目不再进行中。",
            "interval_seconds": 7 * 86400,
            "original_timezone": business_days.DEFAULT_TIMEZONE,
            "cooldown_seconds": 3600,
        },
    },
    {
        "key": STATUS_UPDATE,
        "name": "项目周报起草",
        "debt": "D75",
        "decision": "P65",
        "mode": "model",
        "model_calls": True,
        "always_on": False,
        "instantiable": True,
        "rule_owner": "project_owner",
        "recipient": "project_owner",
        "queue": "decide",
        "scope": "本项目；规则负责人须为当前项目负责人（P57、P65）",
        "tier": "T1",
        "skill": STATUS_UPDATE_SKILL,
        "operation": STATUS_UPDATE_OPERATION,
        "grace_workdays": GRACE_WORKDAYS,
        "basis": business_days.BASIS,
        "basis_label": business_days.BASIS_LABEL,
        "summary": (
            "按项目负责人设定的周期，小Pai 起草项目周报，作为一次确认候选交负责人发布；"
            "到期后 1 个工作日仍未发布显示“项目周报缺失”。不自动发布，不改任何状态。"
        ),
        "defaults": {
            "name": "项目周报起草",
            "goal": (
                "按本项目当前事实起草一条项目周报：事实摘要、下一步和引用的任务（固定版本）。"
                "只准备一次确认候选，交项目负责人确认后具名发布；不发布，不改任务、计划、"
                "预测、承诺或任何状态，不新建任务。"
            ),
            "purpose": "按周期为项目负责人准备项目周报草稿（P34 第 6 项、P65）。",
            "stop_condition": "本次候选已准备，或项目已不在负责人当前范围内。",
            "interval_seconds": 7 * 86400,
            "original_timezone": business_days.DEFAULT_TIMEZONE,
            "cooldown_seconds": 3600,
        },
    },
)


def promise(spec):
    """What enabling this rule authorizes: done directly, prepared, and never done (P290)."""
    if spec.template == STATUS_PUBLISH:
        return PUBLISH_PROMISE
    if spec.personal_summary is not None:
        return {
            "does": ["到点整理你本人的汇总"],
            "prepares": [],
            "never": ["不改任何业务记录", "不替你确认任何事"],
        }
    if spec.template == STATUS_UPDATE:
        return {
            "does": [],
            "prepares": ["到点起草项目周报，做成一张确认卡，等你确认后发布"],
            "never": ["不自动发布", "不改任务、计划、预测和任何状态"],
        }
    return {
        "does": [
            "可以整次撤回的草稿和登记，例如外部等待、用户反馈",
            "保存你的备忘、承接或开始你名下的任务",
        ],
        "prepares": ["其他能一步确认的操作，做成确认卡等你点"],
        "never": [
            "不签核、不验收、不发布、不对外发送",
            "读过外部内容，或由另一条规则引发时，只准备不直接办",
        ],
    }


def catalog():
    return {"version": "automation-templates/v1", "templates": [dict(t) for t in TEMPLATES]}


def bound_project(s, ctx, spec):
    """The actual project a rule names, as this person can see it now (P290 item 6)."""
    from pdos_next.domain.projects.models import Project

    project = s.scalar(
        select(Project).where(
            Project.tenant_id == ctx.tenant_id,
            Project.category_id == ctx.category_id,
            Project.product_id == spec.product_id,
            Project.id == UUID(str(spec.trigger_config["project_id"])),
        )
    )
    if project is None:
        raise DomainError("FORBIDDEN_SCOPE", "规则须绑定当前可见的实际项目。", 403)
    return project


def check_status_update(s, ctx, spec, *, enabled, rule_id=None):
    """P57-2 / P65: the cadence belongs to the current project owner; one per project."""
    from .models import AutomationRuleCurrent as Current
    from .models import AutomationRuleVersion as Version

    project = bound_project(s, ctx, spec)
    project_id = project.id
    if project.owner_id != ctx.requester_id:
        raise DomainError(
            "FORBIDDEN_SCOPE", "项目周报规则由项目负责人设定，也只以项目负责人的名义办理。", 403
        )
    if not enabled:
        return
    others = s.execute(
        select(Current.rule_id, Version.spec)
        .join(Version, Version.id == Current.published_version_id)
        .where(
            Current.tenant_id == ctx.tenant_id,
            Current.category_id == ctx.category_id,
            Current.owner_id == ctx.requester_id,
            Current.state == "active",
        )
    ).all()
    for other, saved in others:
        if (
            other != rule_id
            and saved.get("template") in STATUS_TEMPLATES
            and str((saved.get("trigger_config") or {}).get("project_id")) == str(project_id)
        ):
            raise DomainError(
                "VERSION_CONFLICT",
                "本项目已有启用的项目周报周期，请先暂停原规则或修改原规则。",
                detail={"rule_id": str(other)},
            )
