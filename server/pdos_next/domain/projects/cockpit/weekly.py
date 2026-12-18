"""The week on one page, for whoever looks across projects (D812, P240).

Everything a manager asks on Monday — who is late, who is over cost, how many issues
opened — is already in the manager cockpit and the project records. This read lays the
cockpit's own rows out as one page and adds what changed in the last seven days: issues
opened and closed, nodes passed, projects started, status updates published or missing.

It is computed by rules from the cockpit read, so every figure agrees with the cockpit
and the project pages. No model runs and nothing is judged: a project is "late" when its
next node's finish is past its baseline today, not because someone estimated it will be.
The same page is also returned as plain text for pasting into a message.
"""

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from pdos_next.domain.projects.work import business_days

from .portfolio import cockpit

VERSION = "weekly-brief/v1"
PERIOD = timedelta(days=7)
AT_RISK = ("blocked", "risk")
NAMED = 6  # projects written out in one sentence; the rest are counted


def _zone(name):
    try:
        return ZoneInfo(name) if name else ZoneInfo(business_days.DEFAULT_TIMEZONE)
    except (ValueError, ZoneInfoNotFoundError):
        return ZoneInfo(business_days.DEFAULT_TIMEZONE)


def _moment(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value


def _day(value, zone):
    moment = _moment(value)
    if moment is None:
        return None
    local = moment.astimezone(zone)
    return f"{local.month}月{local.day}日"


def _decimal(value):
    try:
        return Decimal(str(value)) if value is not None else None
    except InvalidOperation:
        return None


def _names(items, render):
    named = "、".join(render(item) for item in items[:NAMED])
    return named + (f" 等 {len(items)} 个" if len(items) > NAMED else "")


def _issue_changes(s, ctx, project_ids, since):
    """Issues opened and closed per project since ``since``, as the reader may see them."""
    from pdos_next.domain.projects.models import ProjectTrackingEntry as Entry
    from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion

    opened, closed = {}, {}
    if not project_ids:
        return opened, closed
    withdrawn = aliased(Entry)
    for project_id, new, done in s.execute(
        select(
            Entry.project_id,
            func.count().filter(Entry.kind == "issue"),
            func.count().filter(Entry.kind == "close"),
        )
        .where(
            Entry.tenant_id == ctx.tenant_id,
            Entry.project_id.in_(project_ids),
            Entry.kind.in_(("issue", "close")),
            Entry.created_at > since,
            # P292: an issue its reporter withdrew was never opened (nothing can follow a
            # withdraw, so only the issue row itself needs excluding).
            ~select(withdrawn.id)
            .where(
                withdrawn.tenant_id == Entry.tenant_id,
                withdrawn.issue_id == Entry.id,
                withdrawn.kind == "withdraw",
            )
            .exists(),
        )
        .group_by(Entry.project_id)
    ):
        opened[project_id], closed[project_id] = new, done
    created = aliased(QualityIssueVersion)
    current = QualityIssueVersion
    for project_id, new, done in s.execute(
        select(
            current.project_id,
            func.count().filter(created.created_at > since),
            func.count().filter((current.status == "closed") & (current.created_at > since)),
        )
        .select_from(current)
        .join(
            QualityIssueCurrent,
            (QualityIssueCurrent.tenant_id == current.tenant_id)
            & (QualityIssueCurrent.product_id == current.product_id)
            & (QualityIssueCurrent.issue_version_id == current.id),
        )
        .join(
            created,
            (created.tenant_id == current.tenant_id)
            & (created.product_id == current.product_id)
            & (created.project_id == current.project_id)
            & (created.issue_id == current.issue_id)
            & (created.revision == 1),
        )
        .where(
            current.tenant_id == ctx.tenant_id,
            current.project_id.in_(project_ids),
            current.created_at > since,
            (current.visibility != "private") | (current.owner_id == ctx.requester_id),
            current.status != "merged",
            current.issue_snapshot["merged_into"].astext.is_(None),
        )
        .group_by(current.project_id)
    ):
        opened[project_id] = opened.get(project_id, 0) + new
        closed[project_id] = closed.get(project_id, 0) + done
    return opened, closed


def _gates_passed(s, ctx, project_ids, since):
    """Stage reviews approved since ``since`` and not withdrawn afterwards."""
    from pdos_next.domain.projects.governance.models import GovernanceEvent
    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.projects.npi.withdrawal import stage_withdrawals

    passed = {}
    if not project_ids:
        return passed
    rows = s.scalars(
        select(GovernanceEvent)
        .where(
            GovernanceEvent.tenant_id == ctx.tenant_id,
            GovernanceEvent.project_id.in_(project_ids),
            GovernanceEvent.operation == "work.stage.decide",
            GovernanceEvent.review["outcome"].astext == "approved",
            GovernanceEvent.created_at > since,
        )
        .order_by(GovernanceEvent.created_at)
    ).all()
    withdrawn = {}
    for row in rows:
        if row.project_id not in withdrawn:
            withdrawn[row.project_id] = stage_withdrawals(s, s.get(Project, row.project_id))
        if str(row.id) in withdrawn[row.project_id]:
            continue
        passed.setdefault(row.project_id, []).append(
            {"stage": row.review.get("stage_name"), "at": row.created_at.isoformat()}
        )
    return passed


def compose(board, *, since, opened, closed, gates, zone=None):
    """The page and its plain text from the cockpit rows and the week's changes. Pure."""
    zone = zone or ZoneInfo(business_days.DEFAULT_TIMEZONE)
    start = _moment(since)

    def day(value):
        return _day(value, zone)

    def in_week(value):
        moment = _moment(value)
        return bool(moment and moment > start)

    lines = []
    for row in board["items"]:
        project, node, metrics = row["project"], row["next_node"], row.get("metrics") or {}
        key = project["id"]
        update = row.get("latest_update")
        delta = _decimal(metrics.get("cost_delta"))
        lines.append({
            "id": key,
            "name": project["name"],
            "category": (project.get("category") or {}).get("name"),
            "owner": (project.get("owner") or {}).get("name"),
            "new": in_week(project.get("created_at")),
            "stage": row["stage"]["current"],
            "stage_adopted": row["stage"]["adopted"],
            "health": {key: row["health"].get(key) for key in ("state", "label", "reason")},
            "next_node": node.get("name"),
            "baseline": (node.get("times") or {}).get("baseline"),
            "forecast": (node.get("times") or {}).get("forecast"),
            "delay_days": node.get("delay_days"),
            # D880: "delayed" is the cockpit's late node; one finished late is not listed.
            "slipped": ((node.get("slip") or {}).get("state")) == "late",
            "cost_delta": str(delta) if delta is not None else None,
            "currency": metrics.get("currency"),
            "cost_note": metrics.get("cost_note"),
            "open_issues": metrics.get("open_issues") or 0,
            "opened": opened.get(key, 0),
            "closed": closed.get(key, 0),
            "gates_passed": gates.get(key, []),
            "update": {
                "first_sentence": update["first_sentence"],
                "at": update["created_at"],
                "this_week": in_week(update["created_at"]),
            } if update else None,
            "update_missing": bool(row.get("status_update_missing")),
        })

    delayed = sorted(
        (line for line in lines if line["slipped"] and (line["delay_days"] or 0) > 0),
        key=lambda line: (-line["delay_days"], line["name"]),
    )
    over = sorted(
        (line for line in lines if line["cost_delta"] and Decimal(line["cost_delta"]) > 0),
        key=lambda line: (-Decimal(line["cost_delta"]), line["name"]),
    )
    at_risk = [line for line in lines if line["health"]["state"] in AT_RISK]
    issue_lines = [line for line in lines if line["opened"] or line["closed"]]
    passed = [line for line in lines if line["gates_passed"]]
    started = [line for line in lines if line["new"]]
    published = [line for line in lines if line["update"] and line["update"]["this_week"]]
    missing = [line for line in lines if line["update_missing"]]
    health = board["summary"]["health"]
    headline = {
        "projects": len(lines),
        "health": [{"state": h["state"], "label": h["label"], "count": h["count"]} for h in health],
        "delayed": len(delayed),
        "over_cost": len(over),
        "issues_opened": sum(line["opened"] for line in lines),
        "issues_closed": sum(line["closed"] for line in lines),
        "issues_open": sum(line["open_issues"] for line in lines),
        "gates_passed": sum(len(line["gates_passed"]) for line in lines),
        "new_projects": len(started),
        "updates_published": len(published),
        "updates_missing": len(missing),
        "unavailable": board.get("unavailable_count") or 0,
    }

    def late(line):
        node = f"下一节点 {line['next_node']}" if line["next_node"] else "下一节点"
        forecast = f"，预测 {day(line['forecast'])}" if line["forecast"] else ""
        owner = f"，负责人 {line['owner']}" if line["owner"] else ""
        return f"{line['name']} 比基线晚 {line['delay_days']} 天（{node}{forecast}{owner}）"

    def cost(line):
        note = f"（{line['cost_note']}）" if line.get("cost_note") else ""
        amount = f"{line['cost_delta']} {line['currency'] or ''}".rstrip()
        return f"{line['name']} 单件成本高出 {amount}{note}"

    def issues(line):
        parts = [f"新开 {line['opened']}" if line["opened"] else None,
                 f"关闭 {line['closed']}" if line["closed"] else None]
        return f"{line['name']} " + "、".join(part for part in parts if part)

    mix = "、".join(f"{h['label']} {h['count']}" for h in headline["health"] if h["count"])
    text = [
        f"项目周报 · {day(since)} 至 {day(board['as_of'])}",
        f"在办 {headline['projects']} 个项目" + (f"：{mix}。" if mix else "。"),
        f"延期 {len(delayed)} 个：{_names(delayed, late)}。" if delayed
        else "延期：没有项目的下一节点晚于基线。",
        f"成本超目标 {len(over)} 个：{_names(over, cost)}。" if over
        else "成本：没有项目的估算高于目标。",
        f"问题：本周新开 {headline['issues_opened']} 项、关闭 {headline['issues_closed']} 项，"
        f"未关共 {headline['issues_open']} 项"
        + (f"（{_names(issue_lines, issues)}）。" if issue_lines else "。"),
    ]
    if at_risk:
        text.append("需要关注：" + _names(
            at_risk,
            lambda line: f"{line['name']} {line['health']['label']}"
            + (f"（{line['health']['reason']}）" if line["health"]["reason"] else ""),
        ) + "。")
    if passed:
        text.append("本周通过节点：" + _names(
            passed,
            lambda line: f"{line['name']} "
            + "、".join(gate["stage"] or "阶段评审" for gate in line["gates_passed"]),
        ) + "。")
    if started:
        text.append("本周新立项：" + _names(started, lambda line: line["name"]) + "。")
    text.append(
        f"周报：本周已发 {len(published)} 个"
        + (f"，逾期未发 {len(missing)} 个（{_names(missing, lambda line: line['name'])}）。"
           if missing else "。")
    )
    if headline["unavailable"]:
        text.append(f"另有 {headline['unavailable']} 个项目当前读不到，未计入。")
    if lines:
        text.append("")
        text.append("各项目")
    for line in lines:
        parts = [
            line["name"],
            f"{line['stage']}阶段" if line["stage"] else "未采用阶段框架",
            line["health"]["label"],
        ]
        if line["next_node"] and line["forecast"]:
            slip = f"，晚 {line['delay_days']} 天" if line["delay_days"] else ""
            parts.append(f"下一节点 {line['next_node']} {day(line['forecast'])}{slip}")
        if line["cost_delta"] is not None:
            delta = Decimal(line["cost_delta"])
            parts.append(
                "单件成本与目标持平" if delta == 0
                else f"单件成本高出 {delta} {line['currency'] or ''}".rstrip() if delta > 0
                else f"单件成本低于目标 {-delta} {line['currency'] or ''}".rstrip()
            )
        if line["open_issues"]:
            parts.append(f"未关问题 {line['open_issues']}")
        if line["update"]:
            parts.append(f"进展（{day(line['update']['at'])}）：{line['update']['first_sentence']}")
        elif line["update_missing"]:
            parts.append("周报逾期未发")
        text.append("· " + "｜".join(part for part in parts if part))
    return {
        "headline": headline,
        "delayed": delayed,
        "over_cost": over,
        "at_risk": at_risk,
        "issue_changes": issue_lines,
        "projects": lines,
        "text": "\n".join(text),
    }


def brief(s, ctx, timezone=None):
    board = cockpit(s, ctx)
    at = datetime.fromisoformat(board["as_of"])
    since = at - PERIOD
    keys = [UUID(row["project"]["id"]) for row in board["items"]]
    opened, closed = _issue_changes(s, ctx, keys, since)
    gates = _gates_passed(s, ctx, keys, since)
    by_text = lambda found: {str(key): value for key, value in found.items()}  # noqa: E731
    return {
        "version": VERSION,
        "as_of": board["as_of"],
        "since": since.isoformat(),
        # The cockpit page's own counts, so whoever reads the week reads the same board.
        "cockpit": board["summary"],
        **compose(
            board, since=since.isoformat(), opened=by_text(opened), closed=by_text(closed),
            gates=by_text(gates), zone=_zone(timezone),
        ),
        "basis": "与项目驾驶舱同一份读取，按规则汇总，没有经过模型；延期指下一节点当前晚于基线。",
    }
