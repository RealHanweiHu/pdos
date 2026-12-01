"""Role cold-start guide (D90, P230): steps computed from current facts on every read.

Nothing here is a business fact or authority. A step is "done" only while its fact holds
under the reader's own RLS; the only stored data is the person's own UI state (welcome
seen, dismissed tracks). Every action opens an existing formal entry, whose tier and
permission checks are unchanged. No model call happens on any path.

All five Phase-1 tracks live here in design §3.6 order:
admin -> product -> project_owner -> member -> management.
"""

from typing import Literal
from urllib.parse import urlencode

from pydantic import Field, model_validator
from sqlalchemy import exists, func, select, text

from pdos_next.agent.model_configuration.persistence import (
    ModelConfigurationHead,
    ModelConfigurationVersion,
)
from pdos_next.agent.session.models import AgentRun, ValidationBudget
from pdos_next.core.clock import now
from pdos_next.core.database import require_context
from pdos_next.core.models import (
    AccountInvitation,
    Category,
    Grant,
    Principal,
    WorkspaceInvite,
)
from pdos_next.core.request_proof import authority_current
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.domain.automations.models import AutomationRuleCurrent, AutomationRuleVersion
from pdos_next.domain.categories.preproject.category_models import (
    KnowledgeCurrent,
    ParameterCurrent,
)
from pdos_next.domain.categories.preproject.models import Proposal, ProposalSubmission
from pdos_next.domain.my_work.onboarding_models import PersonalOnboarding
from pdos_next.domain.my_work.preference_models import PersonalPreference
from pdos_next.domain.my_work.preference_schemas import Preferences
from pdos_next.domain.projects.models import PlanRevision, Project
from pdos_next.domain.projects.npi.models import FrameworkRevision
from pdos_next.domain.projects.team.models import ProjectMember
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.domain.projects.work.status_cadence import batch_cadence_states
from pdos_next.errors import DomainError

TRACKS = ("admin", "product", "project_owner", "member", "management")
TRACK_TITLES = {
    "admin": "工作区管理员起步",
    "product": "产品经理起步",
    "project_owner": "项目负责起步",
    "member": "项目成员起步",
    "management": "管理者起步",
}
Track = Literal["admin", "product", "project_owner", "member", "management"]
HINTS = ("proposal_editor", "project_tasks", "run_decisions", "settings_admin")
Hint = Literal["proposal_editor", "project_tasks", "run_decisions", "settings_admin"]
LEVELS = {"product_management": "产品管理", "edit": "可编辑", "read": "只读"}


class OnboardingAction(StrictModel):
    expected_revision: int = Field(ge=0, le=2147483646, strict=True)
    action: Literal["welcome_seen", "dismiss_track", "hint_seen", "restore"]
    track: Track | None = None
    hint: Hint | None = None

    @model_validator(mode="after")
    def target_matches_action(self):
        if (self.action == "dismiss_track") != (self.track is not None):
            raise ValueError("Only dismiss_track names a track")
        if (self.action == "hint_seen") != (self.hint is not None):
            raise ValueError("Only hint_seen names a hint")
        return self


def _identity(session, ctx):
    require_context(session, ctx)
    if (ctx.actor_id != ctx.requester_id or ctx.category_id is not None
            or ctx.run_id is not None or ctx.agent_run_id is not None):
        raise DomainError("FORBIDDEN_SCOPE", "起步指引只对本人账户显示。", 403)
    person = session.scalar(select(Principal).where(
        Principal.tenant_id == ctx.tenant_id, Principal.id == ctx.requester_id,
        Principal.active.is_(True), Principal.kind == "human",
    ))
    if person is None:
        raise DomainError("FORBIDDEN_SCOPE", "当前本人账户不可用。", 403)
    return person


def _row(session, ctx):
    return session.scalar(select(PersonalOnboarding).where(
        PersonalOnboarding.tenant_id == ctx.tenant_id,
        PersonalOnboarding.owner_id == ctx.requester_id,
    ))


def _preferences(session, ctx):
    row = session.scalar(select(PersonalPreference).where(
        PersonalPreference.tenant_id == ctx.tenant_id,
        PersonalPreference.owner_id == ctx.requester_id,
    ))
    return Preferences.model_validate(row.body) if row else Preferences()


def _access(session, ctx, person):
    """Current own grants on active categories, oldest category first."""
    rows = session.execute(
        select(Category, Grant)
        .join(Grant, (Grant.tenant_id == Category.tenant_id) & (Grant.category_id == Category.id))
        .where(Grant.tenant_id == ctx.tenant_id, Grant.principal_id == person.id,
               Category.status == "active")
        .order_by(Category.created_at, Category.id)
    ).all()
    at = now()
    return [(category, grant) for category, grant in rows
            if authority_current([(person, grant)], at)]


