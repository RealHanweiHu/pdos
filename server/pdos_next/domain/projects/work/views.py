"""Current project work and fixed historical facts, without historical source bodies."""

from uuid import UUID

from sqlalchemy import func, select

from pdos_next.core.models import Grant, Principal, Receipt, now
from pdos_next.core.service import require_access

from . import owner
from .constants import DIRECT_ACTIONS
from .models import (
    ProjectStatusUpdate,
    ProjectStatusWithdrawal,
    WorkTaskCurrent,
    WorkTaskVersion,
)
from .schemas import TaskSnapshot

_STARTED = frozenset({"accepted", "in_progress"})


def _owner_change(project, history, assignee_id):
    """Latest step when it is the owner's direct change of someone's started task."""
    if len(history) < 2 or assignee_id is None:
        return None
    latest, prior = history[-1], history[-2]
    action = getattr(latest, "change_action", None)
    if (
        latest.action != "revise"
        or action not in DIRECT_ACTIONS
        or latest.actor_id != project.owner_id
        or prior.state not in _STARTED
        or assignee_id == project.owner_id
    ):
        return None
    return {"revision": latest.revision, "action": action, "at": latest.created_at.isoformat()}


def _time(value):
    return (
        None
        if value is None
        else {
            "at": value.actual_at.isoformat(),
            "original_timezone": value.original_timezone,
            "calendar_id": str(value.calendar_id) if value.calendar_id else None,
            "actor_id": str(value.actor_id),
            "recorded_at": value.recorded_at.isoformat(),
        }
    )


def project_view(project):
    return {
        "id": str(project.id),
        "revision": project.revision,
        "name": project.name,
        "status": project.status,
        "framework_bound": project.framework_id is not None,
        "owner_id": str(project.owner_id),
        "visibility": project.visibility,
    }


def task_view(row, history):
    snapshot = TaskSnapshot.model_validate(row.body)
    return {
        "id": str(row.task_id),
        "task_id": str(row.task_id),
        "version_id": str(row.id),
        "revision": row.revision,
        "state": row.state,
        "status": row.state,
        "title": snapshot.title,
        "goal": snapshot.goal,
        "outcomes": [value.model_dump(mode="json") for value in snapshot.outcomes],
        "owner_id": str(row.owner_id),
        "assignee_id": str(snapshot.assignee_id) if snapshot.assignee_id else None,
        "recipient_id": str(snapshot.recipient_id) if snapshot.recipient_id else None,
        "plan_task": snapshot.plan_task.model_dump(mode="json") if snapshot.plan_task else None,
        **(
            {
                "checked_plan_source": {
                    key: row.source_basis["npi_plan_task"][key]
                    for key in ("key", "framework", "task")
                }
            }
            if row.source_basis.get("npi_plan_task")
            else {}
        ),
        "npi_template": snapshot.npi_template.model_dump(mode="json")
        if snapshot.npi_template
        else None,
        "g0_open_item": snapshot.g0_open_item.model_dump(mode="json")
        if snapshot.g0_open_item
        else None,
        "cancellation": snapshot.cancellation.model_dump(mode="json")
        if snapshot.cancellation
        else None,
        "merged_from": [ref.model_dump(mode="json") for ref in snapshot.merged_from],
        "merged_outcome_links": [
            link.model_dump(mode="json") for link in snapshot.merged_outcome_links
        ],
        "sources": row.sources,
        "due_at": snapshot.due_at.isoformat() if snapshot.due_at else None,
        "schedule": snapshot.schedule.model_dump(mode="json") if snapshot.schedule else None,
        "actual_start": _time(snapshot.actual_start),
        "submission": None
        if snapshot.submission is None
        else {
            **_time(snapshot.submission.time),
            "results": [value.model_dump(mode="json") for value in snapshot.submission.results],
        },
        "review": None
        if snapshot.review is None
        else {
            **_time(snapshot.review.time),
            "decision": snapshot.review.decision,
            "checks": [value.model_dump(mode="json") for value in snapshot.review.checks],
            **(
                {"on_behalf_of": str(snapshot.review.on_behalf_of)}
                if snapshot.review.on_behalf_of
                else {}
            ),
        },
        "history": [
            {
                "id": str(value.id),
                "revision": value.revision,
                "action": value.action,
                "state": value.state,
                "actor_id": str(value.actor_id),
                "created_at": value.created_at.isoformat(),
                "receipt_id": str(value.receipt_id),
                "reason": (
                    value.reason
                    if hasattr(value, "reason")
                    else (
                        ((value.command or {}).get("envelope") or {}).get("payload")
                        or (value.command or {}).get("payload")
                        or {}
                    ).get("reason")
                    or ""
                ),
            }
            for value in history
        ],
    }


