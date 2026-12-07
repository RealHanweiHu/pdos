"""Manager cockpit: every project the reader may see, compared by exit outcome (§5.2, D76).

Rows come from the same personal project read as the project list (B2 same source),
so stage, gate and health agree across list, board, timeline and cockpit. A row
compares projects by their current stage's exit conditions — rule results, one per
condition — never by tasks, task counts or completion ratios (P61-3). The cockpit
only drills down; it offers no rescheduling or reallocation (B4).
"""

from dataclasses import replace
from uuid import UUID

from sqlalchemy import and_, func, select

from pdos_next.domain.automations import template_attention as automation_attention
from pdos_next.domain.categories.preproject.access import human
from pdos_next.errors import DomainError

from . import rules

PAGE = 200


def _projects(s, ctx):
    from pdos_next.domain.my_work.views import projects

    entries, unavailable, cursor, seen = [], 0, None, set()
    while True:
        page = projects(s, ctx, cursor=cursor, page_size=PAGE)
        entries.extend(page["items"])
        unavailable += page["unavailable_count"]
        cursor = page["next_cursor"]
        if not cursor:
            return entries, unavailable
        if cursor in seen:
            raise DomainError("VERSION_CONFLICT", "项目分页位置未推进，请刷新重试。")
        seen.add(cursor)


def _open_risks(s, ctx, project_ids):
    """P258: open risk-type items of the one issue list, G0 or logged."""
    from pdos_next.domain.projects.tracking import open_counts

    return {key: value["risk"] for key, value in open_counts(s, ctx, project_ids).items()}


def _sets(s, ctx, project_ids):
    from pdos_next.domain.projects.sets.models import ProjectSet, ProjectSetLink

    if not project_ids:
        return {}
    latest = (
        select(ProjectSetLink.project_id, ProjectSetLink.set_id)
        .where(
            ProjectSetLink.tenant_id == ctx.tenant_id,
            ProjectSetLink.project_id.in_(project_ids),
        )
        .distinct(ProjectSetLink.project_id)
        .order_by(ProjectSetLink.project_id, ProjectSetLink.revision.desc())
        .subquery()
    )
    names = (
        select(ProjectSet.set_id, ProjectSet.name)
        .where(ProjectSet.tenant_id == ctx.tenant_id)
        .distinct(ProjectSet.set_id)
        .order_by(ProjectSet.set_id, ProjectSet.revision.desc())
        .subquery()
    )
    rows = s.execute(
        select(latest.c.project_id, latest.c.set_id, names.c.name).outerjoin(
            names, and_(names.c.set_id == latest.c.set_id)
        )
    ).all()
    return {
        row.project_id: {"id": str(row.set_id), "name": row.name}
        for row in rows
        if row.set_id is not None
    }


def _customers(s, ctx, project_ids):
    """B4 (D811): the customers named on each project's approved 立项书.

    Read under the reader's own row security: a reader who cannot open that 立项书 sees
    no customer for the project, so the cockpit never reveals one.
    """
    from pdos_next.domain.categories.preproject.models import Proposal, ProposalDecision

    if not project_ids:
        return {}
    rows = s.execute(
        select(ProposalDecision.created_project_id, Proposal.customer_identities)
        .join(Proposal, and_(
            Proposal.tenant_id == ProposalDecision.tenant_id,
            Proposal.id == ProposalDecision.proposal_id,
        ))
        .where(
            ProposalDecision.tenant_id == ctx.tenant_id,
            ProposalDecision.created_project_id.in_(project_ids),
        )
    ).all()
    found = {}
    for project_id, names in rows:
        values = found.setdefault(project_id, [])
        for name in names or []:
            if isinstance(name, str) and name.strip() and name.strip() not in values:
                values.append(name.strip())
    return {key: sorted(value) for key, value in found.items()}