def _pai_status(session, ctx, person, *, administrator=False):
    """Read-only model + personal budget check under caller RLS; zero LLM calls (OB-2)."""
    version = session.scalar(
        select(ModelConfigurationVersion)
        .join(ModelConfigurationHead,
              (ModelConfigurationHead.tenant_id == ModelConfigurationVersion.tenant_id)
              & (ModelConfigurationHead.revision == ModelConfigurationVersion.revision))
        .where(ModelConfigurationVersion.tenant_id == ctx.tenant_id)
    )
    if version is None or not version.enabled:
        return {
            "ready": False,
            "state": "model_disabled",
            "label": "小Pai 暂未开通",
            "reason": (
                "当前工作区还没有启用默认模型，请先在「设置 → 小Pai与模型」配置并启用。"
                if administrator
                else "当前工作区还没有启用默认模型，请联系管理员开通；其他工作可以先手动办理。"
            ),
        }
    budget = session.scalar(
        select(ValidationBudget)
        .where(ValidationBudget.tenant_id == ctx.tenant_id,
               ValidationBudget.requester_id == person.id,
               ValidationBudget.active.is_(True))
        .order_by(ValidationBudget.created_at.desc(), ValidationBudget.id)
        .limit(1)
    )
    if budget is None:
        return {
            "ready": False,
            "state": "budget_missing",
            "label": "小Pai 暂未开通",
            "reason": (
                "你还没有可用的个人模型预算，请在「设置 → 小Pai与模型 → 预算与用量」开通。"
                if administrator
                else "你还没有可用的个人模型预算，请联系管理员开通；其他工作可以先手动办理。"
            ),
        }
    exhausted = not budget.development_unlimited and (
        budget.calls >= budget.call_limit
        or budget.held_micro_usd + budget.spent_micro_usd >= budget.limit_micro_usd
        or budget.held_input_tokens + budget.used_input_tokens >= budget.input_token_limit
        or budget.held_output_tokens + budget.used_output_tokens >= budget.output_token_limit
    )
    if exhausted:
        return {
            "ready": False,
            "state": "budget_exhausted",
            "label": "小Pai 额度已用完",
            "reason": (
                "你的个人模型预算已用完，请在「设置 → 小Pai与模型 → 预算与用量」调整额度。"
                if administrator
                else "你的个人模型预算已用完，请联系管理员调整额度；其他工作可以先手动办理。"
            ),
        }
    return {"ready": True, "state": "ready", "label": "小Pai 已就绪", "reason": None}


def _level(grant):
    return "product_management" if grant.product_manager else "edit" if grant.can_write else "read"


def _href(**params):
    return "?" + urlencode(params)


def _project_href(project_id, category_id, product_id, view):
    return _href(
        area="cockpit",
        category=str(category_id),
        product=str(product_id),
        project=str(project_id),
        projectView=view,
    )


STEP_HOW: dict[str, tuple[str, ...]] = {
    "pai_ready": (
        "进入「设置 → 小Pai与模型」，选择并启用工作区默认模型。",
        "切到「预算与用量」，确认本人的个人模型预算已开通。",
        "之后凭邀请加入的新同事会自动获得默认个人预算。",
    ),
    "publish_framework": (
        "进入「设置 → NPI 框架」，载入一套贴近产品的预设（如便携充气泵或标准新品）。",
        "按需调整阶段、出口成果和默认负责角色。",
        "由你本人「具名决定」发布后，新项目即可一键采用标准计划。",
    ),
    "invite_colleague": (
        "进入「设置 → 账户与邀请」，点「生成团队邀请链接」或「新建账户」。",
        "勾选同事要加入的品类和权限等级（只读 / 可编辑 / 产品管理）。",
        "把链接发给同事，对方自助注册后即可进入对应品类并获得默认预算。",
    ),
    "g0_reviewer": (
        "打开目标品类，进入「成员」面板。",
        "为另一位负责立项把关的同事勾选「产品管理」并具名保存。",
        "之后产品经理提交 G0 评审时，即可选择该同事具名拍板。",
    ),
    "category_materials": (
        "点「问小Pai」或打开品类页的竞品库、用户声音与规格字典。",
        "让小Pai 调研公开竞品并核对原文来源，或手动录入已有资料。",
        "确认不含客户身份信息后「一次确认」保存为品类共享底稿。",
    ),
    "first_proposal": (
        "点「新建提案」，选「与小Pai 一起起草」或直接手动新建。",
        "新提案默认仅自己可见；核对来源、待定规格和方案取舍后一次确认保存。",
        "需要同事评审或协作时再点「共享」，定稿后提交 G0。",
    ),
    "first_g0_submit": (
        "打开草稿提案，确认已有至少两种方案（或写明理由）及关键规格说明。",
        "点「提交 G0 立项评审」，选择另一位有产品管理权限的评审人。",
        "评审人「具名决定」批准后，系统会自动创建项目与首版立项定义。",
    ),
    "project_plan": (
        "打开本项目的「计划」页，点「一键采用品类标准计划」或载入骨架微调。",
        "核对阶段、交付物、依赖和预估工期（无依据工期可保留“未知”）。",
        "确认采用后，各阶段任务与门禁检查会自动就位。",
    ),
    "project_team": (
        "打开本项目的「团队」页，添加同事并勾选负责角色（一人可兼多角色）。",
        "加入后同事会自动获得本项目立项定义和任务依据的阅读权限。",
        "若列表里找不到某位同事，先请品类负责人为其开通本品类权限。",
    ),
    "first_task_assign": (
        "打开本项目的「任务」页，在计划任务或「新建任务」中选定执行人与成果接收人。",
        "确认分派后，任务会立刻进入执行人的「我的工作」。",
        "执行人点「承接」并给出预计日期后，才形成正式承诺。",
    ),
    "project_cadence": (
        "打开本项目的「概览」页，在状态更新区设定每周几、时刻与时区。",
        "在周报表单可按当前事实起草；启用周期起草规则后，小Pai 会按期准备候选。",
        "负责人核对后「一次确认」发布，驾驶舱即可同步本周变化。",
    ),
    "accept_first_task": (
        "在「我的工作 → 要我干活」或本项目的「任务」页点开分派给你的任务。",
        "核对任务目标、交付成果和关联依据原文，确认可行后点「承接」。",
        "填写预计完成日期，承接后即形成对接收人的承诺。",
    ),
    "first_progress_update": (
        "在任务行或详情里点「现在开工」，过程中随时记录进展或登记问题。",
        "也可点「问小Pai」或粘贴聊天/文件进展，让小Pai 整理成待确认更新。",
        "完成后点「提交成果」，由接收人验收并同步确认承诺履行。",
    ),
    "first_pai_question": (
        "点右下角或侧栏「小Pai」打开个人对话（仅自己可见），或点本步的「问小Pai」。",
        "直接问待办、到期任务或资料差异；在项目讨论串里 @小Pai 才会发给团队。",
        "涉及写入时小Pai 会给出候选卡，你核对后「一次确认」才生效。",
    ),
    "default_cockpit": (
        "进入「设置 → 偏好」（或在上方欢迎面板选“管理与协调”后直接勾选）。",
        "把「默认首页」改为「管理者首页」并保存。",
        "之后打开系统会直接看到项目健康度、延期天数、成本差额与本周变化。",
    ),
    "weekly_summary": (
        "进入「设置 → 小Pai与模型 → 自动化规则」，新建「本人结构摘要（不调用模型）」。",
        "选择关注的项目与推送周期（如每周一），预览后一次确认启用。",
        "每期摘要会自动送进「收件箱 → 我的摘要」，只汇总你有权查看的事实。",
    ),
}