def update_view(row):
    return {
        "id": str(row.id),
        "revision": row.revision,
        "actor_id": str(row.actor_id),
        "fact_summary": row.fact_summary,
        "next_steps": row.next_steps,
        "task_refs": row.task_refs,
        "sources": row.sources,
        "created_at": row.created_at.isoformat(),
        "receipt_id": str(row.receipt_id),
    }


def _assignment_roles(s, ctx, project_id, members, tasks):
    """Who may take which plan task, so the page offers only people the server accepts.

    Each member gets `team_roles`: the roles held in this project, or None when the
    person is not on the team. The result maps a task to its responsible role.
    """
    from pdos_next.domain.projects.models import ProjectTask
    from pdos_next.domain.projects.team import roles as role_catalog
    from pdos_next.domain.projects.team.models import MemberRole, ProjectMember

    held = {}
    for person, role in s.execute(
        select(ProjectMember.principal_id, MemberRole.role_key)
        .outerjoin(
            MemberRole,
            (MemberRole.tenant_id == ProjectMember.tenant_id)
            & (MemberRole.member_id == ProjectMember.id),
        )
        .where(
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.project_id == project_id,
            ProjectMember.left_at.is_(None),
        )
    ):
        held.setdefault(str(person), set()).update({role} if role else ())
    for member in members:
        member["team_roles"] = sorted(held[member["id"]]) if member["id"] in held else None
    planned = {task["plan_task"]["id"]: task["id"] for task in tasks if task["plan_task"]}
    if not planned:
        return {}
    names = role_catalog.names(s, ctx.tenant_id)
    return {
        planned[str(identity)]: {"key": role, "name": names.get(role, role)}
        for identity, role in s.execute(
            select(ProjectTask.id, ProjectTask.forecast["role"].astext).where(
                ProjectTask.tenant_id == ctx.tenant_id,
                ProjectTask.id.in_([UUID(value) for value in planned]),
            )
        )
        if role
    }


def _blocked(s, ctx, pid, project_id, rows):
    """P253 step 2: tasks held up by an open blocking external wait.

    A wait is pinned to a step of the project plan (its milestone); every task carried out for
    that step, in any plan revision, shows as blocked while the wait is open and blocking.
    Read only, derived each time: no task fact changes when a wait opens or closes.
    """
    from pdos_next.domain.projects.external_wait.models import (
        ExternalWaitCurrent,
        ExternalWaitVersion,
    )
    from pdos_next.domain.projects.models import ProjectTask

    waits = s.execute(
        select(ExternalWaitVersion.wait_id, ExternalWaitVersion.body)
        .join(
            ExternalWaitCurrent,
            (ExternalWaitCurrent.tenant_id == ExternalWaitVersion.tenant_id)
            & (ExternalWaitCurrent.version_id == ExternalWaitVersion.id),
        )
        .where(
            ExternalWaitCurrent.tenant_id == ctx.tenant_id,
            ExternalWaitCurrent.product_id == pid,
            ExternalWaitCurrent.project_id == project_id,
            ExternalWaitCurrent.state == "open",
        )
    ).all()
    pinned, linked = pinned_waits(waits)
    if not pinned and not linked:
        return {}
    keys = (
        dict(
            s.execute(
                select(ProjectTask.id, ProjectTask.key).where(
                    ProjectTask.tenant_id == ctx.tenant_id,
                    ProjectTask.project_id == project_id,
                    ProjectTask.id.in_([UUID(value) for value in pinned]),
                )
            ).all()
        )
        if pinned
        else {}
    )
    return match_blocked(pinned, {str(k): v for k, v in keys.items()}, rows, linked)


def pinned_waits(waits):
    """Open blocking waits: by the plan step (milestone id) and by the task they name."""
    pinned, linked = {}, {}
    for wait_id, body in waits:
        body = body or {}
        if not body.get("blocking"):
            continue
        found = {"wait_id": str(wait_id), "title": body.get("title")}
        milestone = body.get("milestone") or {}
        if milestone.get("id"):
            pinned.setdefault(str(milestone["id"]), found)
        task = body.get("task") or {}
        if task.get("id"):
            linked.setdefault(str(task["id"]), found)
    return pinned, linked


