"""A status update drafted from what the project already recorded (D812, PJ12, P239).

The owner's form used to open with two empty boxes and every task to tick. This read
puts the period's recorded facts into the two texts and picks the tasks they mention:
what was accepted, handed in, started, assigned or returned since the last update, the
stage, health with its reason, the next node against its baseline, the concept cost and
the open issues. It is computed by rules from the same reads the overview uses. No model
runs, nothing is judged or estimated, and nothing is written: the owner edits the text
and publishes through the ordinary confirmed command.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select

from pdos_next.core.models import Principal, now
from pdos_next.core.service import require_access
from pdos_next.domain.projects.cockpit.rules import DUE_SOON_DAYS, due_soon

from . import business_days, owner
from .models import (
    ProjectStatusUpdate,
    WorkTaskCurrent,
    WorkTaskVersion,
)

VERSION = "status-draft/v1"
FIRST_PERIOD = timedelta(days=7)
NAMED = 8  # titles written out per line; the rest are counted
TEXT_LIMIT = 4000
SOURCE_LIMIT = 3
ACTIVE = ("accepted", "in_progress")
GROUPS = ("accepted", "submitted", "started", "ongoing", "assigned", "returned", "unassigned")
NO_STEPS = "暂无已登记的下一步，请补充。"
HIGH_RISK = ("critical", "high")
BASIS = (
    "按已登记的任务、阶段、成本和问题由规则生成，没有经过模型；"
    "发布前请核对并补充判断。"
)


def _day(value, zone):
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    local = value.astimezone(zone)
    return f"{local.month}月{local.day}日"


def _titles(items, render=lambda item: item["title"]):
    named = "、".join(render(item) for item in items[:NAMED])
    return named + (f" 等 {len(items)} 项" if len(items) > NAMED else "")


def _line(label, items, render=lambda item: item["title"]):
    return f"{label} {len(items)} 项：{_titles(items, render)}。" if items else None


def _person(value):
    return (value or {}).get("name") or "未记录"


def _amount(value, currency):
    return f"{value} {currency}".strip() if value is not None else None


def _cost(view):
    """Target, estimate and their difference, as the overview's cost section holds them."""
    if view.get("available") is False:
        return {}
    target = view.get("target") or {}
    return {
        "target": target.get("amount"),
        "estimate": view.get("estimate"),
        "delta": view.get("delta"),
        "note": view.get("delta_note"),
        "currency": view.get("currency") or target.get("currency"),
    }