def _step(key, title, why, state, *, reason=None, action=None, pai=None, pai_ready=True):
    return {
        "key": key, "title": title, "why": why, "state": state, "reason": reason,
        "how": [] if state == "done" else list(STEP_HOW.get(key, ())),
        "action": action, "pai": pai if state != "done" and pai_ready else None,
    }


def _reviewer_available(session, ctx, proposal):
    """Mirror of the G0 participants rule (P27): another product manager, or pilot self-review."""
    from pdos_next.agent.governance.skill_qualification import is_pilot

    if is_pilot(session, ctx.tenant_id):
        return True
    at = now()
    rows = session.execute(
        select(Principal, Grant)
        .join(Grant, (Grant.tenant_id == Principal.tenant_id)
              & (Grant.principal_id == Principal.id))
        .where(Grant.tenant_id == ctx.tenant_id, Grant.category_id == proposal.category_id,
               Grant.product_manager.is_(True), Principal.kind == "human",
               Principal.id != proposal.owner_id)
    ).all()
    return any(authority_current([(person, grant)], at) for person, grant in rows)


def _has_category_peer(session, ctx, category_id, person_id):
    at = now()
    rows = session.execute(
        select(Principal, Grant)
        .join(Grant, (Grant.tenant_id == Principal.tenant_id)
              & (Grant.principal_id == Principal.id))
        .where(Grant.tenant_id == ctx.tenant_id, Grant.category_id == category_id,
               Principal.kind == "human", Principal.id != person_id)
    ).all()
    return any(authority_current([(person, grant)], at) for person, grant in rows)


def admin_track(session, ctx, person, access, *, administrator, pai_status):
    if not administrator:
        return None
    at = now()
    has_framework = bool(session.scalar(select(exists().where(
        FrameworkRevision.tenant_id == ctx.tenant_id,
        FrameworkRevision.state == "published",
    ))))
    human_count = session.scalar(
        select(func.count()).select_from(Principal).where(
            Principal.tenant_id == ctx.tenant_id,
            Principal.kind == "human",
            Principal.active.is_(True),
        )
    ) or 0
    pending_invite = False
    if human_count < 2:
        # Column-level grants forbid reading token_hash on invite tables (P228); select id only.
        pending_invite = bool(session.scalar(select(
            exists(select(WorkspaceInvite.id).where(
                WorkspaceInvite.tenant_id == ctx.tenant_id,
                WorkspaceInvite.revoked_at.is_(None),
                WorkspaceInvite.expires_at > at,
                WorkspaceInvite.used_count < WorkspaceInvite.max_uses,
            )) | exists(select(AccountInvitation.id).where(
                AccountInvitation.tenant_id == ctx.tenant_id,
                AccountInvitation.purpose == "invite",
                AccountInvitation.used_at.is_(None),
                AccountInvitation.revoked_at.is_(None),
                AccountInvitation.expires_at > at,
            ))
        )))

    focus = access[0][0] if access else None
    pm_count = 0
    if focus is not None:
        pm_rows = session.execute(
            select(Principal, Grant)
            .join(Grant, (Grant.tenant_id == Principal.tenant_id)
                  & (Grant.principal_id == Principal.id))
            .where(Grant.tenant_id == ctx.tenant_id, Grant.category_id == focus.id,
                   Grant.product_manager.is_(True), Principal.kind == "human")
        ).all()
        pm_count = sum(1 for p, g in pm_rows if authority_current([(p, g)], at))

    steps = [
        _step(
            "pai_ready", "确认小Pai 可用",
            "启用默认模型并开通个人预算后，同事才能让小Pai 调研、起草和整理进展。",
            "done" if pai_status["ready"] else "ready",
            reason=None if pai_status["ready"] else pai_status["reason"],
            action={"href": _href(area="settings", settings="pai"), "label": "配置小Pai"},
        ),
        _step(
            "publish_framework", "选定 NPI 流程",
            "发布品类 NPI 框架后，新项目可一键采用标准计划（发布是你的具名决定）。",
            "done" if has_framework else "ready",
            action={"href": _href(area="settings", settings="frameworks"),
                    "label": "打开 NPI 框架"},
        ),
    ]
    if human_count >= 2:
        steps.append(_step("invite_colleague", "邀请同事",
                           "生成团队邀请链接或单人邀请，同事加入后即可按品类权限协作。", "done"))
    elif pending_invite:
        steps.append(_step(
            "invite_colleague", "邀请同事",
            "生成团队邀请链接或单人邀请，同事加入后即可按品类权限协作。", "waiting",
            reason="邀请链接已发出，同事完成注册后即可一起协作。",
            action={"href": _href(area="settings", settings="accounts"), "label": "查看邀请"},
        ))
    else:
        steps.append(_step(
            "invite_colleague", "邀请同事",
            "生成团队邀请链接或单人邀请，同事加入后即可按品类权限协作。", "ready",
            action={"href": _href(area="settings", settings="accounts"), "label": "去邀请同事"},
        ))

    if pm_count >= 2:
        steps.append(_step("g0_reviewer", "安排立项评审人",
                           "G0 立项评审需要由另一位有产品管理权限的同事具名批准（P27）。", "done"))
    elif human_count < 2:
        steps.append(_step(
            "g0_reviewer", "安排立项评审人",
            "G0 立项评审需要由另一位有产品管理权限的同事具名批准（P27）。",
            "waiting", reason="先邀请至少一位同事加入工作区，再为其授予产品管理权限。",
        ))
    elif focus is not None:
        steps.append(_step(
            "g0_reviewer", "安排立项评审人",
            "G0 立项评审需要由另一位有产品管理权限的同事具名批准（P27）。", "ready",
            action={"href": _href(area="category", category=str(focus.id)),
                    "label": "打开品类成员"},
        ))
    else:
        steps.append(_step("g0_reviewer", "安排立项评审人",
                           "G0 立项评审需要由另一位有产品管理权限的同事具名批准（P27）。",
                           "waiting", reason="先创建或加入一个品类，再安排评审人。"))
    return {"key": "admin", "title": TRACK_TITLES["admin"], "steps": steps}


