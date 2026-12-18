"""Select an evaluated model from server-owned task and tenant facts before dispatch."""

import re

from pdos_next.agent.domain_bindings.category_interview import run_requires_research
from pdos_next.agent.kernel.daily_reply import PROFILE
from pdos_next.agent.model_configuration.persistence import SessionConfigurationStore
from pdos_next.agent.session.model_binding import (
    DEFAULT_TIER_POLICY,
    TASK_ROUTING_KEY,
    TIER_POLICY_KEY,
    FrozenTaskRouting,
)
from pdos_next.agent.session.work_state import user_goal
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

_ANALYSIS = re.compile(
    r"根因分析|分析.{0,12}(?:根因|原因并|权衡|取舍)|(?:制定|设计|拟定|编制|生成).{0,18}"
    r"(?:验证方案|实施方案|完整方案|项目计划|试制计划|排期计划)|"
    r"(?:对比|比较|评估|权衡).{1,80}(?:方案|优劣|取舍|风险|推荐|建议)|"
    r"可行性分析|多方案|跨项目分析|深入分析|深度调研|"
    r"\b(?:root[- ]cause analysis|analy[sz]e the root cause|trade[- ]off analysis|"
    r"compare .{1,80}(?:recommend|alternatives|trade[- ]offs)|"
    r"(?:design|develop|create) (?:a |an )?(?:validation|implementation|project) plan)\b",
    re.IGNORECASE,
)
_LOOKUP_CLAUSE = re.compile(
    r"(?:请(?:帮我)?|帮我|帮忙)?(?:查一下|查下|看一下|看下|看看|查看|列出|告诉我|汇总(?:一下|下)?|梳理(?:一下|下)?)?(?:"
    r"(?:我(?:的|手头|名下)?(?:今天|本周|现在|目前)?(?:的)?(?:待办(?:事项)?|工作(?:情况|进度)?|任务(?:进度|清单|情况)?)|"
    r"(?:今天|本周|现在|目前)的?(?:待办(?:事项)?|工作(?:情况|进度)?|任务(?:进度|清单|情况)?))|"
    r"(?:(?:这个|当前|本|我的|我负责的|[\u4e00-\u9fffA-Za-z0-9_-]{1,16})项目(?:现在|目前|各自)?(?:(?:的|什么)?(?:进度|状态|阶段|负责人|风险|问题|健康度|排期|计划|成员|团队|卡点)|(?:到|在)哪个阶段|卡在哪(?:里)?|有没有(?:延期|风险|逾期|阻塞|未关闭问题)))|"
    r"(?:我(?:今天|本周|现在|目前|手头)?(?:有哪些|有什么|还有什么|有没有|要做什么|需要做什么)(?:事(?:情)?|待办|任务|承诺|工作|需要我(?:处理|决定|确认|验证|拍板)的事)?(?:没处理|要处理|要做)?)|"
    r"(?:我(?:现在|目前)?(?:负责|参与)?的?项目(?:各自)?(?:在|到)哪个阶段)|"
    r"(?:(?:现在|目前|当前)?有没有(?:延期|逾期|风险|阻塞|未关闭(?:的)?问题|待处理事项)(?:[或和及]需要我(?:处理|确认|验证|拍板)的事)?)|"
    r"(?:(?:哪些|有什么|有哪些)(?:项目|任务|事项)?(?:有|存在)?(?:风险|延期|逾期|阻塞|未关闭(?:的)?问题))|"
    r"(?:谁负责(?:这个|当前|本)?(?:项目|任务))|"
    r"(?:工作区|立项|NPI)?(?:就绪度|还缺什么(?:不能立项)?)|"
    r"(?:下一步(?:该谁做什么|做什么))"
    r")(?:是什么|怎么样了?|如何|是谁|有哪些|没处理|要处理|要做|情况)?|"
    r"(?:list my (?:tasks|todos|projects)|"
    r"(?:what is|show me|check) (?:the |this |my )?(?:project(?:[’']s)?|work|task)s? "
    r"(?:status|progress|stage|risks?))",
    re.IGNORECASE,
)
_WRITE_VERB = re.compile(
    r"更新|修改|创建|新建|起草|生成|删除|提交|批准|发布|分派|指派|发给|转发|写入|登记|记录|拆解|安排|补充|"
    r"\b(?:update|create|draft|delete|submit|approve|publish|assign|send|write)\b",
    re.IGNORECASE,
)


