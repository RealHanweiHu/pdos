"""Common T1/T2 commands for adopted stages and frozen, named gate reviews."""

from copy import deepcopy
from dataclasses import dataclass
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select, tuple_

from pdos_next.core.accounts.management import named_administrator
from pdos_next.core.models import now
from pdos_next.core.service import digest, source_for
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.projects.models import PlanProposal, PlanRevision, Project, ProjectTask
from pdos_next.domain.projects.service import _definition, _project
from pdos_next.domain.projects.work.rules import require
from pdos_next.errors import DomainError

from . import conditions, follow_ups, review_pack
from .models import GovernanceEvent
from .rules import ENTRY, LABELS, STAGES, aggregate, health, stable, templates
from .schemas import (
    AdoptPayload,
    BaselinePayload,
    ConditionResolvePayload,
    DecidePayload,
    MilestonePayload,
    OutcomeBindPayload,
    ReviewPayload,
    RiskCosignPayload,
    WaivePayload,
)

category_lifecycle_fence = True


def events(s, ctx, project_id):
    from pdos_next.domain.projects.npi.withdrawal import stage_withdrawals

    rows = list(s.scalars(_event_query(ctx, [project_id])))
    withdrawn = stage_withdrawals(s, s.get(Project, project_id))
    for row in rows:
        row.withdrawal_receipt_id = withdrawn.get(str(row.id))
    return rows


def _event_query(ctx, project_ids):
    return (
        select(GovernanceEvent)
        .where(GovernanceEvent.tenant_id == ctx.tenant_id,
               GovernanceEvent.project_id.in_(project_ids))
        .order_by(GovernanceEvent.revision)
    )


def events_by_project(s, ctx, project_ids):
    from pdos_next.domain.projects.npi.withdrawal import stage_withdrawals_by_project

    withdrawn = stage_withdrawals_by_project(s, ctx.tenant_id, project_ids)
    grouped = {identity: [] for identity in project_ids}
    for row in s.scalars(_event_query(ctx, project_ids)):
        row.withdrawal_receipt_id = withdrawn.get(row.project_id, {}).get(str(row.id))
        grouped[row.project_id].append(row)
    return grouped


def state(rows):
    rows = [row for row in rows if not getattr(row, "withdrawal_receipt_id", None)]
    return (
        deepcopy(rows[-1].body)
        if rows
        else {
            "template": None,
            "stages": [],
            "position": 0,
            "baseline": None,
            "review": None,
            "bindings": {},
        }
    )


def _effective_release_reference(s, ctx, pid, project_id, reference):
    """P277 D954: follow a bound release package to its series's current effective revision."""
    if not reference:
        return None
    from pdos_next.domain.manufacturing.release.models import (
        ReleasePackage,
        ReleasePackageCurrent,
    )

    try:
        pkg_id = UUID(reference["id"])
    except (KeyError, TypeError, ValueError):
        return reference
    row = s.get(ReleasePackage, pkg_id)
    if (
        row is None
        or (row.tenant_id, row.category_id, row.product_id, row.project_id)
        != (ctx.tenant_id, ctx.category_id, pid, project_id)
    ):
        return reference
    current = s.scalar(
        select(ReleasePackageCurrent).where(
            ReleasePackageCurrent.tenant_id == ctx.tenant_id,
            ReleasePackageCurrent.category_id == ctx.category_id,
            ReleasePackageCurrent.product_id == pid,
            ReleasePackageCurrent.project_id == project_id,
            ReleasePackageCurrent.series_id == row.series_id,
        )
    )
    if current is None:
        return reference
    return {"id": str(current.version_id), "revision": current.revision}


def release_evidence(s, ctx, pid, project_id, reference):
    if not reference:
        return None, []
    from pdos_next.domain.manufacturing.release.service import get_package

    row, view = get_package(s, ctx, pid, UUID(reference["id"]))
    require(
        row.project_id == project_id and row.revision == reference["revision"],
        "发布包须对应本项目及固定版本。",
        "FORBIDDEN_SCOPE",
        403,
    )
    # A stage is visible to its project's audience. A private release packet
    # cannot be copied into a wider stage review or directory projection.
    from pdos_next.core.models import ObjectAudience
    from pdos_next.domain.projects.models import Project

    project = s.get(Project, project_id)
    safe = project.visibility == "private" or row.visibility == "category"
    if not safe and project.visibility == row.visibility == "audience":

        def audience(table, identity, owner):
            return {
                owner,
                *s.scalars(
                    select(ObjectAudience.principal_id).where(
                        ObjectAudience.tenant_id == ctx.tenant_id,
                        ObjectAudience.category_id == ctx.category_id,
                        ObjectAudience.object_type == table,
                        ObjectAudience.subject_id == identity,
                    )
                ),
            }

        safe = audience("projects", project.id, project.owner_id) <= audience(
            "release_packages", row.id, row.owner_id
        )
    require(safe, "发布包受众比项目更窄，不能将私有评审材料带入共享阶段。", "FORBIDDEN_SCOPE", 403)
    current = view.get("current")
    valid = view["applicability"] == "current" and current and current["version"] == reference
    view["current_for_stage"] = bool(valid)
    return stable(view), row.required_source_read_set


def _framework_template(s, project):
    plan = s.get(PlanRevision, project.current_plan_id) if project.current_plan_id else None
    proposal = s.get(PlanProposal, plan.proposal_id) if plan else None
    npi = proposal.input_snapshot.get("npi") if proposal else None
    if not npi:
        return None
    checked = npi["checked"]
    return {
        "id": "framework",
        "name": "轻量开发" if checked["path"] == "light" else "完整开发",
        "framework": checked["framework"],
        "plan_id": str(plan.id),
        "base_plan_id": str(proposal.base_plan_id) if proposal.base_plan_id else None,
        "stages": [
            {
                **stage,
                "rules": STAGES.get(stage["key"], ("", ["engineering"]))[1],
                "entry_rules": ENTRY.get(stage["key"], ["engineering"]),
                "outcomes": [v for v in checked["outcomes"] if v["stage"] == stage["key"]],
                "metrics": [v for v in checked["metrics"] if v["stage"] == stage["key"]],
                **(
                    {
                        "freeze_points": [
                            v
                            for v in checked.get("freeze_points", ())
                            if v["stage"] == stage["key"]
                        ]
                    }
                    if checked.get("freeze_points")
                    else {}
                ),
                "task_key": npi["basis"]["milestones"][stage["key"]],
            }
            for stage in checked["stages"]
        ],
    }