def _xiaopai_authorized_categories(session, ctx, category_ids):
    """Active categories where the tenant's single 小Pai identity currently holds a live grant."""
    if not category_ids:
        return set()
    from pdos_next.core.category_scope import active_xiaopai_id

    agent_id = active_xiaopai_id(session, ctx.tenant_id)
    if agent_id is None:
        return set()
    at = now()
    rows = session.execute(
        select(Grant.category_id, Grant.expires_at)
        .where(
            Grant.tenant_id == ctx.tenant_id,
            Grant.principal_id == agent_id,
            Grant.category_id.in_(category_ids),
        )
    ).all()
    return {
        category_id
        for category_id, expires_at in rows
        if expires_at is None or expires_at > at
    }


def product_track(session, ctx, person, access, *, pai_ready=True):
    managed = [category for category, grant in access if grant.product_manager]
    if not managed:
        return None
    ids = [category.id for category in managed]
    focus = next((c for c in managed if c.owner_id == person.id), managed[0])
    authorized_for_pai = _xiaopai_authorized_categories(session, ctx, [focus.id])
    focus_pai_authorized = focus.id in authorized_for_pai
    materials = session.scalar(select(
        exists().where(KnowledgeCurrent.tenant_id == ctx.tenant_id,
                       KnowledgeCurrent.category_id.in_(ids),
                       KnowledgeCurrent.kind.in_(("competitor", "voice")),
                       KnowledgeCurrent.status == "active")
        | exists().where(ParameterCurrent.tenant_id == ctx.tenant_id,
                         ParameterCurrent.category_id.in_(ids))
    ))
    proposals = session.execute(
        select(Proposal.id, Proposal.category_id, Proposal.title, Proposal.status,
               Proposal.owner_id)
        .where(Proposal.tenant_id == ctx.tenant_id, Proposal.owner_id == person.id)
        .order_by(Proposal.created_at.desc(), Proposal.id)
    ).all()
    submitted = session.scalar(select(exists().where(
        ProposalSubmission.tenant_id == ctx.tenant_id, ProposalSubmission.owner_id == person.id,
    )))
    category_href = _href(area="category", category=str(focus.id))
    material_reason = (
        None
        if materials or focus_pai_authorized
        else (
            f"小Pai 在「{focus.name}」尚未授权；请先在品类右侧栏开启「授权小Pai」，"
            "或手动新增/导入表格。"
        )
    )
    steps = [
        _step(
            "category_materials", "给品类补第一批资料",
            "竞品、用户声音和规格字典是起草提案的底稿。",
            "done" if materials else "ready",
            reason=material_reason,
            action={"href": category_href, "label": "打开品类"},
            pai={"kind": "category", "category_id": str(focus.id), "category_name": focus.name,
                 "prompt": f"请帮我调研{focus.name}的公开竞品，整理成可核对的竞品记录；"
                           "不确定的信息保留待补充。"},
            pai_ready=pai_ready and focus_pai_authorized,
        ),
        _step(
            "first_proposal", "起草第一份立项提案",
            "提案回答值不值得做、做成什么样；先私有保存，随时可改。",
            "done" if proposals else "ready",
            action={"href": _href(area="category", category=str(focus.id), focus="proposals"),
                    "label": "新建提案"},
            pai={"kind": "proposal", "category_id": str(focus.id), "category_name": focus.name,
                 "prompt": "请先读取当前品类的竞品、用户声音和规格字典，结合主要场景起草一份"
                           "私有立项提案。缺失信息先问我，提供可编辑候选，确认后保存。"},
            pai_ready=pai_ready,
        ),
    ]
    if submitted:
        steps.append(_step("first_g0_submit", "提交 G0 立项评审",
                           "评审人具名批准后才会建项目。", "done"))
    else:
        pending = next((row for row in proposals if row.status in {"draft", "returned"}), None)
        if pending is None:
            steps.append(_step("first_g0_submit", "提交 G0 立项评审",
                               "评审人具名批准后才会建项目。", "waiting",
                               reason="先起草一份立项提案。"))
        elif not _reviewer_available(session, ctx, pending):
            category = next((c for c, _ in access if c.id == pending.category_id), None)
            owner_is_me = category is not None and category.owner_id == person.id
            steps.append(_step(
                "first_g0_submit", "提交 G0 立项评审", "评审人具名批准后才会建项目。", "waiting",
                reason=("立项评审要由本品类另一位有产品管理权限的同事做。"
                        + ("你是品类负责人，可以在品类成员里为同事授权。" if owner_is_me
                           else "请品类负责人在品类成员里为同事授权。")),
                action={"href": _href(area="category", category=str(pending.category_id)),
                        "label": "打开品类成员"} if owner_is_me else None,
            ))
        else:
            steps.append(_step(
                "first_g0_submit", "提交 G0 立项评审", "评审人具名批准后才会建项目。", "ready",
                action={"href": f"/categories/{pending.category_id}/proposals/{pending.id}",
                        "label": "打开提案"},
            ))
    return {"key": "product", "title": TRACK_TITLES["product"], "steps": steps}