def compose(facts, zone=None):
    """The two texts and the tasks they mention, from recorded facts only.

    ``facts`` is the plain structure :func:`read` builds; keeping this pure lets a test
    state every sentence without a database.
    """
    zone = zone or ZoneInfo(business_days.DEFAULT_TIMEZONE)
    tasks, mentioned = facts["tasks"], []

    def day(value):
        return _day(value, zone)

    def take(items):
        mentioned.extend(item for item in items if item not in mentioned)
        return items

    def promised(item):
        due = item.get("promised_at")
        return item["title"] + (f"（截止 {day(due)}）" if due else "")

    def to_recipient(item):
        return f"{item['title']}（等 {_person(item.get('recipient'))} 验收）"

    def to_assignee(item):
        return f"{item['title']}（分派给 {_person(item.get('assignee'))}）"

    def late(item):
        who = _person(item.get("promisor"))
        return f"{item['title']}（截止 {day(item['promised_at'])}，执行人 {who}）"

    done, handed, started = tasks["accepted"], tasks["submitted"], tasks["started"]
    assigned, returned, ongoing = tasks["assigned"], tasks["returned"], tasks["ongoing"]
    unassigned = tasks.get("unassigned") or []
    summary = [
        _line("已完成", take(done)),
        _line("已提交、等验收", take(handed), to_recipient),
        _line("本期开工", take(started), promised),
        _line("进行中", take(ongoing), promised),
        _line("待开始", take(assigned), to_assignee),
        _line("退回修改", take(returned)),
        _line("尚未分派", take(unassigned)),
    ]
    summary = [line for line in summary if line] or ["本期没有任务状态变化。"]
    summary.insert(0, f"本期（{day(facts['since'])} 至 {day(facts['as_of'])}）")

    stage, health = facts.get("stage") or {}, facts.get("health") or {}
    if stage.get("name"):
        text = f"阶段：{stage['name']}"
        if health.get("label"):
            reason = f"（{health['reason']}）" if health.get("reason") else ""
            text += f"；健康度：{health['label']}{reason}"
        summary.append(text + "。")
    elif stage.get("reason"):
        summary.append(f"阶段：{stage['reason']}。")
    node = facts.get("node") or {}
    if node.get("name") and (node.get("forecast") or node.get("baseline")):
        text = f"下一节点：{node['name']}"
        if node.get("forecast"):
            text += f"，预测 {day(node['forecast'])}"
        if node.get("delay_days"):
            text += f"，比基线晚 {node['delay_days']} 天"
        elif node.get("delay_days") == 0:
            text += "，未晚于基线"
        summary.append(text + "。")
    cost = facts.get("cost") or {}
    target, estimate, currency = cost.get("target"), cost.get("estimate"), cost.get("currency")
    if target is not None or estimate is not None:
        parts = [f"单件目标 {_amount(target, currency or '')}"] if target is not None else []
        parts.append(
            f"当前估算 {_amount(estimate, currency or '')}" if estimate is not None else "尚未估算"
        )
        if cost.get("delta") is not None:
            delta = Decimal(str(cost["delta"]))
            parts.append(
                ("与目标持平" if delta == 0
                else f"高出目标 {delta}" if delta > 0 else f"低于目标 {-delta}")
                + (f"（{cost['note']}）" if cost.get("note") else "")
            )
        elif cost.get("note"):
            # D848: amounts on different bases are not subtracted; say why there is no gap.
            parts.append(cost["note"])
        summary.append("成本：" + "，".join(parts) + "。")
    issues = facts.get("issues") or {}
    if issues.get("total"):
        high = f"（其中高风险 {issues['high']} 项）" if issues.get("high") else ""
        summary.append(f"问题：未关 {issues['total']} 项{high}。")
    overdue = facts.get("overdue") or []
    if overdue:
        summary.append(_line("逾期", overdue, late))

    soon = [item for item in [*started, *ongoing] if item.get("due_soon")]
    steps = []
    if handed:
        steps.append(f"待验收：{_titles(handed, to_recipient)}。")
    if assigned:
        steps.append(f"待开始：{_titles(assigned, to_assignee)}。")
    if returned:
        steps.append(f"待重新提交：{_titles(returned)}。")
    if unassigned:
        steps.append(f"待分派：{_titles(unassigned)}。")
    if soon:
        steps.append(f"{DUE_SOON_DAYS} 天内到期：{_titles(soon, promised)}。")
    if overdue:
        steps.append(f"逾期：{_titles(overdue)}，请执行人更新进展或调整截止日期。")
    if node.get("name"):
        forecast = f"（预测 {day(node['forecast'])}）" if node.get("forecast") else ""
        steps.append(f"下一节点：{node['name']}{forecast}。")
    return {
        "fact_summary": "\n".join(summary)[:TEXT_LIMIT],
        "next_steps": ("\n".join(steps) or NO_STEPS)[:TEXT_LIMIT],
        "task_refs": [{"id": item["id"], "revision": item["revision"]} for item in mentioned],
    }


def _zone(name):
    """The reader's own time zone for the dates in the text; the default when it is unknown."""
    try:
        return ZoneInfo(name) if name else ZoneInfo(business_days.DEFAULT_TIMEZONE)
    except (ValueError, ZoneInfoNotFoundError):
        return ZoneInfo(business_days.DEFAULT_TIMEZONE)