def effective_state(s, project, rows):
    body = state(rows)
    if not body["stages"] or body["position"] >= len(body["stages"]):
        return body
    template = _framework_template(s, project)
    if not template:
        return body
    prior_plan = body["template"].get("plan_id")
    if prior_plan == template["plan_id"]:
        return body

    prior = (body.get("framework_review") or {}).get("from") or body["template"].get("framework")
    if prior is None:
        adopted = next(
            (row.review["template"] for row in rows if row.operation == "work.stage.adopt"), {}
        )
        prior = adopted.get("framework")
    if prior and prior != template["framework"]:
        from pdos_next.domain.projects.npi.catalog import difference
        from pdos_next.domain.projects.npi.models import FrameworkRevision

        old = s.get(FrameworkRevision, UUID(prior["id"]))
        new = s.get(FrameworkRevision, project.framework_id)
        changes = difference(old.document, new.document)
        body["framework_review"] = {
            "from": prior,
            "to": template["framework"],
            "redlines": [
                change["after"]
                for change in changes
                if change["section"] == "outcomes"
                and change["after"]
                and change["after"]["redline"]
                and not (change["before"] or {}).get("redline")
            ],
        }
    position = body["position"]
    passed = body["stages"][:position]
    current = body["stages"][position]
    old_ids = {stage["key"]: stage["id"] for stage in body["stages"]}
    passed_keys = {stage["key"] for stage in passed}
    upcoming = [
        {
            **stage,
            "id": old_ids.get(stage["key"]) or str(uuid5(project.id, stage["key"])),
        }
        for stage in template["stages"]
        if stage["key"] not in passed_keys
    ]
    for stage in upcoming:
        body["bindings"].setdefault(stage["id"], {})["task_key"] = stage["task_key"]
    adopted_current = next((stage for stage in upcoming if stage["key"] == current["key"]), None)
    if adopted_current is None:
        current["evidence_plan_id"] = (
            current.get("evidence_plan_id") or prior_plan or template["base_plan_id"]
        )
    body["stages"] = [
        *passed,
        adopted_current or current,
        *(stage for stage in upcoming if stage["key"] != current["key"]),
    ]
    body["template"].update(
        name=template["name"], framework=template["framework"], plan_id=template["plan_id"]
    )
    known_stages = {stage["id"] for stage in body["stages"]}
    for item in (*body.get("follow_ups", ()), *body.get("conditions", ())):
        if item["next_stage_id"] not in known_stages:
            item["next_stage_id"] = body["stages"][position]["id"]
    return body


def gate(s, ctx, pid, project, body, *, stage=None, reference=None, include_follow_ups=True,
         metric_bindings=None, strict_metrics=False, project_root=None):
    project_root = project_root or _project(s, ctx, pid, project.id)
    _, _, definition = project_root
    stage = stage or (
        body["stages"][body["position"]] if body["position"] < len(body["stages"]) else None
    )
    evidence, reads = None, []
    if reference:
        try:
            evidence, reads = release_evidence(s, ctx, pid, project.id, reference)
        except DomainError as error:
            if error.code not in {
                "FORBIDDEN_SCOPE",
                "SOURCE_STALE",
                "SOURCE_UNAVAILABLE",
                "RECHECK_REQUIRED",
                "VERSION_CONFLICT",
            }:
                raise
    g0 = {
        "state": "READY"
        if project.g0_decision_id and definition["source_status"] == "current"
        else "UNKNOWN",
        "detail": "固定立项决定与定义来源",
        "ref": str(project.g0_decision_id) if project.g0_decision_id else None,
    }
    baseline = body["baseline"]
    baseline_current = baseline and baseline["plan"]["id"] == str(project.current_plan_id)
    values = {
        "g0": g0,
        "baseline": {
            "state": "READY" if baseline_current else "UNKNOWN",
            "detail": "当前计划已具名批准" if baseline_current else "当前计划尚无适用的批准基线",
            "ref": baseline,
        },
    }
    for discipline in ("engineering", "manufacturing"):
        assessment = evidence["assessments"][discipline] if evidence else None
        valid = bool(evidence and evidence["current_for_stage"])
        approvals = (
            [
                d
                for d in evidence["decisions"]
                if d["discipline"] == discipline
                and d["applicability"] == "current"
                and (
                    not d["decision"].get("expiry")
                    or now()
                    < __import__("datetime").datetime.fromisoformat(
                        d["decision"]["expiry"].replace("Z", "+00:00")
                    )
                )
            ]
            if valid
            else []
        )
        computed = assessment["state"] if valid else "UNKNOWN"
        if computed != "BLOCKED" and not approvals:
            computed = "UNKNOWN"
        values[discipline] = {
            "state": computed,
            "detail": "规则结果与专业签核分别核对",
            "assessment": assessment,
            "decisions": approvals,
            "ref": reference,
        }
    declaration = (
        evidence["package"]["declaration"] if evidence and evidence["current_for_stage"] else None
    )
    scope = declaration["release_scope"] if declaration else None
    # Applicability is an explicit scope, not customer acceptance or external delivery.
    delivery_known = bool(
        scope
        and scope.get("quantity")
        and scope.get("unit")
        and (scope.get("site") or scope.get("regions"))
    )
    values["delivery"] = {
        "state": aggregate([values["engineering"]["state"], values["manufacturing"]["state"]])
        if delivery_known
        else "UNKNOWN",
        "detail": "固定用途、数量及地点/地区；客户承认和真实外发仍独立办理",
        "scope": scope,
        "purpose": declaration["purpose"] if declaration else None,
        "limits": declaration.get("limits", []) if declaration else [],
    }
    checks = (
        [{"key": key, "label": LABELS[key], **values[key]} for key in stage["rules"]]
        if stage
        else []
    )
    required_reads = {r["artifact_id"]: r for r in reads}
    if stage and stage.get("outcomes"):
        from .npi_outcomes import evaluate

        outcome_bindings = body["bindings"].get(stage["id"], {}).get("outcomes", {})
        configuration = declaration["subject_config"] if declaration else None
        # D957 reads the project-linked published definition; D959/D960 add the explicit
        # outcome bindings and the declared configuration.
        checks.extend(
            evaluate(s, ctx, project, stage, definition, outcome_bindings, configuration)
        )
        for ref in definition["sources"]:
            required_reads[ref["artifact_id"]] = {
                "artifact_id": ref["artifact_id"],
                "expected_revision": ref["expected_revision"],
            }
    if stage and include_follow_ups:
        checks.extend(
            follow_ups.checks(
                s,
                ctx,
                pid,
                project,
                [
                    item
                    for item in body.get("follow_ups", ())
                    if item["next_stage_id"] == stage["id"]
                ],
            )
        )
        def _evaluate_source(source):
            source_ref = body["bindings"].get(source["id"], {}).get("release_package")
            current_ref = reference or body["bindings"].get(stage["id"], {}).get("release_package")
            effective_ref = _effective_release_reference(
                s, ctx, pid, project.id, source_ref or current_ref
            )
            evaluated = gate(
                s,
                ctx,
                pid,
                project,
                body,
                stage=source,
                reference=effective_ref,
                include_follow_ups=False,
                project_root=project_root,
            )
            for ref in evaluated.get("required_source_read_set", ()):
                required_reads[ref["artifact_id"]] = ref
            return evaluated

        checks.extend(conditions.checks(_evaluate_source, body, stage))
    for ref in definition["sources"]:
        required_reads[ref["artifact_id"]] = {
            "artifact_id": ref["artifact_id"],
            "expected_revision": ref["expected_revision"],
        }
    metrics = []
    if stage and stage.get("metrics"):
        from .metrics import evaluate as evaluate_metrics

        bindings = metric_bindings if metric_bindings is not None else (
            body["bindings"].get(stage["id"], {}).get("metric_bindings", {})
        )
        metrics, metric_reads = evaluate_metrics(
            s, ctx, project, stage, bindings, strict=strict_metrics, release=evidence,
        )
        required_reads.update({ref["artifact_id"]: ref for ref in metric_reads})
    if (evidence and evidence.get("configuration_recheck")) or any(
        m.get("applicability") == "needs_recheck" for m in metrics
    ):
        checks.append(
            {
                "key": "configuration_recheck",
                "label": "配置版本复核",
                "state": "BLOCKED",
                "detail": "请重新绑定当前版本或具名说明测试沿用理由。",
            }
        )
    close_review = {}
    if stage and stage in body["stages"][-1:]:
        from pdos_next.domain.projects.lifecycle import inventory

        close_review["open_items"] = inventory(s, ctx, project)
    return {
        **close_review,
        "stage_id": stage["id"] if stage else None,
        "state": aggregate([c["state"] for c in checks]),
        "checks": checks,
        "maturity": {k: values[k] for k in ("engineering", "manufacturing", "delivery")},
        "release": evidence,
        **(
            {"review_metrics": metrics}
            if stage and stage.get("metrics")
            else {}
        ),
        **({"framework_review": body["framework_review"]} if body.get("framework_review") else {}),
        "required_source_read_set": list(required_reads.values()),
    }


