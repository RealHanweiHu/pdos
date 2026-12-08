"""Continue a confirmed generated plan through the ordinary work commands."""

from uuid import UUID, uuid5

from sqlalchemy import select, text

from pdos_next.core.contracts import Command
from pdos_next.core.models import Grant, Principal, now
from pdos_next.core.service import execute, preview_command
from pdos_next.domain.categories.preproject.access import member
from pdos_next.domain.projects.governance.service import events, state
from pdos_next.domain.projects.models import PlanProposal, PlanRevision, Project, ProjectTask
from pdos_next.domain.projects.team.models import ProjectMember
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.domain.projects.work.rules import require


def recipient(s, ctx, project, identity):
    person = s.get(Principal, identity)
    grant = member(s, ctx, identity)
    team_member = s.scalar(
        select(ProjectMember).where(
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.project_id == project.id,
            ProjectMember.principal_id == identity,
            ProjectMember.left_at.is_(None),
        )
    )
    require(
        person and person.active and grant.can_write and team_member,
        "成果接收人须为具有当前品类写入权限的在项目成员。",
        "FORBIDDEN_SCOPE",
        403,
    )
    return {"id": str(person.id), "name": person.name}


def activate(s, ctx, parent, product, plan, proposal, *, adoption=None, new_plan=False):
    # These controlled child commands only write work and stage facts. Reuse the
    # sealed definition body within this batch, while each child still checks
    # current authority and source eligibility through its ordinary command.
    key = "npi_activation_definitions"
    previous = s.info.get(key)
    s.info[key] = {
        "transaction": s.get_transaction(),
        "scope": (ctx.tenant_id, ctx.actor_id, ctx.requester_id, product.id),
        "plan_id": str(plan.id),
        "views": {},
        "adoption": adoption,
        "new_plan": new_plan,
    }
    try:
        s.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"project-role-catalog:{ctx.tenant_id}"},
        )
        return _activate(s, ctx, parent, product, plan, proposal)
    finally:
        if previous is None:
            s.info.pop(key, None)
        else:
            s.info[key] = previous


def _valid_recipient_id(s, ctx, project, raw_id) -> str | None:
    if not raw_id:
        return None
    identity = UUID(str(raw_id))
    person = s.get(Principal, identity)
    if not person or not person.active or person.kind != "human":
        return None
    can_write = s.scalar(
        select(Grant.can_write).where(
            Grant.tenant_id == ctx.tenant_id,
            Grant.category_id == ctx.category_id,
            Grant.principal_id == identity,
            Grant.expires_at.is_(None) | (Grant.expires_at > now()),
        )
    )
    team_member = s.scalar(
        select(ProjectMember.id).where(
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.project_id == project.id,
            ProjectMember.principal_id == identity,
            ProjectMember.left_at.is_(None),
        )
    )
    return str(identity) if can_write and team_member else None


def _allowed_stages(checked: dict, stage_position: int) -> set[str] | None:
    if checked.get("activation_mode", "all") != "stage_gated":
        return None
    stages = checked.get("stages") or ()
    if not stages:
        return None
    cutoff = min(max(stage_position, 0), len(stages) - 1)
    return {item["key"] for item in stages[: cutoff + 1]}


def _task_primary_stage(task, checked: dict) -> str:
    explicit = task.forecast.get("primary_stage")
    if explicit:
        return explicit
    stage_keys = set(task.forecast.get("stage_keys") or ())
    for item in checked.get("stages") or ():
        if item["key"] in stage_keys:
            return item["key"]
    return checked["stages"][0]["key"]


def _schedule(task, checked, task_of_key):
    """P258 / D858 step 2c: the plan item's place in the plan, as the task's own schedule."""
    forecast = task.forecast
    value = {
        "discipline": forecast.get("discipline"),
        "depends_on": [
            str(task_of_key[key]) for key in forecast.get("depends_on", ()) if key in task_of_key
        ],
        "duration_min_minutes": forecast.get("duration_min_minutes"),
        "duration_max_minutes": forecast.get("duration_max_minutes"),
        "estimate_source": forecast.get("estimate_source"),
        "not_before": forecast.get("not_before"),
        "stage_key": _task_primary_stage(task, checked) if checked.get("stages") else None,
        "role": forecast.get("role"),
    }
    return {key: item for key, item in value.items() if item not in (None, [], "")}