def project_owner_track(session, ctx, person, access, *, administrator=False):
    focus = session.scalar(
        select(Project)
        .where(Project.tenant_id == ctx.tenant_id, Project.owner_id == person.id,
               Project.status == "active")
        .order_by(Project.created_at.desc(), Project.id)
        .limit(1)
    )
    if focus is None:
        return None
    plan_href = _project_href(focus.id, focus.category_id, focus.product_id, "plan")
    team_href = _project_href(focus.id, focus.category_id, focus.product_id, "team")
    tasks_href = _project_href(focus.id, focus.category_id, focus.product_id, "tasks")
    now_href = _project_href(focus.id, focus.category_id, focus.product_id, "now")

    has_plan = bool(session.scalar(select(exists().where(
        PlanRevision.tenant_id == ctx.tenant_id,
        PlanRevision.project_id == focus.id,
        PlanRevision.status == "applied",
    ))))
    has_framework = focus.framework_id is not None or bool(session.scalar(select(exists().where(
        FrameworkRevision.tenant_id == ctx.tenant_id,
        FrameworkRevision.category_id == focus.category_id,
        FrameworkRevision.state == "published",
    ))))
    team_count = session.scalar(
        select(func.count()).select_from(ProjectMember).where(
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.project_id == focus.id,
            ProjectMember.left_at.is_(None),
        )
    ) or 0
    assigned_other = bool(session.scalar(select(exists().where(
        WorkTaskCurrent.tenant_id == ctx.tenant_id,
        WorkTaskCurrent.project_id == focus.id,
        WorkTaskCurrent.state.in_(
            ("assigned", "accepted", "in_progress", "submitted", "completed")
        ),
        WorkTaskVersion.id == WorkTaskCurrent.version_id,
        WorkTaskVersion.body["assignee_id"].astext.is_not(None),
        WorkTaskVersion.body["assignee_id"].astext != str(person.id),
    ))))
    has_cadence = focus.id in batch_cadence_states(session, ctx.tenant_id, [focus.id], {})
    team_why = "把参与本项目的同事加入团队并标出角色，他们才能看到项目资料和任务。"
    plan_why = "计划定下阶段、交付物和预估工期，后面才能按阶段分派任务。"

    steps = []
    if has_plan:
        steps.append(_step("project_plan", "采用首版计划", plan_why, "done"))
    elif has_framework:
        steps.append(_step("project_plan", "采用首版计划", plan_why, "ready",
                           action={"href": plan_href, "label": "打开计划"}))
    else:
        steps.append(_step(
            "project_plan", "采用首版计划", plan_why, "waiting",
            reason=("本品类还没有已发布的 NPI 流程。可以先在「设置 → NPI 框架」发布，"
                    "或在计划页手动编制。"
                    if administrator
                    else "本品类还没有已发布的 NPI 流程，请管理员先发布后再一键采用，"
                         "或先在计划页手动编制。"),
            action=({"href": _href(area="settings", settings="frameworks"), "label": "去发布框架"}
                    if administrator else {"href": plan_href, "label": "打开计划"}),
        ))

    if team_count >= 2:
        steps.append(_step("project_team", "组建团队", team_why, "done"))
    elif _has_category_peer(session, ctx, focus.category_id, person.id):
        steps.append(_step("project_team", "组建团队", team_why, "ready",
                           action={"href": team_href, "label": "打开团队"}))
    else:
        category = next((c for c, _ in access if c.id == focus.category_id), None)
        owner_is_me = category is not None and category.owner_id == person.id
        steps.append(_step(
            "project_team", "组建团队", team_why, "waiting",
            reason=("想加的同事还没有本品类权限。"
                    + ("你是品类负责人，可以在品类成员里为同事授权。" if owner_is_me
                       else "请品类负责人先在品类成员里为同事授权。")),
            action={"href": _href(area="category", category=str(focus.category_id)),
                    "label": "打开品类成员"} if owner_is_me else None,
        ))

    if assigned_other:
        steps.append(_step("first_task_assign", "分派第一项任务",
                           "分派给同事后，对方在「我的工作」承接并给出承诺日期。", "done"))
    elif team_count < 2:
        steps.append(_step("first_task_assign", "分派第一项任务",
                           "分派给同事后，对方在「我的工作」承接并给出承诺日期。", "waiting",
                           reason="先把至少一位同事加入团队，再分派任务。"))
    else:
        steps.append(_step("first_task_assign", "分派第一项任务",
                           "分派给同事后，对方在「我的工作」承接并给出承诺日期。", "ready",
                           action={"href": tasks_href, "label": "打开任务"}))

    steps.append(_step(
        "project_cadence", "设状态更新周期",
        "定好周报周期后，到期前小Pai 可起草进展，负责人一次确认发布。",
        "done" if has_cadence else "ready",
        action={"href": now_href, "label": "打开概览"},
    ))
    return {"key": "project_owner", "title": f"{TRACK_TITLES['project_owner']} · {focus.name}",
            "steps": steps}