READY_STATES = ("READY", "READY_WITH_CONDITIONS")


def gate_counts(result):
    """出口项 X/Y 就绪, 指标 X/Y 达标 for one evaluated gate (D981)."""
    checks, metrics = result["checks"], result.get("review_metrics", [])
    return {
        "checks_ready": sum(1 for check in checks if check["state"] in READY_STATES),
        "checks_blocked": sum(1 for check in checks if check["state"] == "BLOCKED"),
        "checks_unknown": sum(1 for check in checks if check["state"] == "UNKNOWN"),
        "checks_total": len(checks),
        "metrics_met": sum(1 for metric in metrics if metric.get("state") == "met"),
        "metrics_total": len(metrics),
    }


def overdue_tasks(s, ctx, pid, project_id):
    """P253: open tasks past their due date."""
    return overdue_tasks_by_project(s, ctx, [(pid, project_id)]).get(project_id, [])


def overdue_tasks_by_project(s, ctx, product_projects):
    from sqlalchemy import func

    from pdos_next.domain.projects.work.effective_due import OVERDUE_STATES, due_at
    from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

    due = due_at(WorkTaskVersion)
    rows = s.execute(
        select(
            WorkTaskCurrent.project_id,
            WorkTaskVersion.task_id,
            WorkTaskVersion.body["title"].astext,
            WorkTaskVersion.body["assignee_id"].astext,
            due,
        )
        .select_from(WorkTaskCurrent)
        .join(
            WorkTaskVersion,
            (WorkTaskVersion.tenant_id == WorkTaskCurrent.tenant_id)
            & (WorkTaskVersion.id == WorkTaskCurrent.version_id),
        )
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            tuple_(WorkTaskCurrent.product_id, WorkTaskCurrent.project_id).in_(product_projects),
            WorkTaskCurrent.state.in_(OVERDUE_STATES),
            due < func.transaction_timestamp(),
        )
        .order_by(due, WorkTaskVersion.task_id)
    ).all()
    result = {}
    for project_id, task_id, title, assignee, at in rows:
        result.setdefault(project_id, []).append(
            {"task_id": str(task_id), "title": title, "assignee_id": assignee,
             "due_at": at.isoformat()}
        )
    return result


def _customer_acceptances(s, ctx, pid, project_id):
    from pdos_next.domain.delivery.customer_acceptance.service import project_listing

    return project_listing(s, ctx, pid, project_id)


def _project_health(project, body, current, result, timeline, *, overdue, pending):
    from pdos_next.domain.projects.cockpit.rules import slip

    adopted = bool(body["stages"])
    baseline = body["baseline"]
    baseline_current = bool(baseline and baseline["plan"]["id"] == str(project.current_plan_id))
    checks_by_key = {check["key"]: check["state"] for check in result["checks"]}
    g0_missing = not project.g0_decision_id or checks_by_key.get("g0", "READY") != "READY"
    baseline_missing = bool(current and current["key"] != "concept" and not baseline_current)
    legacy_unknown = project.framework_id is None and result["state"] == "UNKNOWN"
    return health(
        gate_state=result["state"],
        overdue=overdue,
        overdue_conditions=sum(
            1
            for c in body.get("conditions", ())
            if current
            and c["next_stage_id"] == current["id"]
            and not c.get("resolution")
            and c["due_date"] < now().date().isoformat()
        ),
        pending=pending,
        adopted=adopted,
        slipped=slip(timeline)["state"] == "late",
        setup_incomplete=(not adopted) or g0_missing or baseline_missing or legacy_unknown,
    )


def view(s, ctx, pid, project_id, *, summary_only=False):
    return _view(s, ctx, pid, _project(s, ctx, pid, project_id), summary_only=summary_only)


