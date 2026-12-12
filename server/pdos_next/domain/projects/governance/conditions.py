"""P251 decisions 4–6 (D820): a named decider can pass a stage with conditions.

Every exit check that is not ready at the decision becomes a condition of the next stage,
with an owner and a due date, recorded in the same T2 decision. The next stage's exit
re-checks the same rule against the current facts; nothing is waived by carrying it.
"""

from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import func, or_, select

from pdos_next.core.models import Grant, Principal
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


def is_redline(s, project, body, item):
    """P277 D954: true when a carried condition originated from a red-line framework outcome."""
    if not item:
        return False
    if item.get("redline") is True:
        return True
    check_key = item.get("check_key")
    if not check_key:
        return False
    from pdos_next.domain.projects.npi.rules import PERMANENT

    if check_key in PERMANENT:
        return True
    for stage in body.get("stages", ()):
        for outcome in stage.get("outcomes", ()):
            if outcome.get("key") == check_key and outcome.get("redline") is True:
                return True
    if getattr(project, "framework_id", None):
        from pdos_next.domain.projects.npi.models import FrameworkRevision

        framework = s.get(FrameworkRevision, project.framework_id)
        if framework and isinstance(framework.document, dict):
            for outcome in framework.document.get("outcomes", ()):
                if outcome.get("key") == check_key and outcome.get("redline") is True:
                    return True
    return False


def _carried(body, key):
    kind, _, identity = key.partition(":")
    if kind == "follow_up":
        return next(
            (item for item in body.get("follow_ups", ()) if item["task"]["id"] == identity), None
        )
    if kind == "condition":
        return next((item for item in body.get("conditions", ()) if item["id"] == identity), None)
    return None


def risk_required(s, project, body, check):
    return check["state"] == "BLOCKED" or is_redline(
        s, project, body, _carried(body, check["key"]) or {"check_key": check["key"]}
    )


# Only blocked release/test checks need a second person in addition to the decider.
RELEASE_TEST_CHECKS = {
    "release_package",
    "engineering",
    "manufacturing",
    "test_run",
    "review_metrics",
    "performance_report",
    "reliability_report",
    "software_test_report",
}


def peer_required(s, project, body, check):
    held = _carried(body, check["key"]) or {"check_key": check["key"]}
    return check["state"] in OPEN and (
        is_redline(s, project, body, held)
        or (check["state"] == "BLOCKED" and held.get("check_key") in RELEASE_TEST_CHECKS)
    )


def resolution_actions(s, project, body, check):
    held = _carried(body, check["key"])
    if not held or held.get("resolution"):
        return []
    actions = []
    if check["state"] in {"READY", "READY_WITH_CONDITIONS"} or (
        check["key"].startswith("follow_up:") and check["ref"].get("cancelled")
    ):
        actions.append("close")
    if check["key"].startswith("condition:") and check["state"] != "BLOCKED":
        source = next((st for st in body["stages"] if st["id"] == held["source_stage_id"]), {})
        if _waivable(s, project, source, held["check_key"]) and not is_redline(
            s, project, body, held
        ):
            actions.append("waive")
    return actions


def _waivable(s, project, source_stage, key):
    from pdos_next.domain.projects.npi.models import FrameworkRevision

    def conditional(outcomes):
        return any(o["key"] == key and o.get("when_any") and not o.get("redline") for o in outcomes)

    if key in {"baseline", "release_package", "configuration_recheck"} or key in source_stage.get(
        "rules", ()
    ):
        return False
    if not conditional(source_stage.get("outcomes", ())):
        return False
    if not project.framework_id:
        return True
    framework = s.get(FrameworkRevision, project.framework_id)
    return bool(framework and conditional(framework.document["outcomes"]))


