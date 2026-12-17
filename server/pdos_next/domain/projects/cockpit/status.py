"""Where one project stands, for 小Pai: the overview page's own stage, health, next node,
concept cost and open issues.

It runs the overview's readers and rules, so an answer agrees with the page. It leaves
out the page's actions, team, build and duty sections; those have their own reads.
Every number here is computed by these rules. A section that cannot be read says so.
"""

from sqlalchemy import func, select

from pdos_next.domain.projects import tracking

from . import deadlines, rules
from .overview import (
    _governance,
    _health,
    _next_build,
    _next_node,
    _People,
    _section,
    _stage,
)
from .progress import progress as task_progress

VERSION = "project-status/v1"
ISSUE_LIMIT = 20
# The first real-model ask (2026-11-29) read this, then went on to read commitments,
# tasks, the plan and the specification for a question this result already answered.
GUIDANCE = (
    "阶段、健康度及依据、逾期任务、下一节点与延期天数、任务进度（已完成、按计划应完成、落后几项）、概念成本、未关问题、未关风险、"
    "七天内到期（任务与立项待办）、超期外部等待、下一轮试制（名称、数量、计划起止）、"
    "当前阶段评审指标（如 EVT 主要功能通过率、PVT 整机直通率，在下一节点的出口成果里）、"
    "问题页各类型未关闭与已关闭数、治理页出口项就绪数与指标达标数都已在本结果内。"
    "未关问题只含问题与质量问题，风险另列在未关风险里，与概览页一致。"
    "只问这些时直接据此回答，不必再读计划、任务、规格或产品基线。"
    "某个 Build 的批次数、样件数、测试运行数与覆盖、试产首遍良率与最终合格率，"
    "用 build.read 带 build_id 读取结果里的 figures，与 Build 页同源。"
    "值为空或状态为未知，表示尚未登记或无法比较，如实说明，不代表读取失败。"
)


def _overdue(gov, health, people):
    """P253: open tasks past their own due date."""
    return [
        {
            "task_id": item["task_id"],
            "title": item["title"],
            "due_at": item["due_at"],
            "assignee": people(item["assignee_id"]) if item.get("assignee_id") else None,
        }
        for item in gov.get("overdue_tasks") or ()
    ]

def _open_issues(s, ctx, project_id, people, *, include_private):
    from pdos_next.domain.quality.execution.models import QualityIssueVersion

    query = tracking.open_quality_query(ctx, [project_id])
    if not include_private:
        # RLS lets the requester read their own private issues. A run that is not bound
        # to private project context must not carry them out.
        query = query.where(QualityIssueVersion.visibility != "private")
    # D876: the overview's 未关问题 counts issues and quality issues; risks are their own block.
    issues = tracking.open_issue_summaries(s, ctx, project_id, people, types=("issue",))
    for row in s.scalars(query):
        snapshot = row.issue_snapshot or {}
        issues.append(
            {
                "id": str(row.issue_id),
                "revision": row.revision,
                "type": "quality",
                "type_label": "质量问题",
                "title": snapshot.get("title") or "未命名问题",
                "status": row.status,
                "risk": snapshot.get("risk"),
                "risk_label": rules.ISSUE_RISK_NAMES.get(snapshot.get("risk"), "未分级"),
                "owner": people(row.owner_id),
                "recorded_at": row.created_at.isoformat(),
            }
        )
    issues.sort(key=rules.issue_key)
    return {
        "available": True,
        "total": len(issues),
        "items": issues[:ISSUE_LIMIT],
        "truncated": len(issues) > ISSUE_LIMIT,
    }


def _open_risks(s, ctx, project_id, people):
    """The overview's risk block: open risk-type items of the one issue list (P258)."""
    risks = tracking.open_issue_summaries(s, ctx, project_id, people, types=("risk",))
    risks.sort(key=rules.issue_key)
    return {
        "available": True,
        "total": len(risks),
        "items": risks[:ISSUE_LIMIT],
        "truncated": len(risks) > ISSUE_LIMIT,
    }


def _listed(items):
    return {
        "available": True,
        "total": len(items),
        "items": items[:ISSUE_LIMIT],
        "truncated": len(items) > ISSUE_LIMIT,
    }


def status(s, ctx, product, project, *, include_private=False):
    at = s.scalar(select(func.transaction_timestamp()))
    people = _People(s, ctx)
    gov = _section(lambda: _governance(s, ctx, product.id, project.id))
    if gov.get("available") is False:
        missing = {"available": False, "reason": gov["reason"]}
        stage, health, next_node = {**missing, "stages": []}, dict(missing), dict(missing)
        overdue = dict(missing)
        gate_counts = dict(missing)
    else:
        stage, health = _stage(gov), _health(gov, at)
        next_node = _next_node(gov, people)
        next_node["delay_days"] = rules.delay_days(gov["timeline"] if gov["stages"] else None)
        overdue = {"available": True, "items": _overdue(gov, health, people)}
        # D981: the governance page's 出口项 X/Y 就绪 · 指标 X/Y 达标, the same counts.
        gate_counts = {"available": True, **gov["gate"]["counts"]}
    cost = _section(lambda: tracking.project_cost(s, ctx, project))
    # Whether this reader may edit the estimate is a page affordance, not a project fact.
    cost.pop("can_edit", None)
    return {
        "version": VERSION,
        "as_of": at.isoformat(),
        "project_id": str(project.id),
        "project_revision": project.revision,
        "product_id": str(product.id),
        "project": {
            "name": project.name,
            "status": project.status,
            "owner": people(project.owner_id),
            "product": {"id": str(product.id), "name": product.name},
        },
        "stage": stage,
        "health": health,
        "overdue_tasks": overdue,
        "next_node": next_node,
        "progress": _section(lambda: task_progress(s, ctx, project, stage.get("current"), at=at)),
        "concept_cost": cost,
        "open_issues": _section(
            lambda: _open_issues(s, ctx, project.id, people, include_private=include_private)
        ),
        "open_risks": _section(lambda: _open_risks(s, ctx, project.id, people)),
        # D981: the issue page's 未关闭 N · 已关闭 M per type, from the same counter.
        "issue_counts": _section(lambda: {"available": True, **tracking.project_issue_counts(
            s, ctx, project.id, include_private=include_private
        )}),
        "gate_counts": gate_counts,
        # D981: the overview's 未来 7 天到期 and 超期外部等待, from the same definitions.
        "due_soon": _section(lambda: _listed(deadlines.due_soon(
            s, ctx, product.id, project, people, at=at, include_private=include_private
        ))),
        "due_soon_window_days": rules.DUE_SOON_DAYS,
        "next_build": _section(lambda: _next_build(
            s, ctx, product.id, project.id, include_private=include_private
        )),
        "overdue_waits": _section(lambda: _listed(deadlines.overdue_waits(
            deadlines.read_waits(s, ctx, product.id, project), people,
            include_private=include_private,
        ))),
        "same_source_as": "project_overview",
        "guidance": GUIDANCE,
    }