def _view(s, ctx, pid, project_root, *, summary_only, rows=None, late_tasks=None):
    project, _, definition = project_root
    can_approve = project.owner_id == ctx.requester_id or (
        not summary_only and named_administrator(s, ctx)
    )
    specification = None
    waiver_basis = None
    if project.framework_id and not summary_only:
        specification = {
            "id": definition["id"],
            "revision": definition["revision"],
            "state": definition["status"],
            "title": definition["title"],
            "receipt_id": definition["publication_receipt_id"],
            "source_status": definition["source_status"],
            "open_items": [
                {"key": item["key"], "name": item["parameter"], "state": item["availability"]}
                for item in definition["specs"]
                if item["availability"] in {"unknown", "conflicted"}
            ],
        }
        from pdos_next.domain.projects.npi.planning import material as framework_material
        from pdos_next.domain.projects.npi.waivers import current as current_waivers

        framework, _, _, _, outcomes, _ = framework_material(s, ctx, project, definition)
        waiver_basis = {
            "framework": {"id": str(framework.id), "revision": framework.revision},
            "definition": {"id": definition["id"], "revision": definition["revision"]},
            "outcomes": [item.model_dump(mode="json") for item in outcomes if item.waivable],
            "current": current_waivers(s, project, framework, definition),
        }
    if rows is None:
        rows = events(s, ctx, project.id)
    body = effective_state(s, project, rows)
    stages, position = body["stages"], body["position"]
    current = stages[position] if position < len(stages) else None
    # After completion, retain the final stage's actual evidence and dates.
    displayed = current or (stages[-1] if stages else None)
    binding = body["bindings"].get(displayed["id"], {}) if displayed else {}
    review = body.get("review")
    result = gate(
        s, ctx, pid, project, body, stage=displayed, reference=binding.get("release_package"),
        project_root=project_root,
    )
    metric_inputs = None
    if not summary_only and displayed and displayed.get("metrics"):
        from .metrics import choices

        metric_inputs = choices(s, ctx, project, stage=displayed, release=result["release"])
    next_stage = stages[position + 1] if position + 1 < len(stages) else None
    next_result = (
        gate(
            s,
            ctx,
            pid,
            project,
            body,
            stage={**next_stage, "rules": next_stage.get("entry_rules", [])},
            reference=body["bindings"].get(next_stage["id"], {}).get("release_package"),
            include_follow_ups=False, project_root=project_root,
        )
        if next_stage and not summary_only
        else None
    )
    if late_tasks is None:
        late_tasks = overdue_tasks(s, ctx, pid, project.id)
    overdue = len(late_tasks)
    current_digest = conditions.gate_digest(result)
    valid_review = bool(
        review
        and review["stage_id"] == result["stage_id"]
        and review["gate_digest"] == current_digest
    )
    plan = s.get(PlanRevision, project.current_plan_id) if project.current_plan_id else None
    decision = None
    peer_checks = (
        [c for c in conditions.open_checks(result) if conditions.peer_required(s, project, body, c)]
        if review and not summary_only
        else []
    )
    eligible = conditions.cosigners(s, ctx, project) if peer_checks else set()
    peer_keys = {c["key"] for c in peer_checks}
    peers = eligible - {ctx.requester_id}
    own_signatures = (
        conditions.signatures(rows, review, result, {ctx.requester_id})
        if ctx.requester_id in eligible else {}
    )
    if not summary_only and review and review["stage_id"] == result["stage_id"] and can_approve:
        signed = conditions.signatures(rows, review, result, peers)
        # P251 第 4–6 项 (D820): what the decider needs to pass with conditions, to decide on
        # the current basis after it changed, and to approve the baseline with the plan stage.
        baseline_due = bool(
            current
            and "baseline" in current["rules"]
            and plan
            and not (body["baseline"] and body["baseline"]["plan"]["id"] == str(plan.id))
        )
        suggestions = conditions.suggest(
            s, ctx, project, body, result, next_stage, baseline_included=baseline_due
        )
        decision = {
            "basis_digest": current_digest,
            **(
                {"basis_changes": conditions.basis_changes(_submitted_gate(rows, review), result)}
                if not valid_review
                else {}
            ),
            "baseline_plan": {"id": str(plan.id), "revision": plan.revision}
            if baseline_due
            else None,
            "conditions": [
                {
                    **c,
                    "cosign_required": bool(peers) and c["check_key"] in peer_keys,
                    "cosignature": signed.get(c["check_key"]),
                }
                for c in suggestions
            ],
            "open_checks": len(conditions.open_checks(result, baseline_included=baseline_due)),
            "next_stage_name": next_stage["name"] if next_stage else None,
            "people": conditions.people(s, ctx, project) if suggestions else [],
        }
    result["review_current"] = valid_review
    task_key = binding.get("task_key")
    # P258 / D858 step 2d: the milestone's dates are those of the task its plan item became,
    # computed from the tasks; the plan forecast stays only for items that have no task.
    task_dates = {}
    plan_dates = {}
    if task_key or (plan and not summary_only):
        from pdos_next.domain.projects.work.forecast import dates_by_plan_key

        plan_dates = dates_by_plan_key(s, ctx, project)
        task_dates = plan_dates.get(task_key) or {}
    planned = task_dates.get("forecast") or (
        next((t for t in plan.forecast["tasks"] if t["key"] == task_key), None) if plan else None
    )
    baseline_task = ((body["baseline"] or {}).get("task_dates") or {}).get(task_key) or next(
        (
            t
            for t in (body["baseline"] or {}).get("forecast", {}).get("tasks", [])
            if t["key"] == task_key
        ),
        None,
    )
    timeline = {
        "task_key": task_key,
        "baseline": baseline_task,
        "forecast": planned,
        "actual": None,
    }
    if displayed:
        latest_decision = next(
            (
                r
                for r in reversed(rows)
                if r.operation == "work.stage.decide"
                and r.review.get("stage_id") == displayed["id"]
                and r.review.get("outcome") == "approved"
            ),
            None,
        )
        timeline["actual"] = latest_decision.created_at.isoformat() if latest_decision else None
    summary = {
        "timeline": timeline,
        # P253 step 3: what makes health "有风险" for lateness: open tasks past their date.
        "overdue_tasks": late_tasks,
        "template": body["template"],
        "stages": [
            {
                **stage,
                "status": "passed" if i < position else "current" if i == position else "upcoming",
                "actual": next(
                    (
                        r.created_at.isoformat()
                        for r in reversed(rows)
                        if r.operation == "work.stage.decide"
                        and r.review.get("stage_id") == stage["id"]
                        and r.review.get("outcome") == "approved"
                    ),
                    None,
                ),
            }
            for i, stage in enumerate(stages)
        ],
        "current_stage": current,
        "completed": bool(stages and position >= len(stages)),
        # D981: 出口项就绪数与指标达标数, counted once here for the page and 小Pai.
        "gate": {**result, "counts": gate_counts(result)},
        "health": _project_health(
            project, body, current, result, timeline, overdue=overdue, pending=valid_review
        ),
    }
    if summary_only:
        return summary
    history = [
        {
            "id": str(r.id),
            "revision": r.revision,
            "operation": r.operation,
            "actor_id": str(r.actor_id),
            "at": r.created_at.isoformat(),
            "receipt_id": str(r.receipt_id),
            "reason": r.review.get("reason"),
            **({"on_behalf_of": r.review["on_behalf_of"]} if "on_behalf_of" in r.review else {}),
            "outcome": r.review.get("outcome"),
            "stage_name": r.review.get("stage_name"),
            "withdrawal_receipt_id": getattr(r, "withdrawal_receipt_id", None),
            **({"follow_ups": r.review["follow_ups"]} if r.review.get("follow_ups") else {}),
            **(
                {
                    "conditions": [
                        {
                            **c,
                            "risk_acceptance": {
                                **c["risk_acceptance"],
                                "receipt_id": str(r.receipt_id),
                            },
                        }
                        if c.get("risk_acceptance")
                        else c
                        for c in r.review["conditions"]
                    ]
                }
                if r.review.get("conditions")
                else {}
            ),
            **(
                {"condition_resolution": r.review["condition_resolution"]}
                if r.review.get("condition_resolution")
                else {}
            ),
            **({"baseline_plan": r.review["baseline"]["plan"]} if r.review.get("baseline") else {}),
            **({"basis_refixed": True} if r.review.get("basis_refixed") else {}),
        }
        for r in rows
    ]
    plan_tasks = (
        [{"key": t["key"], "title": t["title"]} for t in plan.forecast["tasks"]] if plan else []
    )
    prepared = review_pack.pack(s, ctx, project, body, current, result, binding, review)
    # D850 J-13: the one line a baseline approver needs: when the plan now finishes, and
    # when the approved baseline said it would.
    finishes = [
        value["forecast"]["latest_finish"]
        for value in plan_dates.values()
        if value["forecast"].get("latest_finish")
    ]
    approved = body["baseline"] or {}
    baseline_finishes = [
        value["latest_finish"]
        for value in (approved.get("task_dates") or {}).values()
        if value.get("latest_finish")
    ] or [approved.get("forecast", {}).get("latest_finish")]
    plan_finish = {
        "forecast": max(finishes) if finishes else None,
        "baseline": max(filter(None, baseline_finishes), default=None),
    }
    return {
        "project_id": str(project.id),
        "project_revision": project.revision,
        "condition_actions": {
            c["key"]: conditions.resolution_actions(s, project, body, c)
            for c in result["checks"] if c["key"].startswith(("condition:", "follow_up:"))
            and project.owner_id == ctx.requester_id and not c["ref"].get("resolution")
        },
        "risks_to_cosign": [
            {"key": c["key"], "label": c["label"]}
            for c in peer_checks
            if ctx.requester_id in eligible and c["key"] not in own_signatures
        ],
        "revision": rows[-1].revision if rows else 0,
        **summary,
        "plan_tasks": plan_tasks,
        **({"specification": specification} if specification else {}),
        **({"waiver_basis": waiver_basis} if waiver_basis else {}),
        **({"metric_inputs": metric_inputs} if metric_inputs is not None else {}),
        # P97 第 8 项: customer acceptances are listed as review basis, never a gate check.
        "customer_acceptances": _customer_acceptances(s, ctx, pid, project.id),
        "plan": {"id": str(plan.id), "revision": plan.revision, "finish": plan_finish}
        if plan
        else None,
        "bindings": body["bindings"],
        "next_gate": next_result,
        "baseline": body["baseline"],
        "review": review,
        **({"decision": decision} if decision else {}),
        # P252 item 4 (D823): the current stage's review, already assembled for its owner.
        **({"review_pack": prepared} if prepared else {}),
        "history": history,
        "can_approve": can_approve,
        "can_manage": project.owner_id == ctx.requester_id,
        "available_follow_ups": follow_ups.available(s, project)
        if next_stage and can_approve
        else [],
        "templates": ([entry] if (entry := _framework_template(s, project)) else [])
        if project.framework_id
        else templates(),
    }