def match_blocked(pinned, plan_keys, rows, linked=None):
    """Open tasks a blocking wait names, or that carry out a pinned plan step (by id or key)."""
    linked = linked or {}
    by_key = {
        plan_keys[identity]: wait for identity, wait in pinned.items() if identity in plan_keys
    }
    blocked = {}
    for row in rows:
        if row is None or row.state in {"submitted", "completed", "cancelled"}:
            continue
        plan_task = (row.body or {}).get("plan_task") or {}
        key = ((row.source_basis or {}).get("npi_plan_task") or {}).get("key")
        found = (
            linked.get(str(row.task_id))
            or pinned.get(str(plan_task.get("id")))
            or (by_key.get(key) if key else None)
        )
        if found:
            blocked[str(row.task_id)] = found
    return blocked


def workspace(s, ctx, pid, project_id):
    from .g0_sources import workspace_items

    product = require_access(s, ctx, pid)
    project = owner.project(s, ctx, pid, project_id)
    scope = (
        WorkTaskVersion.tenant_id == ctx.tenant_id,
        WorkTaskVersion.product_id == pid,
        WorkTaskVersion.project_id == project_id,
    )
    pointers = list(
        s.scalars(
            select(WorkTaskCurrent)
            .where(
                WorkTaskCurrent.tenant_id == ctx.tenant_id,
                WorkTaskCurrent.product_id == pid,
                WorkTaskCurrent.project_id == project_id,
            )
            .order_by(WorkTaskCurrent.created_at, WorkTaskCurrent.id)
        )
    )
    times = s.scalar(select(func.work_execution_times(ctx.tenant_id, project_id)))
    current_version_ids = [pointer.version_id for pointer in pointers]
    version_by_id = (
        {
            row.id: row
            for row in s.scalars(
                select(WorkTaskVersion).where(
                    *scope, WorkTaskVersion.id.in_(current_version_ids)
                )
            )
        }
        if current_version_ids
        else {}
    )
    # History rows only need summary metadata + reason; skip large body/sources/command JSONB.
    history_rows = (
        s.execute(
            select(
                WorkTaskVersion.id,
                WorkTaskVersion.task_id,
                WorkTaskVersion.revision,
                WorkTaskVersion.action,
                WorkTaskVersion.state,
                WorkTaskVersion.actor_id,
                WorkTaskVersion.created_at,
                WorkTaskVersion.receipt_id,
                func.coalesce(
                    WorkTaskVersion.command["envelope"]["payload"]["reason"].astext,
                    WorkTaskVersion.command["payload"]["reason"].astext,
                    "",
                ).label("reason"),
                WorkTaskVersion.command["envelope"]["payload"]["action"].astext.label(
                    "change_action"
                ),
            )
            .where(*scope)
            .order_by(WorkTaskVersion.task_id, WorkTaskVersion.revision)
        ).all()
        if pointers
        else []
    )
    history_by_task: dict[UUID, list] = {}
    for row in history_rows:
        history_by_task.setdefault(row.task_id, []).append(row)

    current_rows = [version_by_id.get(pointer.version_id) for pointer in pointers]
    # P258 / D858 step 2b: dates come from the tasks themselves (own schedule, else the plan
    # item an older task was created from), computed by the deterministic engine on read.
    from .forecast import project_forecast

    task_forecast = project_forecast(s, ctx, project, [row for row in current_rows if row])
    for key, value in task_forecast["tasks"].items():
        basis = dict(times.get(str(key)) or {})
        basis.update(
            planned_start=value["planned_start"],
            planned_finish=value["planned_finish"],
            forecast_finish=value["forecast"]["finish"]["latest"],
            forecast_at=None,
            forecast_id=None,
            schedule_source=value["source"],
            critical=value["forecast"]["critical"],
        )
        basis.setdefault("baseline_finish", None)
        basis.setdefault("calendar", None)
        times[str(key)] = basis
    update_rows = list(
        s.scalars(
            select(ProjectStatusUpdate)
            .where(
                ProjectStatusUpdate.tenant_id == ctx.tenant_id,
                ProjectStatusUpdate.product_id == pid,
                ProjectStatusUpdate.project_id == project_id,
            )
            .order_by(ProjectStatusUpdate.created_at.desc(), ProjectStatusUpdate.id.desc())
        )
    )
    verified_receipts = owner.retained_batch(
        s, ctx, pid, [*current_rows, *update_rows]
    )
    birth_receipt_ids = {
        history_by_task[row.task_id][0].receipt_id
        for row in current_rows
        if row is not None and history_by_task.get(row.task_id)
    }
    missing_births = birth_receipt_ids - set(verified_receipts)
    if missing_births:
        for rec in s.scalars(
            select(Receipt).where(
                Receipt.tenant_id == ctx.tenant_id,
                Receipt.id.in_(missing_births),
            )
        ):
            verified_receipts[rec.id] = rec

    blocked = _blocked(s, ctx, pid, project_id, current_rows)
    from pdos_next.domain.projects.lifecycle import closed_item_dispositions

    dispositions = closed_item_dispositions(s, ctx, project, "task")
    tasks = []
    for row in current_rows:
        history = history_by_task.get(row.task_id, [])
        birth = verified_receipts.get(history[0].receipt_id) if history else None
        authorship = None
        if birth and birth.agent_run_id:
            authorship = {
                "run_id": str(birth.agent_run_id),
                "origin": birth.result.get("origin", "ai_created"),
                "writer_id": birth.result.get("writer_id", str(birth.actor_id)),
                "confirmed_by": birth.result.get("confirmed_by"),
                "receipt_id": str(birth.id),
            }
        view = task_view(row, history)
        if decision := dispositions.get(view["id"]):
            view["project_close"] = decision
            if decision["action"] == "cancel":
                view.update(
                    state="cancelled",
                    status="cancelled",
                    cancellation={k: decision[k] for k in ("actor_id", "recorded_at", "reason")},
                )
        assignee = UUID(view["assignee_id"]) if view["assignee_id"] else None
        change = _owner_change(project, history, assignee)
        tasks.append(
            {
                **view,
                "time_basis": times.get(str(row.task_id)),
                "blocked": blocked.get(str(row.task_id)),
                **({"owner_change": change} if change else {}),
                **({"authorship": authorship} if authorship else {}),
            }
        )
    by_identity = {task["id"]: task for task in tasks}
    for original in tasks:
        for reference in (original["cancellation"] or {}).get("split_into", ()):
            replacement = by_identity.get(reference["id"])
            if replacement is not None:
                replacement.setdefault("split_from", []).append(
                    {
                        "id": original["id"],
                        "revision": original["revision"],
                    }
                )
    from .status_auto import provenance

    origins = provenance(s, ctx, project.id)
    updates = [
        {**update_view(row), **origins.get(row.id, {})}
        for row in update_rows
        if row.withdrawn_at is None
    ]
    withdrawals = {
        row.status_update_id: row
        for row in s.scalars(
            select(ProjectStatusWithdrawal).where(
                ProjectStatusWithdrawal.tenant_id == ctx.tenant_id,
                ProjectStatusWithdrawal.project_id == project.id,
            )
        )
    }
    withdrawn_updates = [
        {
            **update_view(row),
            **origins.get(row.id, {}),
            "withdrawn_at": row.withdrawn_at.isoformat(),
            "withdrawn_by": str(withdrawals[row.id].actor_id) if row.id in withdrawals else None,
            "withdrawn_reason": withdrawals[row.id].reason if row.id in withdrawals else None,
        }
        for row in update_rows
        if row.withdrawn_at is not None
    ]
    members = [
        {"id": str(person.id), "name": person.name, "can_write": grant.can_write}
        for person, grant in s.execute(
            select(Principal, Grant)
            .join(
                Grant,
                (Grant.tenant_id == Principal.tenant_id) & (Grant.principal_id == Principal.id),
            )
            .where(
                Principal.tenant_id == ctx.tenant_id,
                Principal.kind == "human",
                Principal.active.is_(True),
                Grant.category_id == ctx.category_id,
                (Grant.expires_at.is_(None) | (Grant.expires_at > now())),
            )
            .order_by(Principal.name, Principal.id)
        )
    ]
    task_roles = _assignment_roles(s, ctx, project_id, members, tasks)
    # P258: a G0 risk's state lives in the project issue list (tracking.fold_issues); the
    # native items stay here only as continuation sources for tasks.
    native_items = workspace_items(s, ctx, pid, project_id)
    from pdos_next.domain.projects.team.models import ProjectMember

    from .changes import workspace as change_workspace

    can_publish_status = ctx.requester_id == project.owner_id or (
        s.scalar(
            select(ProjectMember.id).where(
                ProjectMember.tenant_id == ctx.tenant_id,
                ProjectMember.project_id == project.id,
                ProjectMember.principal_id == ctx.requester_id,
                ProjectMember.left_at.is_(None),
            )
        )
        is not None
    )

    return {
        "project": project_view(project),
        "product_revision": product.revision,
        "members": members,
        "task_roles": task_roles,
        "tasks": tasks,
        "g0_open_items": native_items,
        "schedule": {
            key: task_forecast.get(key)
            for key in ("status", "start", "calendar", "plan", "project_finish", "critical_path")
        },
        "updates": updates,
        # P290: kept apart so no reader of "updates" takes a withdrawn report as the latest.
        "withdrawn_updates": withdrawn_updates,
        "change_requests": change_workspace(s, ctx, project),
        "can_publish_status": can_publish_status,
        "as_of": now().isoformat(),
    }
