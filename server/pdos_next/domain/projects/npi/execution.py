"""Continue a confirmed generated plan through the ordinary work commands."""

from uuid import uuid5

from sqlalchemy import select, text

from pdos_next.core.contracts import Command
from pdos_next.core.models import Principal
from pdos_next.core.service import execute, preview_command
from pdos_next.domain.categories.preproject.access import member
from pdos_next.domain.projects.governance.service import events, state
from pdos_next.domain.projects.models import Project, ProjectTask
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


def activate(s, ctx, parent, product, plan, proposal, *, adoption=None):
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


def _activate(s, ctx, parent, product, plan, proposal):
    require(
        ctx.agent_run_id is None and plan.confirmation_id is not None,
        "计划接续须固定负责人的一次确认。",
        "CONFIRMATION_REQUIRED",
    )
    checked = proposal.input_snapshot["npi"]["checked"]
    outcomes = {item["key"]: item for item in checked["outcomes"]}
    project = s.get(Project, plan.project_id)
    tasks = s.scalars(
        select(ProjectTask)
        .where(
            ProjectTask.tenant_id == ctx.tenant_id,
            ProjectTask.project_id == project.id,
            ProjectTask.plan_id == plan.id,
        )
        .order_by(ProjectTask.key)
    ).all()
    existing = set(
        s.scalars(
            select(WorkTaskVersion.source_basis["npi_plan_task"]["key"].as_string()).where(
                WorkTaskVersion.tenant_id == ctx.tenant_id,
                WorkTaskVersion.project_id == project.id,
                WorkTaskVersion.revision == 1,
                WorkTaskVersion.source_basis["npi_plan_task"]["plan_id"].as_string()
                == str(plan.id),
                WorkTaskVersion.source_basis.has_key("npi_plan_task"),
            )
        )
    )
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
        existing.update(
            basis["npi_plan_task"]["key"] for basis in bases if basis.get("npi_plan_task")
        )
    s.info["npi_activation_definitions"]["uncreated_tasks"] = {
        task.id for task in tasks if task.key not in existing
    }
    for task in tasks:
        if task.key in existing:
            continue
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
                },
            ),
        )
        assignee_id = checked["assignments"].get(task.key)
        recipient_id = proposal.input_snapshot.get("execution_recipient_id")
        if assignee_id and recipient_id:
            # The ordinary task atom checks its exact Current. Verify the fully
            # receipted creation before appending assignment in this same UOW.
            # All facts still roll back together if assignment or adoption fails.
            s.flush()
            s.execute(text("SET CONSTRAINTS work_fact_atom IMMEDIATE"))
            s.execute(text("SET CONSTRAINTS work_fact_atom DEFERRED"))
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
            prepared = preview_command(s, ctx, assignment)
            execute(s, ctx, Command.model_validate(prepared["command"]))
    rows = events(s, ctx, project.id)
    if state(rows)["stages"]:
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