@dataclass
class Validated:
    project: object
    rows: list
    body: dict
    review: dict
    confirmation_id: object = None


def _baseline_review(s, ctx, product, project, link, body, ref):
    """The plan baseline a named approver fixes: by itself, or within the planning
    stage's decision (P251 第 6 项)."""
    review = {}
    plan = s.get(PlanRevision, ref.id)
    require(
        plan
        and plan.project_id == project.id
        and plan.id == project.current_plan_id
        and plan.revision == ref.revision,
        "请批准当前项目的实际计划版本。",
        "VERSION_CONFLICT",
    )
    if project.framework_id:
        from pdos_next.domain.categories.preproject.baseline import published_baseline

        current, _ = _definition(s, ctx, product.id, link.definition_id, link.definition_revision)
        require(
            current.status == "published",
            "请先完成具名规格冻结，再批准 G1。",
            "MISSING_REQUIRED_EVIDENCE",
        )
        frozen = published_baseline(
            s,
            ctx,
            product.id,
            current.revision,
            definition_id=current.id,
            variant_id=link.variant_id,
        )
        review["definition_publication"] = frozen["publication"]
    require(
        plan.forecast["earliest_finish"] and plan.forecast["latest_finish"],
        "计划仍有未知工时，请补齐后批准基线。",
        "MISSING_REQUIRED_EVIDENCE",
    )
    require(
        not body["baseline"] or body["baseline"]["plan"] != ref.model_dump(mode="json"),
        "本版计划已有批准基线。",
        "VERSION_CONFLICT",
    )
    review["plan"] = ref.model_dump(mode="json")
    review["forecast"] = plan.forecast
    # P258 / D858 step 2d: the baseline also fixes each task's planned dates as they are
    # now, keyed by the plan item the milestones bind to.
    from pdos_next.domain.projects.work.forecast import dates_by_plan_key

    review["task_dates"] = {
        key: value["planned"] for key, value in dates_by_plan_key(s, ctx, project).items()
    }
    review["previous_baseline"] = body["baseline"]
    return review


def _baseline_body(review, identity, revision, ctx, **extra):
    return {
        "id": str(identity),
        "revision": revision,
        "plan": review["plan"],
        "forecast": review["forecast"],
        **({"task_dates": review["task_dates"]} if review.get("task_dates") else {}),
        **(
            {"definition_publication": review["definition_publication"]}
            if "definition_publication" in review
            else {}
        ),
        "approved_by": str(ctx.requester_id),
        "at": now().isoformat(),
        **extra,
    }


def _submitted_gate(rows, submitted):
    """The gate material fixed when the review was submitted."""
    row = next((r for r in rows if str(r.id) == submitted["id"]), None)
    return row.review.get("gate") if row else None


def requires_category_write(command):
    # Named oversight has its own authority in a readable project.
    return command.operation not in {"work.stage.decide", "work.baseline.approve"}


