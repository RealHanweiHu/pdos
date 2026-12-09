"""P251 decisions 4–6 (D820): a named decider can pass a stage with conditions.

Every exit check that is not ready at the decision becomes a condition of the next stage,
with an owner and a due date, recorded in the same T2 decision. The next stage's exit
re-checks the same rule against the current facts; nothing is waived by carrying it.
"""

from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import select

from pdos_next.core.models import Principal
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.access import member
from pdos_next.domain.projects.work.rules import require

OPEN = {"BLOCKED", "UNKNOWN"}
DEFAULT_DAYS = 14


def open_checks(material, *, baseline_included=False):
    """The exit checks a decision must carry; a baseline approved in the same decision is met."""
    return [
        check
        for check in material["checks"]
        if check["state"] in OPEN and not (baseline_included and check["key"] == "baseline")
    ]


def people(s, ctx, project):
    """Current project members who may own a condition, owner first."""
    from pdos_next.domain.projects.team.models import ProjectMember

    rows = s.execute(
        select(Principal.id, Principal.name)
        .join(
            ProjectMember,
            (ProjectMember.tenant_id == Principal.tenant_id)
            & (ProjectMember.principal_id == Principal.id),
        )
        .where(
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.project_id == project.id,
            ProjectMember.left_at.is_(None),
            Principal.active.is_(True),
            Principal.kind == "human",
        )
        .order_by(ProjectMember.joined_at, Principal.id)
    ).all()
    result = {str(identity): name for identity, name in rows}
    if str(project.owner_id) not in result:
        owner = s.get(Principal, project.owner_id)
        result = {str(project.owner_id): owner.name if owner else "项目负责人", **result}
    ordered = sorted(result.items(), key=lambda item: item[0] != str(project.owner_id))
    return [{"id": identity, "name": name} for identity, name in ordered]


def _carried(body, key):
    kind, _, identity = key.partition(":")
    if kind == "follow_up":
        return next(
            (item for item in body.get("follow_ups", ()) if item["task"]["id"] == identity), None
        )
    if kind == "condition":
        return next((item for item in body.get("conditions", ()) if item["id"] == identity), None)
    return None


def suggest(s, ctx, project, body, material, next_stage, *, baseline_included=False, today=None):
    """Server prefill for each open check: who already holds it, else the project owner;
    due at the next stage's milestone finish, else two weeks out. View only: a T2 preview
    must not depend on the date it is read."""
    checks = open_checks(material, baseline_included=baseline_included)
    if not checks or not next_stage:
        return []
    today = today or date.today()
    due = today + timedelta(days=DEFAULT_DAYS)
    task_key = body["bindings"].get(next_stage["id"], {}).get("task_key")
    if task_key:
        from pdos_next.domain.projects.work.forecast import dates_by_plan_key

        finish = (dates_by_plan_key(s, ctx, project).get(task_key) or {}).get("forecast") or {}
        finish = finish.get("latest_finish")
        if finish and date.fromisoformat(finish[:10]) >= today:
            due = date.fromisoformat(finish[:10])
    result = []
    for check in checks:
        held = _carried(body, check["key"]) or {}
        result.append(
            {
                "check_key": check["key"],
                "label": check["label"],
                "state": check["state"],
                "owner_id": held.get("owner_id") or str(project.owner_id),
                "due_date": (
                    due
                    if not held.get("due_date") or held["due_date"] < today.isoformat()
                    else date.fromisoformat(held["due_date"])
                ).isoformat(),
                "owner_fixed": check["key"].startswith("follow_up:"),
            }
        )
    return result