def _instantiate_eligible_tasks(
    s, ctx, parent, product, project, plan, proposal, *, stage_position: int, live_roles: bool
):
    from .planning import assignments as live_assignments

    checked = proposal.input_snapshot["npi"]["checked"]
    outcomes = {item["key"]: item for item in checked["outcomes"]}
    people = live_assignments(s, ctx, project) if live_roles else None
    tasks = s.scalars(
        select(ProjectTask)
        .where(
            ProjectTask.tenant_id == ctx.tenant_id,
            ProjectTask.project_id == project.id,
            ProjectTask.plan_id == plan.id,
        )
        .order_by(ProjectTask.key)
    ).all()
    task_of_key = dict(
        s.execute(
            select(
                WorkTaskVersion.source_basis["npi_plan_task"]["key"].as_string(),
                WorkTaskVersion.task_id,
            ).where(
                WorkTaskVersion.tenant_id == ctx.tenant_id,
                WorkTaskVersion.project_id == project.id,
                WorkTaskVersion.revision == 1,
                WorkTaskVersion.source_basis["npi_plan_task"]["plan_id"].as_string()
                == str(plan.id),
                WorkTaskVersion.source_basis.has_key("npi_plan_task"),
            )
        ).all()
    )
    existing = set(task_of_key)
    active_current = (
        select(WorkTaskCurrent.version_id)
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id == project.id,
            WorkTaskCurrent.state != "cancelled",
        )
        .cte("active_work_current")
        .prefix_with("MATERIALIZED")
    )
    active = s.scalars(
        select(WorkTaskVersion)
        .join(
            active_current,
            active_current.c.version_id == WorkTaskVersion.id,
        )
        .where(
            WorkTaskVersion.tenant_id == ctx.tenant_id,
            WorkTaskVersion.project_id == project.id,
            WorkTaskVersion.state != "cancelled",
        )
    )
    for row in active:
        bases = [
            row.source_basis,
            *(item["source_basis"] for item in row.source_basis.get("merge_sources", ())),
        ]
        for basis in bases:
            if basis.get("npi_plan_task"):
                existing.add(basis["npi_plan_task"]["key"])
                task_of_key.setdefault(basis["npi_plan_task"]["key"], row.task_id)
    # P258 / D858 step 2c: every plan item becomes a task when the plan is adopted, each with
    # its own schedule; a later stage's task waits for its gate to start (rules.stage_gate),
    # instead of being created only after the gate. Predecessors come first, so their task
    # ids exist when a successor's schedule names them.
    pending = {task.key: task for task in tasks if task.key not in existing}
    eligible = []
    while pending:
        ready = sorted(
            key
            for key, task in pending.items()
            if all(pred not in pending for pred in task.forecast.get("depends_on", ()))
        ) or sorted(pending)
        eligible.extend(pending.pop(key) for key in ready)
    batch = s.info["npi_activation_definitions"]
    from pdos_next.agent.domain_bindings.intake_candidates import _event_id as intake_event_id
    from pdos_next.agent.session.models import AgentEvent
    from pdos_next.core.models import RequestKey
    from pdos_next.core.request_proof import request_proof

    batch["uncreated_tasks"] = {task.id for task in eligible}
    batch["project"] = project
    batch["project_epoch"] = request_proof(s).project_epoch
    batch["plan"] = plan
    batch["proposal"] = proposal
    batch["plan_tasks"] = {task.id: task for task in tasks}
    batch["created_tasks"] = {}
    batch["fact_atom_verified"] = False
    batch["followed_by_actor"] = set()
    batch["seen_intents"] = set()

    planned_ids = [
        uuid5(parent.command_id, f"{prefix}:{task.key}")
        for task in eligible
        for prefix in ("execution", "assignment")
    ]
    if planned_ids:
        planned_keys = [str(cid) for cid in planned_ids]
        existing_keys = set(
            s.scalars(
                select(RequestKey.key).where(
                    RequestKey.tenant_id == ctx.tenant_id,
                    RequestKey.actor_id == ctx.actor_id,
                    RequestKey.key.in_(planned_keys),
                )
            )
        )
        batch["absent_request_keys"] = set(planned_keys) - existing_keys
        intake_ids = [intake_event_id(cid) for cid in planned_ids]
        candidate_events = set(
            s.scalars(
                select(AgentEvent.id).where(
                    AgentEvent.tenant_id == ctx.tenant_id,
                    AgentEvent.id.in_(intake_ids),
                )
            )
        )
        followup_ids = set(
            s.scalars(
                select(AgentEvent.body["command"]["command_id"].astext).where(
                    AgentEvent.tenant_id == ctx.tenant_id,
                    AgentEvent.body["type"].astext == "domain_candidate",
                    AgentEvent.body["command"]["command_id"].astext.in_(planned_keys),
                )
            )
        )
        batch["non_candidate_commands"] = {
            cid
            for cid in planned_ids
            if intake_event_id(cid) not in candidate_events and str(cid) not in followup_ids
        }
    else:
        batch["absent_request_keys"] = set()
        batch["non_candidate_commands"] = set()
    raw_recipient = proposal.input_snapshot.get("execution_recipient_id")
    recipient_id = (
        _valid_recipient_id(s, ctx, project, raw_recipient) if live_roles else raw_recipient
    )
    assignments = []
    for task in eligible:
        mapped = [
            {
                "key": key,
                "text": outcomes[key]["name"],
                "required": True,
            }
            for key in task.forecast["outcome_keys"]
        ]
        if not mapped:
            mapped = [
                {"key": "deliverable", "text": task.forecast["deliverable"], "required": True}
            ]
        identity = uuid5(parent.command_id, "execution:" + task.key)
        created = execute(
            s,
            ctx,
            Command(
                command_id=identity,
                idempotency_key=str(identity),
                operation="work.task.create",
                category_id=ctx.category_id,
                product_id=product.id,
                expected_revision=product.revision,
                source_read_set=[],
                payload={
                    "project_id": str(project.id),
                    "plan_task": {"id": str(task.id), "revision": plan.revision},
                    "title": task.title,
                    "goal": task.forecast["deliverable"],
                    "outcomes": mapped,
                    "reason": proposal.reason,
                    "sources": [],
                    # P258 / D858: the task carries the plan's finish as its own due date.
                    **(
                        {"due_at": task.forecast["latest_finish"]}
                        if task.forecast.get("latest_finish")
                        else {}
                    ),
                    "schedule": _schedule(task, checked, task_of_key),
                },
            ),
        )
        task_of_key[task.key] = UUID(created["result"]["task_id"])
        role_key = task.forecast.get("role")
        if people is not None:
            candidates = people.get(role_key, ()) if role_key else ()
            assignee_id = candidates[0] if len(candidates) == 1 else None
        else:
            assignee_id = checked["assignments"].get(task.key)
        if assignee_id and recipient_id:
            identity = uuid5(parent.command_id, "assignment:" + task.key)
            assignment = Command(
                command_id=identity,
                idempotency_key=str(identity),
                operation="work.task.assign",
                category_id=ctx.category_id,
                product_id=product.id,
                expected_revision=product.revision,
                source_read_set=[],
                payload={
                    "project_id": str(project.id),
                    "sources": [],
                    "reason": proposal.reason,
                    "task": {"id": created["result"]["task_id"], "revision": 1},
                    "assignee_id": assignee_id,
                    "recipient_id": recipient_id,
                },
            )
            assignments.append(assignment)

    if assignments:
        # Each deferred creation atom checks its own exact Current. Check the
        # entire creation set before any assignment advances a Current to v2.
        s.flush()
        s.execute(text("SET CONSTRAINTS work_fact_atom IMMEDIATE"))
        s.execute(text("SET CONSTRAINTS work_fact_atom DEFERRED"))
        batch["fact_atom_verified"] = True
        for assignment in assignments:
            batch["assignment_id"] = assignment.command_id
            prepared = preview_command(s, ctx, assignment)
            execute(s, ctx, Command.model_validate(prepared["command"]))
        del batch["assignment_id"]