def member_track(session, ctx, person, access, *,
                 administrator=False, has_managed=False, pai_ready=True):
    if not access or administrator:
        return None
    memberships = session.execute(
        select(Project, Principal.name)
        .join(ProjectMember, (ProjectMember.tenant_id == Project.tenant_id)
              & (ProjectMember.project_id == Project.id))
        .join(Principal, (Principal.tenant_id == Project.tenant_id)
              & (Principal.id == Project.owner_id))
        .where(ProjectMember.tenant_id == ctx.tenant_id,
               ProjectMember.principal_id == person.id,
               ProjectMember.left_at.is_(None),
               Project.status == "active")
        .order_by(ProjectMember.joined_at.desc(), Project.id)
    ).all()
    my_tasks = session.execute(
        select(WorkTaskCurrent.state, Project.id, Project.category_id,
               Project.product_id, Project.name)
        .join(WorkTaskVersion, WorkTaskVersion.id == WorkTaskCurrent.version_id)
        .join(Project, (Project.tenant_id == WorkTaskCurrent.tenant_id)
              & (Project.id == WorkTaskCurrent.project_id))
        .where(WorkTaskCurrent.tenant_id == ctx.tenant_id,
               WorkTaskVersion.body["assignee_id"].astext == str(person.id),
               WorkTaskCurrent.state != "cancelled")
        .order_by(WorkTaskCurrent.created_at.desc(), WorkTaskCurrent.id)
    ).all()
    non_owner_member = any(proj.owner_id != person.id for proj, _ in memberships)
    if has_managed and not non_owner_member and not my_tasks:
        return None

    accepted_any = any(
        row.state in {"accepted", "in_progress", "submitted", "completed"} for row in my_tasks
    )
    progressed_any = any(
        row.state in {"in_progress", "submitted", "completed"} for row in my_tasks
    )

    steps = []
    if accepted_any:
        steps.append(_step("accept_first_task", "承接第一项任务",
                           "承接表示你确认接下任务并给出预计完成日期。", "done"))
    else:
        assigned = next((row for row in my_tasks if row.state == "assigned"), None)
        if assigned is not None:
            steps.append(_step(
                "accept_first_task", "承接第一项任务",
                "承接表示你确认接下任务并给出预计完成日期。", "ready",
                action={"href": _project_href(assigned.id, assigned.category_id,
                                              assigned.product_id, "tasks"),
                        "label": "去承接任务"},
            ))
        elif memberships:
            proj, owner_name = memberships[0]
            steps.append(_step(
                "accept_first_task", "承接第一项任务",
                "承接表示你确认接下任务并给出预计完成日期。", "waiting",
                reason=f"你已加入「{proj.name}」，负责人是 {owner_name}；分派任务后会出现在这里。",
            ))
        else:
            cats = "、".join(f"「{c.name}」（{LEVELS[_level(g)]}）" for c, g in access[:3])
            steps.append(_step(
                "accept_first_task", "承接第一项任务",
                "承接表示你确认接下任务并给出预计完成日期。", "waiting",
                reason=f"你已加入{cats}。项目负责人把你加入团队并分派任务后，任务会出现在这里。",
            ))

    if progressed_any:
        steps.append(_step("first_progress_update", "第一次报进展",
                           "开工或提交成果后，项目负责人就能看到真实进展。", "done"))
    else:
        accepted = next((row for row in my_tasks if row.state == "accepted"), None)
        if accepted is not None:
            cat_name = next((c.name for c, _ in access if c.id == accepted.category_id), "")
            steps.append(_step(
                "first_progress_update", "第一次报进展",
                "开工或提交成果后，项目负责人就能看到真实进展。", "ready",
                action={"href": _project_href(accepted.id, accepted.category_id,
                                              accepted.product_id, "tasks"),
                        "label": "打开任务"},
                pai={"kind": "work_item", "category_id": str(accepted.category_id),
                     "category_name": cat_name, "product_id": str(accepted.product_id),
                     "project_id": str(accepted.id), "project_name": accepted.name,
                     "prompt": f"帮我把「{accepted.name}」这段任务进展整理成任务更新："},
                pai_ready=pai_ready,
            ))
        else:
            steps.append(_step("first_progress_update", "第一次报进展",
                               "开工或提交成果后，项目负责人就能看到真实进展。", "waiting",
                               reason="先承接一项任务，再开工或提交成果。"))

    if pai_ready:
        has_run = bool(session.scalar(select(exists().where(
            AgentRun.tenant_id == ctx.tenant_id,
            AgentRun.requester_id == person.id,
            AgentRun.state.in_(("completed", "partial")),
        ))))
        steps.append(_step(
            "first_pai_question", "问小Pai 一个工作问题",
            "小Pai 按你的权限帮你查待办、整理进展或对比资料差异。",
            "done" if has_run else "ready",
            pai={"kind": "personal", "prompt": "我手上有哪些任务和待办？"},
            pai_ready=True,
        ))
    return {"key": "member", "title": TRACK_TITLES["member"], "steps": steps}


def management_track(session, ctx, person, *, preferences):
    if preferences.role != "management" and preferences.default_home != "cockpit":
        return None
    has_summary = bool(session.scalar(select(exists().where(
        AutomationRuleCurrent.tenant_id == ctx.tenant_id,
        AutomationRuleCurrent.owner_id == person.id,
        AutomationRuleCurrent.state == "active",
        AutomationRuleVersion.id == AutomationRuleCurrent.version_id,
        func.jsonb_typeof(AutomationRuleVersion.spec["personal_summary"]) == "object",
    ))))
    steps = [
        _step(
            "default_cockpit", "打开时直接进驾驶舱",
            "把默认首页设为管理者首页，打开就能看到项目健康度、延期和本周变化。",
            "done" if preferences.default_home == "cockpit" else "ready",
            action={"href": _href(area="settings", settings="preferences"),
                    "label": "设为默认首页"},
        ),
        _step(
            "weekly_summary", "开每周摘要",
            "启用本人结构摘要规则，定期汇总关注项目的进展与风险（不调用模型）。",
            "done" if has_summary else "ready",
            action={"href": _href(area="settings", settings="pai"), "label": "配置我的摘要"},
        ),
    ]
    return {"key": "management", "title": TRACK_TITLES["management"], "steps": steps}