def _is_status_lookup(goal: str) -> bool:
    if not goal or _WRITE_VERB.search(goal):
        return False
    clauses = [part.strip() for part in re.split(r"[，,？?；;。!！]+", goal) if part.strip()]
    return bool(clauses) and len(clauses) <= 3 and all(
        _LOOKUP_CLAUSE.fullmatch(clause) for clause in clauses
    )


def requested_tier(run):
    versions = run.versions
    if (versions.get("assistant_depth") or {}).get("mode") == "deep":
        return "reasoning", "deep_lookup"
    if versions.get("npi_g0") or run_requires_research(run):
        return "reasoning", "planning_or_research"
    if len(run.read_sources) >= 3:
        return "reasoning", "multiple_sources"
    goal = user_goal(run.goal).strip()
    daily = versions.get("reply_profile") == PROFILE
    if daily:
        # Classify the instruction, not a quoted passage supplied for translation/summary.
        goal = re.split(r"[:：]", goal, maxsplit=1)[0]
        definition = re.fullmatch(r"(?:什么是|what (?:is|are) ).{1,40}[？?。]*", goal, re.I)
        if definition and not re.search(r"[，,；;。]|并|以及|\band\b", goal.rstrip("。"), re.I):
            return "fast", "standalone_question"
    if _ANALYSIS.search(goal):
        return "reasoning", "analytical_goal"
    if daily:
        return "fast", "standalone_question"
    if not run.read_sources and _is_status_lookup(goal):
        return "fast", "status_lookup"
    return "standard", "ordinary_task"


def candidates(rows, tenant_id, main_digest):
    return [r for r in rows if r.tenant_id == tenant_id and r.main_digest == main_digest]


def registration_digest(row):
    return digest(row.model_dump(mode="json"))


def freeze_at_start(session, run, ports):
    configuration = getattr(ports, "routing_configuration", None)
    if configuration is None or TASK_ROUTING_KEY in run.versions:
        return
    try:
        config = configuration()
    except DomainError as error:
        if error.code != "SOURCE_UNAVAILABLE":
            raise
        # A missing host cannot authorize an alternate. Keep admission and the
        # durable failure/recovery path available, including for scheduled rules.
        config = None
    try:
        head = SessionConfigurationStore(session).current(run.tenant_id)
    except DomainError as error:
        if error.code != "SOURCE_UNAVAILABLE":
            raise
        head = None  # Same as above: admit, and let the Worker fail the run durably.
    base = head.binding_digest if head and head.enabled else None
    requested, reason = requested_tier(run)
    main = next((r for r in candidates(config.task_models if config else (), run.tenant_id, base)
                 if r.tier == requested), None)
    parent = main.candidate_digest if main else base
    policy = config.profile_tiers() if config else DEFAULT_TIER_POLICY
    routes = {"main": registration_digest(main)} if main else {}
    for row in candidates(config.subtask_models if config else (), run.tenant_id, parent):
        if row.tier != "standard" and row.tier == policy.tier(row.isolation):
            routes[row.isolation] = registration_digest(row)
    decision = FrozenTaskRouting(
        requested=requested, tier=main.tier if main else "standard", reason=reason,
        baseline_digest=base, registrations=routes,
    )
    run.versions = {
        **run.versions, "subtask_routing": 1, TIER_POLICY_KEY: policy.snapshot(),
        TASK_ROUTING_KEY: decision.model_dump(mode="json"),
    }


def resolve_choices(config, tenant_id, head, decision, isolation):
    """Recheck both whitelist registrations, including the root of a child evaluation."""
    def registered(rows, key, parent):
        expected = decision.registrations.get(key)
        if expected is None:
            return None
        for row in candidates(rows, tenant_id, parent):
            if getattr(row, "isolation", "main") != key:
                continue
            if key == "main" and row.tier != decision.tier:
                continue
            if registration_digest(row) == expected:
                return row
        raise DomainError("VERSION_CONFLICT", "本次运行登记的模型路由已撤回或变化。")

    main = registered(config.task_models, "main", head.binding_digest)
    child = None
    if isolation != "main" and isolation in decision.registrations:
        child = registered(config.subtask_models, isolation,
                           main.candidate_digest if main else head.binding_digest)
    return main, child
