"""One read snapshot of real waiting facts and the calendars actually available."""

from sqlalchemy import select

from pdos_next.core.models import Grant, Principal, now
from pdos_next.core.service import require_access
from pdos_next.errors import DomainError

from . import calendar_owner, owner, rules
from .models import ExternalWaitCurrent, ExternalWaitVersion

TARGET_SUGGESTIONS = 12
TARGET_SCAN = 200
TARGET_MAX = 80


def target_suggestions(s, ctx):
    """P232: waiting targets this category already named, newest first, then the supplier
    references of its registered tooling. Suggestions only; the target stays free text and
    no supplier directory is kept here.
    """
    from pdos_next.domain.manufacturing.tool_trials.models import ToolingCurrent, ToolingVersion

    found = []

    def take(values):
        for value in values:
            value = (value or "").strip()
            if value and len(value) <= TARGET_MAX and value not in found:
                found.append(value)

    take(
        s.scalars(
            select(ExternalWaitVersion.body["target"].astext)
            .join(
                ExternalWaitCurrent,
                (ExternalWaitCurrent.tenant_id == ExternalWaitVersion.tenant_id)
                & (ExternalWaitCurrent.version_id == ExternalWaitVersion.id),
            )
            .where(
                ExternalWaitCurrent.tenant_id == ctx.tenant_id,
                ExternalWaitCurrent.category_id == ctx.category_id,
            )
            .order_by(ExternalWaitCurrent.created_at.desc(), ExternalWaitCurrent.id)
            .limit(TARGET_SCAN)
        )
    )
    take(
        s.scalars(
            select(ToolingVersion.body["supplier_ref"].astext)
            .join(
                ToolingCurrent,
                (ToolingCurrent.tenant_id == ToolingVersion.tenant_id)
                & (ToolingCurrent.version_id == ToolingVersion.id),
            )
            .where(
                ToolingVersion.tenant_id == ctx.tenant_id,
                ToolingVersion.category_id == ctx.category_id,
            )
            .order_by(ToolingVersion.created_at.desc(), ToolingVersion.id)
            .limit(TARGET_SCAN)
        )
    )
    return found[:TARGET_SUGGESTIONS]


def clocked_waits(s, ctx, pid, project, *, at):
    """This project's current waits, each with its clock (P252, D981).

    The one reading behind the wait workspace, the overview's 超期外部等待 and 小Pai's
    `project.status.read`; whether a wait is overdue is `rules.OVERDUE_ESCALATIONS` on its
    clock, never a second calculation.
    """
    project_id = project.id
    pointers = list(
        s.scalars(
            select(ExternalWaitCurrent)
            .where(
                ExternalWaitCurrent.tenant_id == ctx.tenant_id,
                ExternalWaitCurrent.category_id == ctx.category_id,
                ExternalWaitCurrent.product_id == pid,
                ExternalWaitCurrent.project_id == project_id,
            )
            .order_by(ExternalWaitCurrent.created_at, ExternalWaitCurrent.id)
        )
    )
    version_ids = [pointer.version_id for pointer in pointers]
    versions_by_id = (
        {
            row.id: row
            for row in s.scalars(
                select(ExternalWaitVersion).where(
                    ExternalWaitVersion.tenant_id == ctx.tenant_id,
                    ExternalWaitVersion.product_id == pid,
                    ExternalWaitVersion.id.in_(version_ids),
                )
            )
        }
        if version_ids
        else {}
    )
    wait_ids = [row.wait_id for row in versions_by_id.values()]
    history_by_wait: dict = {}
    if wait_ids:
        for v in s.execute(
            select(
                ExternalWaitVersion.id,
                ExternalWaitVersion.wait_id,
                ExternalWaitVersion.revision,
                ExternalWaitVersion.action,
                ExternalWaitVersion.state,
                ExternalWaitVersion.actor_id,
                ExternalWaitVersion.created_at,
                ExternalWaitVersion.receipt_id,
            )
            .where(
                ExternalWaitVersion.tenant_id == ctx.tenant_id,
                ExternalWaitVersion.product_id == pid,
                ExternalWaitVersion.wait_id.in_(wait_ids),
            )
            .order_by(ExternalWaitVersion.wait_id, ExternalWaitVersion.revision)
        ).all():
            history_by_wait.setdefault(v.wait_id, []).append(v)
    from pdos_next.core.run_revert import reverted_receipt_ids

    reverted = reverted_receipt_ids(s, ctx.tenant_id, operations=("work.external_wait.record",))
    from pdos_next.domain.projects.lifecycle import closed_item_dispositions

    dispositions = closed_item_dispositions(s, ctx, project, "wait")
    waits = []
    for pointer in pointers:
        row = versions_by_id.get(pointer.version_id)
        if row is not None and row.receipt_id in reverted:
            continue
        snapshot = owner.retained(s, ctx, pid, row)
        calendar, label, unavailable = None, None, False
        if snapshot.calendar:
            try:
                owner.sources_current(s, ctx, pid, project_id, row.source_basis)
                resolved = calendar_owner.resolve(s, ctx, pid, project_id, snapshot.calendar)
                calendar = resolved["calendar"]
                label = snapshot.calendar.calendar_key + " · " + snapshot.calendar.calendar_version
            except DomainError as error:
                if error.code not in {
                    "SOURCE_UNAVAILABLE",
                    "SOURCE_STALE",
                    "VERSION_CONFLICT",
                    "FORBIDDEN_SCOPE",
                    "INTEGRATION_REQUIRED",
                }:
                    raise
                unavailable = True
        decision = dispositions.get(str(row.wait_id))
        if decision and decision["action"] == "cancel":
            snapshot = snapshot.model_copy(update={"state": "closed"})
        history = history_by_wait.get(row.wait_id, ())
        clock = rules.clock(
            snapshot,
            at=at,
            calendar=calendar,
            calendar_label=label,
            unavailable=unavailable,
        )
        waits.append(
            {
                **snapshot.model_dump(mode="json"),
                **({"project_close": decision} if decision else {}),
                "id": str(row.wait_id),
                "version_id": str(row.id),
                "visibility": row.visibility,
                "history": [
                    {
                        "id": str(v.id),
                        "revision": v.revision,
                        "action": v.action,
                        "state": v.state,
                        "actor_id": str(v.actor_id),
                        "created_at": v.created_at.isoformat(),
                        "receipt_id": str(v.receipt_id),
                    }
                    for v in history
                ],
                "clock": clock,
                # P265 (D824): drafted for the responsible person to copy and send.
                "chase_draft": rules.chase_draft(snapshot, clock)
                if snapshot.responsible_id == ctx.requester_id
                else None,
            }
        )
    return waits


def workspace(s, ctx, pid, project_id):
    product = require_access(s, ctx, pid)
    project = owner.project(s, ctx, pid, project_id)
    at = now()
    waits = clocked_waits(s, ctx, pid, project, at=at)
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
                Grant.expires_at.is_(None) | (Grant.expires_at > at),
            )
            .order_by(Principal.name, Principal.id)
        )
    ]
    return {
        "project": {
            "id": str(project.id),
            "revision": project.revision,
            "name": project.name,
            "owner_id": str(project.owner_id),
            "visibility": project.visibility,
        },
        "product_revision": product.revision,
        "members": members,
        "waits": waits,
        "available_calendars": calendar_owner.available(s, ctx, pid, project_id),
        "target_suggestions": target_suggestions(s, ctx),
        "as_of": at.isoformat(),
    }