def _view(session, ctx, person, row):
    access = _access(session, ctx, person)
    dismissed = set(row.dismissed_tracks if row else [])
    administrator = bool(session.scalar(text("SELECT public.account_administrator()")))
    preferences = _preferences(session, ctx)
    pai_status = _pai_status(session, ctx, person, administrator=administrator)
    has_managed = any(grant.product_manager for _, grant in access)
    tracks = []
    for track in (
        admin_track(session, ctx, person, access,
                    administrator=administrator, pai_status=pai_status),
        product_track(session, ctx, person, access, pai_ready=pai_status["ready"]),
        project_owner_track(session, ctx, person, access, administrator=administrator),
        member_track(session, ctx, person, access, administrator=administrator,
                     has_managed=has_managed, pai_ready=pai_status["ready"]),
        management_track(session, ctx, person, preferences=preferences),
    ):
        if track is None:
            continue
        track["dismissed"] = track["key"] in dismissed
        track["completed"] = all(step["state"] == "done" for step in track["steps"])
        tracks.append(track)
    open_tracks = [t for t in tracks if not t["dismissed"] and not t["completed"]]
    return {
        "revision": row.revision if row else 0,
        "welcome": {
            "seen": bool(row and row.welcomed_at),
            "name": person.name,
            "administrator": administrator,
            "role": preferences.role,
            "default_home": preferences.default_home,
            "pai_status": pai_status,
            "access": [{
                "category_id": str(category.id), "name": category.name,
                "level": _level(grant), "level_label": LEVELS[_level(grant)],
                "owner": category.owner_id == person.id,
            } for category, grant in access],
        },
        "tracks": tracks,
        "seen_hints": list(row.seen_hints) if row else [],
        "show_card": bool(open_tracks),
        "updated_at": row.updated_at.isoformat() if row else None,
    }


def read(session, ctx):
    person = _identity(session, ctx)
    return _view(session, ctx, person, _row(session, ctx))


def readiness_diagnostics(session, ctx):
    """Deterministic workspace & NPI readiness facts under the requester's own RLS (S5)."""
    from pdos_next.agent.governance.skill_qualification import is_pilot
    from pdos_next.agent.session.models import TenantSkillEnablement
    from pdos_next.agent.skill_packages import SkillCatalog

    person = _identity(session, ctx)
    access = _access(session, ctx, person)
    view = _view(session, ctx, person, _row(session, ctx))
    administrator = bool(view["welcome"]["administrator"])
    pai_status = view["welcome"]["pai_status"]
    at = now()
    pilot = is_pilot(session, ctx.tenant_id)
    cat_ids = [category.id for category, _ in access[:20]]
    authorized_ids = _xiaopai_authorized_categories(session, ctx, cat_ids)
    published_fw_cats = set(
        session.scalars(
            select(FrameworkRevision.category_id).where(
                FrameworkRevision.tenant_id == ctx.tenant_id,
                FrameworkRevision.state == "published",
            )
        ).all()
    )
    human_count = (
        session.scalar(
            select(func.count())
            .select_from(Principal)
            .where(
                Principal.tenant_id == ctx.tenant_id,
                Principal.kind == "human",
                Principal.active.is_(True),
            )
        )
        or 0
    )
    active_projects = (
        session.scalar(
            select(func.count())
            .select_from(Project)
            .where(
                Project.tenant_id == ctx.tenant_id,
                Project.category_id.in_(cat_ids) if cat_ids else False,
                Project.status == "active",
            )
        )
        or 0
    )

    knowledge_counts = {}
    parameter_counts = {}
    reviewer_counts = {}
    if cat_ids:
        for cid, kind, cnt in session.execute(
            select(KnowledgeCurrent.category_id, KnowledgeCurrent.kind, func.count())
            .where(
                KnowledgeCurrent.tenant_id == ctx.tenant_id,
                KnowledgeCurrent.category_id.in_(cat_ids),
                KnowledgeCurrent.status == "active",
                KnowledgeCurrent.kind.in_(("competitor", "voice", "regulation")),
            )
            .group_by(KnowledgeCurrent.category_id, KnowledgeCurrent.kind)
        ).all():
            knowledge_counts.setdefault(cid, {})[kind] = cnt
        for cid, cnt in session.execute(
            select(ParameterCurrent.category_id, func.count())
            .where(
                ParameterCurrent.tenant_id == ctx.tenant_id,
                ParameterCurrent.category_id.in_(cat_ids),
            )
            .group_by(ParameterCurrent.category_id)
        ).all():
            parameter_counts[cid] = cnt
        for cid, peer, grant in session.execute(
            select(Grant.category_id, Principal, Grant)
            .join(
                Grant,
                (Grant.tenant_id == Principal.tenant_id) & (Grant.principal_id == Principal.id),
            )
            .where(
                Grant.tenant_id == ctx.tenant_id,
                Grant.category_id.in_(cat_ids),
                Grant.product_manager.is_(True),
                Principal.kind == "human",
            )
        ).all():
            if not authority_current([(peer, grant)], at):
                continue
            if peer.id != person.id or pilot:
                reviewer_counts[cid] = reviewer_counts.get(cid, 0) + 1

    catalog = SkillCatalog()
    enablements = {
        row.skill_key: bool(row.enabled)
        for row in session.scalars(
            select(TenantSkillEnablement).where(TenantSkillEnablement.tenant_id == ctx.tenant_id)
        )
    }
    all_skill_keys = sorted(item["key"] for item in catalog.index)
    enabled_skills = [key for key in all_skill_keys if enablements.get(key, False)]
    disabled_skills = [key for key in all_skill_keys if not enablements.get(key, False)]

    categories = []
    gaps = []
    if not pai_status["ready"]:
        gaps.append(pai_status["reason"] or "小Pai 默认模型或个人预算尚未就绪。")
    if not published_fw_cats:
        gaps.append("尚未发布 NPI 框架（有预设但未具名发布，可在「设置 → NPI 框架」发布）。")
    if human_count < 2 and not pilot:
        gaps.append(
            "工作区当前只有 1 位成员，G0 评审需要另一位具备本品类产品管理权限的同事"
            "（可在「设置 → 账户与邀请」邀请同事）。"
        )
    if not cat_ids:
        gaps.append("当前还没有可访问的产品品类，请先创建品类或由管理员授权。")

    for category, grant in access[:20]:
        kc = knowledge_counts.get(category.id, {})
        competitors = kc.get("competitor", 0)
        voices = kc.get("voice", 0)
        regulations = kc.get("regulation", 0)
        parameters = parameter_counts.get(category.id, 0)
        has_fw = category.id in published_fw_cats
        pai_auth = category.id in authorized_ids
        reviewers = reviewer_counts.get(category.id, 0)
        categories.append(
            {
                "category_id": str(category.id),
                "name": category.name,
                "product_manager": bool(grant.product_manager),
                "xiaopai_authorized": pai_auth,
                "has_published_framework": has_fw,
                "eligible_g0_reviewers": reviewers,
                "materials": {
                    "competitors": competitors,
                    "voices": voices,
                    "parameters": parameters,
                    "regulations": regulations,
                },
            }
        )
        if not pai_auth:
            gaps.append(f"品类「{category.name}」尚未授权小Pai（请在品类页右侧栏开启「授权小Pai」）。")
        if competitors + voices + parameters + regulations == 0:
            gaps.append(f"品类「{category.name}」的竞品、用户声音、规格字典与法规认证资料目前全为空。")
        if grant.product_manager and reviewers == 0 and human_count >= 2:
            gaps.append(
                f"品类「{category.name}」还没有其他具备产品管理权限的同事可担任 G0 评审人。"
            )

    if disabled_skills:
        gaps.append(
            f"小Pai 技能已启用 {len(enabled_skills)} 项，仍有 {len(disabled_skills)} 项处于关闭状态"
            f"（可在「设置 → 小Pai 与模型 → 技能」按需开启）。"
        )
    if active_projects == 0:
        gaps.append(
            "当前还没有在办项目（完成 G0 立项批准后会自动建项目，"
            "之后才能开展 EVT/DVT/PVT、试模与验证）。"
        )

    open_steps = [
        {
            "key": step["key"],
            "track": track["title"],
            "title": step["title"],
            "state": step["state"],
            "why": step["reason"] or step["why"],
            "action": step["action"]["label"] if step["action"] else None,
        }
        for track in view["tracks"]
        if not track["dismissed"] and not track["completed"]
        for step in track["steps"]
        if step["state"] != "done"
    ]
    return {
        "administrator": administrator,
        "pilot_self_review_enabled": pilot,
        "pai_status": pai_status,
        "human_members": human_count,
        "published_framework_count": len(published_fw_cats),
        "active_projects": active_projects,
        "categories": categories,
        "skills": {
            "enabled_count": len(enabled_skills),
            "disabled_count": len(disabled_skills),
            "enabled": enabled_skills,
            "disabled": disabled_skills,
        },
        "open_steps": open_steps,
        "gaps": gaps,
    }