def validate(s, ctx, command, product, payload):
    if not ctx.agent_run_id:
        human(s, ctx)
    require(command.expected_revision == product.revision, "型号范围已变化。", "VERSION_CONFLICT")
    if isinstance(payload, (OutcomeBindPayload, RiskCosignPayload, ConditionResolvePayload)):
        human(s, ctx)
    peer_signing = isinstance(payload, RiskCosignPayload)
    if peer_signing:
        from pdos_next.core.models import Product

        s.scalar(select(Product).where(Product.id == product.id).with_for_update())
    approval = isinstance(payload, (DecidePayload, BaselinePayload))
    administrator = approval and named_administrator(s, ctx)
    if approval:
        from pdos_next.core.service import require_access

        human(s, ctx)
        require_access(s, ctx, product.id, write=not administrator, lock=True)
    project, link, _ = _project(
        s,
        ctx,
        product.id,
        payload.project_id,
        write=not peer_signing,
        administrator=administrator,
    )
    if ctx.agent_run_id:
        from pdos_next.domain.projects.npi.automatic import require_context

        require_context(s, ctx, project, command.operation)
    require(
        project.revision == payload.expected_project_revision,
        "项目已变化，请刷新。",
        "VERSION_CONFLICT",
    )
    rows = events(s, ctx, project.id)
    require(
        (rows[-1].revision if rows else 0) == payload.expected_governance_revision,
        "阶段记录已变化，请重新核对。",
        "VERSION_CONFLICT",
    )
    body = effective_state(s, project, rows)
    previous_binding = {}
    if isinstance(payload, ReviewPayload):
        previous_binding = body["bindings"].get(str(payload.stage_id), {})
    material = gate(
        s, ctx, product.id, project, body, reference=previous_binding.get("release_package")
    )
    review = {
        "operation": command.operation,
        "project_id": str(project.id),
        "project_revision": project.revision,
        "governance_revision": len(rows),
        "name": project.name,
        "reason": payload.reason,
        "effect": "保留固定记录、具名办理人与回执；不代替专业批准、实际预约、个人承诺或外发。",
    }
    if approval and project.owner_id != ctx.requester_id:
        require(len(payload.reason.strip()) >= 3, "代办审批请填写理由。", "VALIDATION_FAILED")
        review["on_behalf_of"] = str(project.owner_id)
    if isinstance(payload, AdoptPayload):
        require(
            not body["stages"],
            "本项目已经采用阶段模板；不能替换已生效的阶段历史。",
            "VERSION_CONFLICT",
        )
        if project.framework_id:
            template = _framework_template(s, project)
            require(
                payload.template == "framework" and template,
                "请采用已检查计划的固定框架路径。",
                "MISSING_REQUIRED_EVIDENCE",
            )
        else:
            template = next((t for t in templates() if t["id"] == payload.template), None)
            require(template is not None, "此项目尚无框架计划。", "MISSING_REQUIRED_EVIDENCE")
        review["template"] = template
    elif isinstance(payload, OutcomeBindPayload):
        from .npi_outcomes import _domain_facts, evidence_scope

        stage = next((v for v in body["stages"] if v["id"] == str(payload.stage_id)), None)
        current = (
            body["stages"][body["position"]] if body["position"] < len(body["stages"]) else None
        )
        carried = any(
            item["source_stage_id"] == str(payload.stage_id)
            and item["check_key"] == payload.outcome_key
            and current
            and item["next_stage_id"] == current["id"]
            and not item.get("resolution")
            for item in body.get("conditions", ())
        )
        require(
            stage
            and current
            and (stage == current or carried)
            and any(o["key"] == payload.outcome_key for o in stage.get("outcomes", ())),
            "请选择当前阶段成果或在途遗留成果。",
            "VERSION_CONFLICT",
        )
        stage_binding = body["bindings"].get(stage["id"], {})
        material = gate(
            s,
            ctx,
            product.id,
            project,
            body,
            stage=stage,
            reference=stage_binding.get("release_package"),
        )
        release = material["release"] or {}
        config = (
            release["package"]["declaration"]["subject_config"]
            if release.get("current_for_stage")
            else None
        )
        # D957: gates read the project's linked published definition, not the latest draft.
        _, definition = _definition(
            s, ctx, product.id, link.definition_id, link.definition_revision
        )
        ref = _domain_facts(
            s,
            ctx,
            project,
            {payload.outcome_key},
            **evidence_scope(stage, definition, stage_binding.get("outcomes", {}), config),
            pinned=payload.evidence,
        ).get(payload.outcome_key)
        require(ref, "指定版本不再是当前项目该成果的有效证据。", "SOURCE_STALE")
        review.update(
            stage_id=stage["id"],
            stage_name=stage["name"],
            outcome_key=payload.outcome_key,
            evidence=payload.evidence.model_dump(mode="json"),
            source=ref,
        )
    elif isinstance(payload, RiskCosignPayload):
        submitted = body.get("review")
        require(
            submitted
            and submitted["id"] == str(payload.review.id)
            and submitted["revision"] == payload.review.revision,
            "评审已变化。",
            "VERSION_CONFLICT",
        )
        stage = body["stages"][body["position"]]
        eligible = conditions.cosigners(s, ctx, project)
        require(
            ctx.actor_id in eligible, "会签须由有办理权限的项目成员完成。", "FORBIDDEN_SCOPE", 403
        )
        reference = body["bindings"].get(stage["id"], {}).get("release_package")
        material = gate(s, ctx, product.id, project, body, reference=reference)
        checks = {c["key"]: c for c in conditions.open_checks(material)}
        signed = conditions.signatures(rows, submitted, material, {ctx.actor_id})
        pins = {}
        for key in payload.check_keys:
            check = checks.get(key)
            require(
                check and conditions.peer_required(s, project, body, check),
                "所选检查项当前无需风险会签。",
                "VERSION_CONFLICT",
            )
            require(key not in signed, "你已对所选检查项的当前依据会签。", "VERSION_CONFLICT")
            basis = conditions.check_basis(check)
            pins[key] = {"digest": digest(basis), "basis": basis}
        review.update(
            stage_id=stage["id"], stage_name=stage["name"], review_id=submitted["id"], checks=pins
        )
    elif isinstance(payload, WaivePayload):
        from pdos_next.domain.projects.npi.planning import material as framework_material
        from pdos_next.domain.projects.npi.waivers import current, definition_basis

        definition_row, definition = _definition(
            s, ctx, product.id, link.definition_id, link.definition_revision
        )
        framework, _, _, _, outcomes, _ = framework_material(s, ctx, project, definition)
        require(
            payload.framework.id == framework.id
            and payload.framework.revision == framework.revision
            and payload.definition.id == definition_row.id
            and payload.definition.revision == definition_row.revision,
            "框架或型号定义已变化，请重新核对成果适用性。",
            "VERSION_CONFLICT",
        )
        outcome = next((item for item in outcomes if item.key == payload.outcome_key), None)
        require(
            outcome and outcome.waivable,
            "只能对已触发且可豁免的条件成果办理具名豁免。",
            "VALIDATION_FAILED",
            422,
        )
        require(
            outcome.key not in current(s, project, framework, definition),
            "此成果已有当前有效的具名豁免。",
            "VERSION_CONFLICT",
        )
        review["waiver"] = {
            "framework": payload.framework.model_dump(mode="json"),
            "definition": payload.definition.model_dump(mode="json"),
            "definition_basis": definition_basis(definition),
            "outcome": outcome.model_dump(mode="json"),
            "reason": payload.reason,
        }
    elif isinstance(payload, ConditionResolvePayload):
        require(
            ctx.agent_run_id is None,
            "关闭或豁免遗留条件须由项目负责人本人办理。",
            "NAMED_DECISION_REQUIRED",
            403,
        )
        require(
            body["position"] < len(body["stages"]),
            "项目已完成，没有在途阶段条件。",
            "VERSION_CONFLICT",
        )
        stage = body["stages"][body["position"]]
        binding = body["bindings"].get(stage["id"], {})
        material = gate(s, ctx, product.id, project, body, reference=binding.get("release_package"))
        held = conditions._carried(body, payload.condition_key)
        require(
            held is not None and held["next_stage_id"] == stage["id"],
            "请选择当前阶段的遗留条件。",
            "SOURCE_UNAVAILABLE",
        )
        require(
            not held.get("resolution"),
            "该遗留条件已办理关闭或豁免。",
            "VERSION_CONFLICT",
        )
        check = next((c for c in material["checks"] if c["key"] == payload.condition_key), None)
        check_state = check["state"] if check else "UNKNOWN"
        redline = (
            False
            if payload.condition_key.startswith("follow_up:")
            else conditions.is_redline(s, project, body, held)
        )
        require(
            check and payload.action in conditions.resolution_actions(s, project, body, check),
            "关闭须已满足条件或已取消跟进任务，豁免仅限可豁免的非红线条件；请补齐依据或提交新的阶段决定。",
            "VALIDATION_FAILED", 422,
        )
        review["condition_resolution"] = {
            "condition_key": payload.condition_key,
            "check_key": (
                held["check_key"]
                if payload.condition_key.startswith("condition:")
                else payload.condition_key
            ),
            "label": held.get("label") or held.get("title"),
            "source_stage_id": held.get("source_stage_id"),
            "stage_id": stage["id"],
            "stage_name": stage["name"],
            "action": payload.action,
            "redline": redline,
            "satisfied": check_state in {"READY", "READY_WITH_CONDITIONS"},
            "previous_state": check_state,
            "checked": conditions.check_basis(check),
            "reason": payload.reason,
        }
    elif isinstance(payload, BaselinePayload):
        review.update(_baseline_review(s, ctx, product, project, link, body, payload.plan))
    elif isinstance(payload, MilestonePayload):
        stage = next((v for v in body["stages"] if v["id"] == str(payload.stage_id)), None)
        task = s.scalar(
            select(ProjectTask).where(
                ProjectTask.project_id == project.id,
                ProjectTask.plan_id == project.current_plan_id,
                ProjectTask.key == payload.task_key,
            )
        )
        require(stage and task, "请选择本项目实际阶段和当前计划任务。", "SOURCE_UNAVAILABLE")
        if project.framework_id:
            current_template = _framework_template(s, project)
            fixed = next(
                (
                    entry
                    for entry in (current_template or {}).get("stages", ())
                    if entry["key"] == stage["key"]
                ),
                None,
            )
            require(
                fixed and fixed["task_key"] == task.key,
                "里程碑须对应当前计划已通过检查的阶段成果链。",
                "MISSING_REQUIRED_EVIDENCE",
            )
        require(
            body["stages"].index(stage) >= body["position"],
            "已通过阶段的里程碑保持原记录。",
            "VERSION_CONFLICT",
        )
        review.update(
            stage_id=stage["id"], stage_name=stage["name"], task_key=task.key, task_title=task.title
        )
    elif isinstance(payload, ReviewPayload):
        require(
            body["position"] < len(body["stages"])
            and body["stages"][body["position"]]["id"] == str(payload.stage_id),
            "请选择当前阶段。",
            "VERSION_CONFLICT",
        )
        reference = (
            payload.release_package.model_dump(mode="json") if payload.release_package else None
        )
        if reference:
            release_evidence(s, ctx, product.id, project.id, reference)
        bindings = {
            item.key: [
                {**ref.model_dump(mode="json"), **({"kind": "pilot_result"}
                                                  if item.pilot_results else {})}
                for ref in item.projections or item.pilot_results
            ]
            for item in payload.metric_bindings
        }
        if previous_binding:
            require(
                reference or not (material.get("release") or {}).get("configuration_recheck"),
                "已换版的发布依据须重新绑定。",
                "RECHECK_REQUIRED",
            )
            missing = [
                m
                for m in material.get("review_metrics", ())
                if m.get("applicability") == "needs_recheck" and m["key"] not in bindings
            ]
            require(not missing, "已换版的指标证据须重新绑定。", "RECHECK_REQUIRED")
        material = gate(s, ctx, product.id, project, body, reference=reference,
                        metric_bindings=bindings, strict_metrics=True)
        if bindings:
            for metric in material["review_metrics"]:
                for ref in bindings.get(metric["key"], ()):
                    ref["configuration"] = metric["configuration"]
            review["metric_bindings"] = bindings
        review.update(
            stage_id=str(payload.stage_id),
            stage_name=body["stages"][body["position"]]["name"],
            release_package=reference,
            gate=material,
        )
    elif isinstance(payload, DecidePayload):
        submitted = body["review"]
        require(
            submitted
            and submitted["id"] == str(payload.review.id)
            and submitted["revision"] == payload.review.revision,
            "评审材料已改变，请重新提交。",
            "VERSION_CONFLICT",
        )
        stage = body["stages"][body["position"]]
        binding = body["bindings"].get(stage["id"], {})
        material = gate(s, ctx, product.id, project, body, reference=binding.get("release_package"))
        current_digest = conditions.gate_digest(material)
        if submitted["gate_digest"] != current_digest:
            # P251 第 5 项: the decider has seen what changed and decides on the current basis.
            require(
                payload.basis_digest == current_digest,
                "评审依据已变化，请在决定页看过差异后按当前依据决定。",
                "SOURCE_STALE",
            )
            review["basis_refixed"] = {
                "from_digest": submitted["gate_digest"],
                "to_digest": current_digest,
                "changes": conditions.basis_changes(_submitted_gate(rows, submitted), material),
            }
        next_position = body["position"] + 1
        next_stage = body["stages"][next_position] if next_position < len(body["stages"]) else None
        carried = []
        if payload.outcome == "approved":
            require(
                not any(check["key"] == "configuration_recheck" for check in material["checks"]),
                "阶段证据的配置已变化，请重新提交复核后的评审。",
                "RECHECK_REQUIRED",
            )
            if payload.plan:
                require(
                    "baseline" in stage["rules"],
                    "只有计划阶段的决定同时批准基线；阶段内重排请单独批准基线。",
                    "VALIDATION_FAILED",
                    422,
                )
                review["baseline"] = _baseline_review(
                    s, ctx, product, project, link, body, payload.plan
                )
            # P251 第 4 项: the gate result is shown and recorded, not a lock; what is
            # not ready is carried, item by item, into the next stage.
            carried = conditions.fixed(
                s,
                ctx,
                project,
                body,
                material,
                payload,
                stage,
                next_stage,
                baseline_included=bool(payload.plan),
                rows=rows,
            )
        items = follow_ups.fixed(s, ctx, product.id, project, payload.follow_ups, next_stage)
        review.update(
            stage_id=stage["id"],
            stage_name=stage["name"],
            outcome=payload.outcome,
            gate=material,
            submitted_review=submitted,
            **({"follow_ups": items} if items else {}),
            **({"conditions": carried} if carried else {}),
            **(
                {"risk_basis_digest": current_digest}
                if any((sig := c.get("risk_acceptance", {}).get("cosignature"))
                       and "check_digest" not in sig for c in carried)
                else {}
            ),
        )
    reads = {str(r.artifact_id): r.expected_revision for r in command.source_read_set}
    for r in material["required_source_read_set"]:
        require(
            reads.get(r["artifact_id"]) == r["expected_revision"],
            "须固定阶段依据的完整来源版本。",
            "MISSING_REQUIRED_EVIDENCE",
        )
        source_for(s, ctx, product.id, UUID(r["artifact_id"]), r["expected_revision"])
    return Validated(project, rows, body, review)