def _activate(s, ctx, parent, product, plan, proposal):
    require(
        ctx.agent_run_id is None and plan.confirmation_id is not None,
        "计划接续须固定负责人的一次确认。",
        "CONFIRMATION_REQUIRED",
    )
    project = s.get(Project, plan.project_id)
    rows = events(s, ctx, project.id)
    gov_state = state(rows)
    _instantiate_eligible_tasks(
        s,
        ctx,
        parent,
        product,
        project,
        plan,
        proposal,
        stage_position=gov_state["position"],
        live_roles=False,
    )
    if gov_state["stages"]:
        return
    identity = uuid5(parent.command_id, "stage-adoption")
    adopt = Command(
        command_id=identity,
        idempotency_key=str(identity),
        operation="work.stage.adopt",
        category_id=ctx.category_id,
        product_id=product.id,
        expected_revision=product.revision,
        source_read_set=parent.source_read_set,
        payload={
            "project_id": str(project.id),
            "expected_project_revision": project.revision,
            "expected_governance_revision": rows[-1].revision if rows else 0,
            "template": "framework",
            "reason": proposal.reason,
        },
    )
    prepared = preview_command(s, ctx, adopt)
    execute(s, ctx, Command.model_validate(prepared["command"]))


def unlock_stage_tasks(
    s, ctx, parent, product, project_id, *, stage_position: int, confirmed: bool
):
    """Deterministically instantiate & assign next-stage tasks upon T2 gate approval (P153)."""
    project = s.get(Project, project_id)
    if project is None or project.current_plan_id is None:
        return
    plan = s.get(PlanRevision, project.current_plan_id)
    proposal = s.get(PlanProposal, plan.proposal_id) if plan else None
    if not proposal or not proposal.input_snapshot.get("activate_work"):
        return
    checked = (proposal.input_snapshot.get("npi") or {}).get("checked")
    if not checked or checked.get("activation_mode") != "stage_gated":
        return
    require(
        ctx.agent_run_id is None and confirmed,
        "阶段解锁执行任务须基于负责人具名门禁决定。",
        "CONFIRMATION_REQUIRED",
    )
    key = "npi_activation_definitions"
    previous = s.info.get(key)
    s.info[key] = {
        "transaction": s.get_transaction(),
        "scope": (ctx.tenant_id, ctx.actor_id, ctx.requester_id, product.id),
        "plan_id": str(plan.id),
        "views": {},
        "adoption": None,
    }
    try:
        s.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"project-role-catalog:{ctx.tenant_id}"},
        )
        _instantiate_eligible_tasks(
            s,
            ctx,
            parent,
            product,
            project,
            plan,
            proposal,
            stage_position=stage_position,
            live_roles=True,
        )
    finally:
        if previous is None:
            s.info.pop(key, None)
        else:
            s.info[key] = previous


def stage_closed(s, ctx, project, stage_key):
    """P258 / D858 step 2c: the stage a task belongs to has not been reached yet.

    Only a stage-gated plan holds tasks back; its later stages open when their gate passes."""
    if not stage_key or project.current_plan_id is None:
        return False
    plan = s.get(PlanRevision, project.current_plan_id)
    proposal = s.get(PlanProposal, plan.proposal_id) if plan else None
    checked = ((proposal.input_snapshot if proposal else {}).get("npi") or {}).get("checked")
    if not checked:
        return False
    allowed = _allowed_stages(checked, state(events(s, ctx, project.id))["position"])
    return allowed is not None and stage_key not in allowed