def read(s, ctx, pid, project_id, timezone=None):
    product = require_access(s, ctx, pid)
    project = owner.project(s, ctx, pid, project_id)
    at = now()
    scope = (
        WorkTaskVersion.tenant_id == ctx.tenant_id,
        WorkTaskVersion.product_id == pid,
        WorkTaskVersion.project_id == project.id,
    )
    latest = s.scalar(
        select(func.max(ProjectStatusUpdate.created_at)).where(
            ProjectStatusUpdate.tenant_id == ctx.tenant_id,
            ProjectStatusUpdate.product_id == pid,
            ProjectStatusUpdate.project_id == project.id,
            ProjectStatusUpdate.withdrawn_at.is_(None),
        )
    )
    since = latest or at - FIRST_PERIOD
    current = list(
        s.scalars(
            select(WorkTaskVersion)
            .join(
                WorkTaskCurrent,
                (WorkTaskCurrent.tenant_id == WorkTaskVersion.tenant_id)
                & (WorkTaskCurrent.version_id == WorkTaskVersion.id),
            )
            .where(*scope)
            .order_by(WorkTaskCurrent.created_at, WorkTaskCurrent.id)
        )
    )
    # What happened to each task in the period, newest last.
    events = {}
    for task_id, action, decision in s.execute(
        select(
            WorkTaskVersion.task_id,
            WorkTaskVersion.action,
            WorkTaskVersion.body["review"]["decision"].astext,
        )
        .where(*scope, WorkTaskVersion.created_at > since)
        .order_by(WorkTaskVersion.created_at, WorkTaskVersion.revision)
    ):
        events.setdefault(task_id, []).append((action, decision))
    names = {}

    def person(identity):
        if not identity:
            return None
        identity = identity if isinstance(identity, UUID) else UUID(str(identity))
        if identity not in names:
            found = s.get(Principal, identity)
            names[identity] = found.name if found is not None else None
        return {"id": str(identity), "name": names[identity]}

    groups = {key: [] for key in GROUPS}
    late_tasks = []
    sources = []
    for row in current:
        happened = events.get(row.task_id, ())
        actions = {action for action, _ in happened}
        # P253: a task's one date is its own due date.
        due = row.body.get("due_at")
        promised_at = datetime.fromisoformat(due.replace("Z", "+00:00")) if due else None
        item = {
            "id": str(row.task_id),
            "revision": row.revision,
            "title": row.body.get("title") or "未命名任务",
            "state": row.state,
            "assignee": person(row.body.get("assignee_id")),
            "recipient": person(row.body.get("recipient_id")),
            "promised_at": promised_at.isoformat() if promised_at else None,
            "date_label": "截止",
            # D981: the overview's 未来 7 天到期, one definition (cockpit/rules.due_soon).
            "due_soon": due_soon(at, promised_at),
        }
        if promised_at and row.state in (*ACTIVE, "assigned") and promised_at < at:
            late_tasks.append({
                "id": str(row.task_id),
                "title": item["title"],
                "promised_at": item["promised_at"],
                "promisor": item["assignee"],
                "date_label": "截止",
            })
        # P253 step 2: an own task completes on submit, a checked one on acceptance.
        if row.state == "completed" and (("review", "accepted") in happened or "submit" in actions):
            group = "accepted"
        elif row.state == "submitted":
            group = "submitted"
        elif row.state == "assigned":
            # Still waiting to be taken up, whenever it was assigned.
            group = "assigned"
        elif row.state in ACTIVE and ("review", "returned") in happened:
            group = "returned"
        elif row.state == "in_progress" and "start" in actions:
            group = "started"
        elif row.state in ACTIVE:
            group = "ongoing"
        elif row.state == "proposed":
            group = "unassigned"
        else:
            continue
        groups[group].append(item)
        for source in row.sources or ():
            if source not in sources:
                sources.append(source)


    from pdos_next.domain.projects.cockpit.status import status

    # A published update is read by the whole project audience, so the owner's own private
    # quality issues stay out of the draft.
    standing = status(s, ctx, product, project, include_private=False)
    stage, node = standing["stage"], standing["next_node"]
    times = node.get("times") or {}
    cost = standing["concept_cost"]
    issues = standing["open_issues"]
    facts = {
        "since": since.astimezone(UTC).isoformat(),
        "as_of": at.astimezone(UTC).isoformat(),
        "first": latest is None,
        "tasks": groups,
        "stage": {
            "name": (stage.get("current") or {}).get("name"),
            "reason": stage.get("reason"),
        },
        "health": {
            "label": standing["health"].get("label"),
            "reason": standing["health"].get("reason"),
        },
        "node": {
            "name": node.get("name"),
            "baseline": times.get("baseline"),
            "forecast": (times.get("forecast") or {}).get("latest"),
            "delay_days": node.get("delay_days"),
        },
        "cost": _cost(cost),
        "issues": {
            "total": issues.get("total"),
            "high": sum(
                1 for item in issues.get("items") or () if item.get("risk") in HIGH_RISK
            ),
        } if issues.get("available") is not False else {},
        "overdue": late_tasks,
    }
    return {
        "version": VERSION,
        "project_id": str(project.id),
        "as_of": facts["as_of"],
        "since": facts["since"],
        "first": facts["first"],
        "can_publish": project.owner_id == ctx.requester_id,
        **compose(facts, _zone(timezone)),
        # P290: what a scheduled report needs to know before it speaks for the owner.
        "progress": bool(events),
        "unreadable": [
            key
            for key in ("overdue_tasks", "open_issues")
            if standing[key].get("available") is False
        ],
        # The tasks' own registered sources, offered as the update's basis; the form may
        # change them.
        "sources": sources[:SOURCE_LIMIT],
        "facts": facts,
        "basis": BASIS,
    }
