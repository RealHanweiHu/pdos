"""Notifications, automatic follows and handover settlement after a work fact (§8, P56).

Runs inside the command's own transaction after its receipt is bound, so a
notification exists exactly when the fact does. What reaches whom is decided in
SQL (`notification_emit`): the operator never hears about their own action,
小Pai's own writes notify only an assignee (P53), and mute/level apply.
"""

from uuid import UUID

from sqlalchemy import select

from pdos_next.domain.my_work.notifications import agent_mentions
from pdos_next.domain.my_work.notifications import service as notifications
from pdos_next.domain.projects.team import handover

from .constants import (
    ACCEPT,
    ASSIGN,
    CREATE,
    DIRECT_ACTIONS,
    REVIEW,
    REVISE,
    START,
    STATUS,
    SUBMIT,
)

TASK_REASONS = {
    ASSIGN: "task.assigned",
    ACCEPT: "task.accepted",
    START: "task.started",
    SUBMIT: "task.submitted",
    REVIEW: "task.reviewed",
    REVISE: "task.revised",
}


def open_lane(s, ctx, payload):
    """A removed member may still act on their own open task (P56-1), nothing else."""
    task = getattr(payload, "task", None)
    if task is not None:
        batch = s.info.get("npi_activation_definitions")
        held = (
            batch.get("project")
            if batch is not None and batch["transaction"] is s.get_transaction()
            else None
        )
        if held is not None and held.id == payload.project_id and held.owner_id == ctx.requester_id:
            return
        handover.open_lane(s, ctx, payload.project_id, "work_task", task.id)


def _previous(s, ctx, row):
    from .models import WorkTaskVersion

    if not getattr(row, "previous_id", None):
        return None
    return s.scalar(
        select(WorkTaskVersion).where(
            WorkTaskVersion.tenant_id == ctx.tenant_id, WorkTaskVersion.id == row.previous_id
        )
    )