def fixed(s, ctx, project, body, material, payload, stage, next_stage, *, baseline_included):
    """Validate that the decision carries exactly the open checks, each with an owner and date."""
    checks = {
        check["key"]: check for check in open_checks(material, baseline_included=baseline_included)
    }
    given = {item.check_key: item for item in payload.conditions}
    require(
        set(given) == set(checks),
        "未就绪的检查须逐条转为下一阶段跟进项（负责人、期限）后才能带条件通过。",
        "MISSING_REQUIRED_EVIDENCE",
    )
    if not given:
        return []
    require(next_stage, "最后一个阶段不能带条件通过，请补齐后再批准。", "VALIDATION_FAILED", 422)
    attached = {str(item.task.id) for item in payload.follow_ups}
    result = []
    for key, item in given.items():
        held = _carried(body, key)
        if key.startswith("follow_up:"):
            require(
                held is not None
                and key.partition(":")[2] not in attached
                and str(item.owner_id) == held["owner_id"],
                "跟进任务的负责人是任务执行人，不能在决定里改。",
                "VALIDATION_FAILED",
                422,
            )
        grant = member(s, ctx, item.owner_id)
        require(grant.can_write, "跟进项负责人须有品类写入权限。", "FORBIDDEN_SCOPE", 403)
        check = checks[key]
        result.append(
            {
                "check_key": key,
                "label": check["label"],
                "state": check["state"],
                "owner_id": str(item.owner_id),
                "due_date": item.due_date.isoformat(),
                "source_stage_id": (held or {}).get("source_stage_id") or stage["id"],
                "next_stage_id": next_stage["id"],
            }
        )
    return sorted(result, key=lambda item: item["check_key"])


def apply(body, conditions, decided_by):
    """Carry the decided conditions into the next stage's exit checks."""
    for item in conditions:
        held = _carried(body, item["check_key"])
        if held is not None:
            held.update(
                next_stage_id=item["next_stage_id"],
                due_date=item["due_date"],
                owner_id=item["owner_id"],
            )
            continue
        body.setdefault("conditions", []).append(
            {
                "id": str(uuid4()),
                "check_key": item["check_key"],
                "label": item["label"],
                "source_stage_id": item["source_stage_id"],
                "next_stage_id": item["next_stage_id"],
                "owner_id": item["owner_id"],
                "due_date": item["due_date"],
                "decided_by": str(decided_by),
            }
        )


def checks(evaluate_stage, body, stage):
    """Each condition carried into ``stage`` is ready only when its original check is."""
    carried = [item for item in body.get("conditions", ()) if item["next_stage_id"] == stage["id"]]
    if not carried:
        return []
    stages = {entry["id"]: entry for entry in body["stages"]}
    by_source = {}
    result = []
    for item in carried:
        source = stages.get(item["source_stage_id"])
        if source is not None and item["source_stage_id"] not in by_source:
            by_source[item["source_stage_id"]] = {
                check["key"]: check for check in evaluate_stage(source)["checks"]
            }
        original = by_source.get(item["source_stage_id"], {}).get(item["check_key"])
        state = original["state"] if original else "UNKNOWN"
        result.append(
            {
                "key": "condition:" + item["id"],
                "label": item["label"],
                "state": state,
                "detail": (
                    "上一阶段带条件通过的遗留项，已满足"
                    if state in {"READY", "READY_WITH_CONDITIONS"}
                    else "上一阶段带条件通过的遗留项，尚未满足"
                ),
                "ref": item,
            }
        )
    return result


def basis_changes(before, after):
    """What changed between the fixed review material and the current one, check by check."""
    old = {check["key"]: check for check in (before or {}).get("checks", ())}
    new = {check["key"]: check for check in after["checks"]}
    changes = []
    for key in [*old, *(key for key in new if key not in old)]:
        a, b = old.get(key), new.get(key)
        if a is not None and b is not None and digest(a) == digest(b):
            continue
        changes.append(
            {
                "key": key,
                "label": (b or a)["label"],
                "before": a["state"] if a else None,
                "after": b["state"] if b else None,
            }
        )
    if not changes and digest(before or {}) != digest(after):
        changes.append(
            {"key": None, "label": "来源版本或发布包内容有更新", "before": None, "after": None}
        )
    return changes