def _row(entry, *, risk_count, project_set, principal_id, resource_conflict=False):
    project, governance = entry["project"], entry["project"]["governance"]
    timeline = governance["timeline"] if governance["stages"] else None
    update = project.get("latest_status_update")
    baseline = rules.aware(((timeline or {}).get("baseline") or {}).get("latest_finish"))
    forecast = rules.aware(((timeline or {}).get("forecast") or {}).get("latest_finish"))
    actual = rules.aware((timeline or {}).get("actual"))
    finish = actual or forecast
    delay = max(0, (finish.date() - baseline.date()).days) if finish and baseline else None
    return {
        "project": {
            "id": project["id"],
            "name": project["name"],
            "created_at": project.get("created_at"),
            "status": project["status"],
            "visibility": project["visibility"],
            "owner": {"id": project["owner_id"], "name": project.get("owner_name")},
            "category": {"id": entry["category"]["id"], "name": entry["category"]["name"]},
            "product": {"id": entry["product"]["id"], "name": entry["product"]["name"]},
            "set": project_set,
        },
        "stage": {
            "adopted": bool(governance["stages"]),
            "stages": [
                {"name": stage["name"], "status": stage["status"]} for stage in governance["stages"]
            ],
            "current": governance["current_stage"]["name"] if governance["current_stage"] else None,
            "completed": governance["completed"],
        },
        "health": governance["health"],
        "next_node": {
            "name": governance["next_gate_name"],
            "delay_days": delay,
            "times": {
                "baseline": ((timeline or {}).get("baseline") or {}).get("latest_finish"),
                "forecast": ((timeline or {}).get("forecast") or {}).get("latest_finish"),
                "actual": (timeline or {}).get("actual"),
            },
            "slip": rules.slip(timeline),
        },
        "exit_conditions": rules.exit_conditions(governance.get("exit_conditions", [])),
        "exit_outcomes": governance["exit_outcomes"],
        "latest_update": {
            "first_sentence": rules.first_sentence(update["fact_summary"]),
            "actor": update["actor"],
            "created_at": update["created_at"],
        }
        if update
        else None,
        "status_update_missing": bool(project.get("status_update_missing")),
        "resource_conflict": bool(resource_conflict),
        "risk_count": risk_count,
        "review_pending": bool(governance.get("review_pending")),
        "my_decision": bool(governance.get("review_pending"))
        and project["owner_id"] == str(principal_id),
    }


def _resource_conflicts(s, ctx, entries):
    from pdos_next.domain.projects.team.capacity import category_role_capacity

    category_ids = sorted({UUID(entry["category"]["id"]) for entry in entries})
    project_names_to_ids: dict[tuple[UUID, str], set[str]] = {}
    for entry in entries:
        cid = UUID(entry["category"]["id"])
        project_names_to_ids.setdefault((cid, entry["project"]["name"]), set()).add(
            entry["project"]["id"]
        )
    conflict_cells = 0
    conflict_projects: set[str] = set()
    for cid in category_ids:
        try:
            cap = category_role_capacity(s, replace(ctx, category_id=cid), weeks=4)
        except DomainError:
            continue
        conflict_cells += int(cap.get("collision_count") or 0)
        for role_row in cap.get("roles", ()):
            for cell in role_row.get("weeks", ()):
                if cell.get("overloaded") or cell.get("multi_project_collision"):
                    for pname in cell.get("project_names", ()):
                        conflict_projects |= project_names_to_ids.get((cid, pname), set())
    return {
        "available": True,
        "count": conflict_cells,
        "project_count": len(conflict_projects),
    }, conflict_projects


def _agent_exceptions(s, ctx, project_ids):
    """Open automation-rule exceptions per visible project (D401), reader's own access."""
    found = automation_attention.project_exception_counts(s, ctx, project_ids)
    return {project_id: entry["count"] for project_id, entry in found.items()}


def cockpit(s, ctx):
    human(s, ctx)
    entries, unavailable = _projects(s, ctx)
    keys = [UUID(entry["project"]["id"]) for entry in entries]
    risks = _open_risks(s, ctx, keys)
    sets = _sets(s, ctx, keys)
    resource_summary, conflict_projects = _resource_conflicts(s, ctx, entries)
    from pdos_next.domain.projects.tracking import cockpit_metrics

    metrics = cockpit_metrics(s, ctx, keys)
    exceptions = _agent_exceptions(s, ctx, keys)
    customers = _customers(s, ctx, keys)
    rows = [
        _row(
            entry,
            risk_count=risks.get(UUID(entry["project"]["id"]), 0),
            project_set=sets.get(UUID(entry["project"]["id"])),
            principal_id=ctx.requester_id,
            resource_conflict=entry["project"]["id"] in conflict_projects,
        )
        | {
            "agent_exceptions": exceptions.get(entry["project"]["id"], 0),
            "customers": customers.get(UUID(entry["project"]["id"]), []),
            "metrics": metrics[UUID(entry["project"]["id"])],
        }
        for entry in entries
    ]
    order = {rule["state"]: index for index, rule in enumerate(rules.HEALTH_RULES)}
    rows.sort(key=lambda row: (order.get(row["health"]["state"], 99), row["project"]["name"]))
    configured_cadences = sum(
        1 for entry in entries if entry["project"].get("status_cadence_configured")
    )
    missing_updates = sum(1 for row in rows if row.get("status_update_missing"))
    return {
        "version": "project-cockpit/v1",
        "as_of": s.scalar(select(func.transaction_timestamp())).isoformat(),
        "rules": list(rules.RULES),
        "summary": rules.summary(rows, principal_id=ctx.requester_id)
        | {
            "resource_conflicts": resource_summary,
            "status_updates_missing": {
                "available": True,
                "count": missing_updates,
                "configured_count": configured_cadences,
            },
            "agent_exceptions": {
                "available": True,
                "count": sum(row["agent_exceptions"] for row in rows),
                "project_count": sum(1 for row in rows if row["agent_exceptions"]),
                "source": automation_attention.EXCEPTION_SOURCE,
            },
        },
        "items": rows,
        "unavailable_count": unavailable,
    }