def after_task(s, ctx, operation, row):
    project_id, task_id = row.project_id, row.task_id
    body = row.body or {}
    assignee = UUID(body["assignee_id"]) if body.get("assignee_id") else None
    recipient = UUID(body["recipient_id"]) if body.get("recipient_id") else None
    latest = {"task_revision": row.revision, "state": row.state}
    human = not ctx.agent_run_id and not ctx.run_id
    batch = s.info.get("npi_activation_definitions")
    in_batch = bool(batch is not None and batch["transaction"] is s.get_transaction())
    if operation == CREATE:
        if human:
            notifications.follow(s, ctx, ctx.actor_id, "work_task", task_id, project_id, "created")
            if in_batch:
                batch.setdefault("followed_by_actor", set()).add(task_id)
            # A member's new task waits for the project owner to assign it (D659); without
            # this the owner only learns of it if someone @-mentions them.
            if row.state == "proposed":
                batch = s.info.get("npi_activation_definitions")
                held_project = (
                    batch.get("project")
                    if batch is not None
                    and batch["transaction"] is s.get_transaction()
                    and batch.get("project") is not None
                    and batch["project"].id == project_id
                    else None
                )
                if held_project is not None:
                    owner = held_project.owner_id
                else:
                    from pdos_next.domain.projects.models import Project

                    owner = s.scalar(
                        select(Project.owner_id).where(
                            Project.tenant_id == ctx.tenant_id, Project.id == project_id
                        )
                    )
                if owner is not None and owner != ctx.actor_id:
                    notifications.emit(
                        s,
                        ctx,
                        owner,
                        "decide",
                        "task.proposed",
                        project_id=project_id,
                        kind="work_task",
                        subject_id=task_id,
                        latest=latest,
                    )
        return
    exclude = [ctx.actor_id]
    if operation == ASSIGN and assignee:
        notifications.follow(s, ctx, assignee, "work_task", task_id, project_id, "assigned")
        if human:
            notifications.emit(
                s,
                ctx,
                assignee,
                "assigned",
                "task.assigned",
                project_id=project_id,
                kind="work_task",
                subject_id=task_id,
                latest=latest,
            )
        else:
            # 小Pai's assignment reaches the assignee once per cooldown (P34-5, P53).
            agent_mentions.notify(
                s,
                ctx,
                assignee,
                "task.assigned",
                project_id=project_id,
                kind="work_task",
                subject_id=task_id,
                latest=latest,
            )
        exclude.append(assignee)
        # P253 step 4: a started task reassigned straight away tells the person it left.
        previous = _previous(s, ctx, row)
        before = (previous.body or {}).get("assignee_id") if previous is not None else None
        if (
            previous is not None
            and previous.state in {"accepted", "in_progress"}
            and before
            and UUID(before) != assignee
        ):
            notifications.emit(
                s,
                ctx,
                UUID(before),
                "follow",
                "task.reassigned",
                project_id=project_id,
                kind="work_task",
                subject_id=task_id,
                latest=latest,
            )
            exclude.append(UUID(before))
    if operation == SUBMIT and recipient:
        notifications.follow(s, ctx, recipient, "work_task", task_id, project_id, "assigned")
        notifications.emit(
            s,
            ctx,
            recipient,
            "decide",
            "task.submitted",
            project_id=project_id,
            kind="work_task",
            subject_id=task_id,
            latest=latest,
        )
        exclude.append(recipient)
    if operation == REVISE and human and assignee and assignee != ctx.requester_id:
        # P251 item 7 (D821): the owner changed a started task directly; its executor hears
        # it as work of theirs and may object once from the task.
        previous = _previous(s, ctx, row)
        action = (((row.command or {}).get("envelope") or {}).get("payload") or {}).get("action")
        if (
            previous is not None
            and previous.state in {"accepted", "in_progress"}
            and action in DIRECT_ACTIONS
        ):
            notifications.emit(
                s,
                ctx,
                assignee,
                "assigned",
                "task.owner_changed",
                project_id=project_id,
                kind="work_task",
                subject_id=task_id,
                latest={**latest, "action": action},
            )
            exclude.append(assignee)
    if operation in {ASSIGN, REVISE} and human:
        # Changing the task again answers an objection to the last change (D821).
        notifications.settle(s, ctx, ctx.requester_id, "task.objection", "work_task", task_id)
    if operation == REVIEW:
        # D809 U10: whoever accepted or returned the result has handled the "等你验收" that
        # asked them to; it stops counting as unread in their inbox.
        notifications.settle(s, ctx, ctx.requester_id, "task.submitted", "work_task", task_id)
    returned = operation == REVIEW and row.state != "completed"
    if returned and assignee:
        # A returned result is work back on the assignee, not a passing change: it
        # lands in their "分派给我" and replaces an unread assignment note (D658).
        notifications.emit(
            s,
            ctx,
            assignee,
            "assigned",
            "task.returned",
            project_id=project_id,
            kind="work_task",
            subject_id=task_id,
            latest=latest,
        )
        exclude.append(assignee)
    newly_created_in_batch = bool(
        in_batch
        and operation == ASSIGN
        and row.revision == 2
        and task_id in batch.get("followed_by_actor", ())
    )
    if human and not newly_created_in_batch:
        notifications.follow(s, ctx, ctx.actor_id, "work_task", task_id, project_id, "commented")
    if not newly_created_in_batch:
        notifications.emit_followers(
            s,
            ctx,
            [("work_task", task_id)],
            "task.returned" if returned else TASK_REASONS[operation],
            project_id=project_id,
            kind="work_task",
            subject_id=task_id,
            latest=latest,
            important=True,
            exclude=exclude,
        )
    if operation in {ASSIGN, REVIEW, REVISE} and not newly_created_in_batch:
        handover.settle(s, ctx, project_id)


def after_status(s, ctx, row):
    """Members follow a project's status updates by default (§8)."""
    from pdos_next.domain.projects.team.models import ProjectMember

    members = s.scalars(
        select(ProjectMember.principal_id).where(
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.project_id == row.project_id,
            ProjectMember.left_at.is_(None),
        )
    )
    for person in sorted(set(members), key=str):
        notifications.emit(
            s,
            ctx,
            person,
            "follow",
            "project.status_updated",
            project_id=row.project_id,
            kind="project",
            subject_id=row.project_id,
            latest={"update_id": str(row.id)},
        )


def after(s, ctx, operation, row):
    if operation == STATUS:
        after_status(s, ctx, row)
    else:
        after_task(s, ctx, operation, row)