def confirmation_subject(s, ctx, command, product, payload):
    return "product", product


def semantic(payload):
    value = payload.model_dump(mode="json", exclude={"confirmation_token", "approval_token"})
    if isinstance(payload, DecidePayload) and not payload.follow_ups:
        value.pop("follow_ups")
    return value


def preview_view(s, ctx, command, product, payload):
    return validate(s, ctx, command, product, payload).review


def apply_validated(s, ctx, command, product, payload, value):
    require(
        value.confirmation_id is not None
        or (ctx.agent_run_id is not None and isinstance(payload, (AdoptPayload, MilestonePayload))),
        "须消费本次固定材料的确认。",
        "CONFIRMATION_REQUIRED",
    )
    body, review = deepcopy(value.body), value.review
    identity, receipt_id = uuid4(), uuid4()
    revision = payload.expected_governance_revision + 1
    if isinstance(payload, AdoptPayload):
        body["template"] = {
            key: review["template"][key]
            for key in ("id", "name", "framework", "plan_id")
            if key in review["template"]
        }
        body["stages"] = [{**stage, "id": str(uuid4())} for stage in review["template"]["stages"]]
        body["bindings"].update(
            {
                stage["id"]: {"task_key": stage["task_key"]}
                for stage in body["stages"]
                if "task_key" in stage
            }
        )
    elif isinstance(payload, OutcomeBindPayload):
        body["bindings"].setdefault(str(payload.stage_id), {}).setdefault("outcomes", {})[
            payload.outcome_key
        ] = {
            "evidence": review["evidence"],
            "actor_id": str(ctx.actor_id),
            "receipt_id": str(receipt_id),
        }
    elif isinstance(payload, RiskCosignPayload):
        # A peer signs the fixed review item. Only the owner can change project state.
        body = state(value.rows)
    elif isinstance(payload, WaivePayload):
        body.setdefault("waivers", {})[payload.outcome_key] = {
            **review["waiver"],
            "actor_id": str(ctx.requester_id),
            "at": now().isoformat(),
            "receipt_id": str(receipt_id),
        }
        body["review"] = None
    elif isinstance(payload, ConditionResolvePayload):
        held = conditions._carried(body, payload.condition_key)
        held["resolution"] = {
            "action": payload.action,
            "reason": payload.reason,
            "actor_id": str(ctx.requester_id),
            "at": now().isoformat(),
            "receipt_id": str(receipt_id),
        }
        body["review"] = None
    elif isinstance(payload, BaselinePayload):
        body["baseline"] = _baseline_body(review, identity, revision, ctx)
    elif isinstance(payload, MilestonePayload):
        body["bindings"].setdefault(str(payload.stage_id), {})["task_key"] = payload.task_key
        body["review"] = None
    elif isinstance(payload, ReviewPayload):
        body["bindings"].setdefault(str(payload.stage_id), {})["release_package"] = review[
            "release_package"
        ]
        binding = body["bindings"][str(payload.stage_id)]
        binding.pop("metric_bindings", None)
        if review.get("metric_bindings"):
            binding["metric_bindings"] = review["metric_bindings"]
        body["review"] = {
            "id": str(identity),
            "revision": revision,
            "stage_id": str(payload.stage_id),
            "gate_digest": conditions.gate_digest(review["gate"]),
            "submitted_at": now().isoformat(),
        }
    elif isinstance(payload, DecidePayload):
        if payload.outcome == "approved":
            body["position"] += 1
            body.pop("framework_review", None)
            if review.get("follow_ups"):
                body.setdefault("follow_ups", []).extend(review["follow_ups"])
            if review.get("baseline"):
                body["baseline"] = _baseline_body(
                    review["baseline"], identity, revision, ctx, stage_decision=True
                )
            conditions.apply(body, review.get("conditions", ()), ctx.requester_id, receipt_id)
        body["review"] = None
    row = GovernanceEvent(
        id=identity,
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=value.project.id,
        owner_id=value.project.owner_id,
        actor_id=ctx.actor_id,
        visibility=value.project.visibility,
        revision=revision,
        previous_id=value.rows[-1].id if value.rows else None,
        operation=command.operation,
        body=body,
        review=review,
        command_id=command.command_id,
        receipt_id=receipt_id,
        confirmation_id=value.confirmation_id,
    )
    row.prepared_receipt_id = receipt_id
    if "on_behalf_of" in review:
        row.action_result = {"on_behalf_of": review["on_behalf_of"], "reason": review["reason"]}
    if isinstance(payload, AdoptPayload):
        from pdos_next.domain.projects.npi.origins import attach

        attach(s, ctx, row)
    if ctx.agent_run_id:
        row.action_result = {
            "project_id": str(value.project.id),
            "governance_revision": revision,
            "stages": [{key: stage[key] for key in ("id", "key")} for stage in body["stages"]],
        }
    return row, "project_governance", row.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    if command.operation != "work.stage.decide" or payload.outcome != "approved":
        return
    from pdos_next.domain.projects.npi.execution import unlock_stage_tasks

    unlock_stage_tasks(
        s,
        ctx,
        command,
        product,
        subject.project_id,
        stage_position=subject.body["position"],
        confirmed=subject.confirmation_id is not None,
    )
    from pdos_next.domain.my_work.notifications import service as notifications

    for item in subject.review.get("conditions", ()):
        notifications.emit(
            s,
            ctx,
            UUID(item["owner_id"]),
            "assigned",
            "stage.condition.assigned",
            project_id=subject.project_id,
            kind="project",
            subject_id=subject.project_id,
            latest={
                "title": item["label"],
                "due_date": item["due_date"],
                "receipt_id": str(receipt.id),
                "check_key": item["check_key"],
            },
        )