def cosigners(s, ctx, project):
    from pdos_next.domain.projects.team.models import ProjectMember

    return set(
        s.scalars(
            select(ProjectMember.principal_id)
            .join(Principal, Principal.id == ProjectMember.principal_id)
            .join(
                Grant,
                (Grant.principal_id == Principal.id) & (Grant.tenant_id == Principal.tenant_id),
            )
            .where(
                ProjectMember.tenant_id == ctx.tenant_id,
                ProjectMember.project_id == project.id,
                ProjectMember.left_at.is_(None),
                Principal.active,
                Principal.kind == "human",
                Grant.category_id == project.category_id,
                Grant.can_write,
                or_(Grant.expires_at.is_(None), Grant.expires_at > func.now()),
                func.notification_subject_open(
                    ctx.tenant_id, Principal.id, "project", project.id, project.id
                ),
            )
        )
    )


def signatures(rows, review, material, eligible):
    if not review or not eligible:
        return {}
    checks = {check["key"]: check for check in open_checks(material)}
    signed = {}
    legacy_digest = None
    for row in rows:
        if (
            row.operation != "work.stage.risk.cosign"
            or row.actor_id not in eligible
            or row.review["review_id"] != review["id"]
        ):
            continue
        pins = row.review.get("checks")
        if pins is None:
            # Pre-P278 receipts only proved their item while the entire gate was unchanged.
            legacy_digest = legacy_digest or gate_digest(material)
            keys = [row.review["check_key"]] if row.review["gate_digest"] == legacy_digest else []
        else:
            keys = [
                key
                for key, pin in pins.items()
                if key in checks and pin["digest"] == digest(check_basis(checks[key]))
            ]
        for key in keys:
            signed[key] = {
                "actor_id": str(row.actor_id),
                "reason": row.review["reason"],
                "receipt_id": str(row.receipt_id),
            }
            if pins is not None:
                signed[key]["check_digest"] = pins[key]["digest"]
    return signed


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
        owner_id = held.get("owner_id") or str(project.owner_id)
        if check["key"].startswith("follow_up:"):
            from . import follow_ups

            owner_id = follow_ups.current_owner_id(
                s, ctx, project, check["key"].partition(":")[2], owner_id
            )
        result.append(
            {
                "check_key": check["key"],
                "label": check["label"],
                "state": check["state"],
                "owner_id": owner_id,
                "due_date": (
                    due
                    if not held.get("due_date") or held["due_date"] < today.isoformat()
                    else date.fromisoformat(held["due_date"])
                ).isoformat(),
                "risk_required": risk_required(s, project, body, check),
                "owner_fixed": check["key"].startswith("follow_up:"),
            }
        )
    return result


def fixed(
    s, ctx, project, body, material, payload, stage, next_stage, *, baseline_included, rows=()
):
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
    risk_keys = {key for key, check in checks.items() if risk_required(s, project, body, check)}
    peer_keys = {key for key in risk_keys if peer_required(s, project, body, checks[key])}
    eligible = cosigners(s, ctx, project) - {ctx.actor_id} if peer_keys else set()
    signed = signatures(rows, body.get("review"), material, eligible)
    for key, item in given.items():
        held = _carried(body, key)
        if key.startswith("follow_up:"):
            from . import follow_ups

            task_id = key.partition(":")[2]
            expected_owner = (
                follow_ups.current_owner_id(s, ctx, project, task_id, held["owner_id"])
                if held is not None
                else None
            )
            require(
                held is not None
                and task_id not in attached
                and str(item.owner_id) == expected_owner,
                "跟进任务的负责人是任务执行人，不能在决定里改。",
                "VALIDATION_FAILED",
                422,
            )
        risk = None
        if key in risk_keys:
            require(
                item.risk_reason,
                f"须对「{checks[key]['label']}」逐项具名接受风险并说明理由。",
                "MISSING_REQUIRED_EVIDENCE",
            )
            require(
                key not in peer_keys or not eligible or key in signed,
                "本项须先由另一位有权项目成员具名会签。",
                "NAMED_DECISION_REQUIRED",
            )
            risk = {"actor_id": str(ctx.actor_id), "reason": item.risk_reason}
            if key in peer_keys and key in signed:
                risk["cosignature"] = signed[key]
        grant = member(s, ctx, item.owner_id)
        require(grant.can_write, "跟进项负责人须有品类写入权限。", "FORBIDDEN_SCOPE", 403)
        check = checks[key]
        origin_key = (held or {}).get("check_key") or key
        redline = (
            False
            if key.startswith("follow_up:")
            else is_redline(s, project, body, held or {"check_key": origin_key})
        )
        result.append(
            {
                "check_key": key,
                "label": check["label"],
                "state": check["state"],
                "owner_id": str(item.owner_id),
                "due_date": item.due_date.isoformat(),
                "source_stage_id": (held or {}).get("source_stage_id") or stage["id"],
                "next_stage_id": next_stage["id"],
                **({"redline": True} if redline else {}),
                **({"risk_acceptance": risk} if risk else {}),
            }
        )
    return sorted(result, key=lambda item: item["check_key"])