def assistant_summary(session, ctx):
    """Same server facts as the card for my_work.read (OB-8); omitted once done or dismissed."""
    view = read(session, ctx)
    if not view["show_card"]:
        return None
    open_tracks = [t for t in view["tracks"] if not t["dismissed"] and not t["completed"]]
    rank = {"ready": 0, "waiting": 1, "done": 2}
    steps = sorted(
        [
            {
                "key": step["key"],
                "track": track["title"],
                "title": step["title"],
                "state": step["state"],
                "why": step["reason"] or step["why"],
                "action": step["action"]["label"] if step["action"] else None,
            }
            for track in open_tracks
            for step in track["steps"]
            if step["state"] != "done"
        ],
        key=lambda item: rank[item["state"]],
    )[:5]
    if not steps:
        return None
    return {"tracks": [track["title"] for track in open_tracks], "steps": steps}


def save(session, ctx, data: OnboardingAction):
    person = _identity(session, ctx)
    key = int(digest(["personal-onboarding", ctx.tenant_id, ctx.requester_id])[:16], 16)
    if key >= 2**63:
        key -= 2**64
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    row = _row(session, ctx)
    welcomed = row.welcomed_at if row else None
    dismissed = list(row.dismissed_tracks) if row else []
    seen_hints = list(row.seen_hints) if row else []
    if data.action == "welcome_seen":
        welcomed = welcomed or now()
    elif data.action == "dismiss_track":
        dismissed = dismissed if data.track in dismissed else [*dismissed, data.track]
    elif data.action == "hint_seen":
        seen_hints = seen_hints if data.hint in seen_hints else [*seen_hints, data.hint]
    else:
        dismissed, seen_hints = [], []
    if row and (welcomed, dismissed, seen_hints) == (
        row.welcomed_at, list(row.dismissed_tracks), list(row.seen_hints)
    ) or (row is None and welcomed is None and not dismissed and not seen_hints):
        return _view(session, ctx, person, row)  # replay of a value already in place
    revision = row.revision if row else 0
    if data.expected_revision != revision:
        raise DomainError("VERSION_CONFLICT", "起步指引已在别处更新，请重新读取。", 409)
    at = now()
    if row is None:
        row = PersonalOnboarding(tenant_id=ctx.tenant_id, owner_id=ctx.requester_id,
                                 revision=1, welcomed_at=welcomed, dismissed_tracks=dismissed,
                                 seen_hints=seen_hints, updated_at=at)
        session.add(row)
    else:
        row.revision += 1
        row.welcomed_at = welcomed
        row.dismissed_tracks = dismissed
        row.seen_hints = seen_hints
        row.updated_at = at
    session.flush()
    return _view(session, ctx, person, row)