def apply(body, conditions, decided_by, receipt_id):
    """Carry the decided conditions into the next stage's exit checks."""
    for item in conditions:
        risk = item.get("risk_acceptance")
        acceptance = {"risk_acceptance": {**risk, "receipt_id": str(receipt_id)}} if risk else {}
        held = _carried(body, item["check_key"])
        if held is not None:
            held.update(
                next_stage_id=item["next_stage_id"],
                due_date=item["due_date"],
                owner_id=item["owner_id"],
                **acceptance,
            )
            if item.get("redline"):
                held["redline"] = True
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
                **acceptance,
                **({"redline": True} if item.get("redline") else {}),
            }
        )


def checks(evaluate_stage, body, stage):
    """Each condition carried into ``stage`` is ready when resolved or its original check is."""
    carried = [item for item in body.get("conditions", ()) if item["next_stage_id"] == stage["id"]]
    if not carried:
        return []
    stages = {entry["id"]: entry for entry in body["stages"]}
    by_source = {}
    result = []
    for item in carried:
        resolution = item.get("resolution")
        if resolution:
            action = resolution.get("action")
            result.append(
                {
                    "key": "condition:" + item["id"],
                    "label": item["label"],
                    "state": "READY",
                    "detail": (
                        "项目负责人已具名豁免该遗留项"
                        if action == "waive"
                        else "项目负责人已具名关闭该遗留项"
                    ),
                    "ref": item,
                }
            )
            continue
        source = stages.get(item["source_stage_id"])
        if source is not None and item["source_stage_id"] not in by_source:
            by_source[item["source_stage_id"]] = {
                check["key"]: check for check in evaluate_stage(source)["checks"]
            }
        original = by_source.get(item["source_stage_id"], {}).get(item["check_key"])
        state = original["state"] if original else "UNKNOWN"
        ref = (
            {**item, "effective_ref": original["ref"]}
            if original and original.get("ref") is not None
            else item
        )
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
                "ref": ref,
                **(
                    {"source_check": check_basis(original)}
                    if original and original["state"] == "BLOCKED"
                    else {}
                ),
                **({"bindable": True} if original and original.get("bindable") else {}),
                **(
                    {"suggestion": original["suggestion"]}
                    if original and original.get("suggestion")
                    else {}
                ),
            }
        )
    return result


def check_basis(check):
    return {k: v for k, v in check.items() if k not in {"suggestion", "bindable"}}


def _fixed_basis(material):
    # Candidate identity and input controls are display hints, not signed evidence.
    return {
        **material,
        "checks": [check_basis(check) for check in material.get("checks", ())],
    }


def gate_digest(material):
    return digest(_fixed_basis(material))


def basis_changes(before, after):
    """What changed between the fixed review material and the current one, check by check."""
    before, after = _fixed_basis(before or {}), _fixed_basis(after)
    old = {check["key"]: check for check in before["checks"]}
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
