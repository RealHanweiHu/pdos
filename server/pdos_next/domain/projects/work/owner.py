"""Actual project, immutable work and direct-source metadata in the caller's UOW."""

from uuid import UUID

from sqlalchemy import select

from pdos_next.core.models import (
    Artifact,
    OriginalScanRequest,
    OriginalScanResult,
    OriginalSecurity,
)
from pdos_next.core.service import digest, require_access
from pdos_next.domain.change.implementation_owner import common_group, common_group_batch
from pdos_next.domain.projects.models import Project

from .constants import OPERATIONS
from .models import WorkTaskCurrent, WorkTaskVersion
from .rules import require
from .schemas import TaskSnapshot


def handover_lane(s, ctx, payload):
    """P56: a removed member may still act on their own open task, nothing else (IO seam)."""
    from .notify import open_lane

    open_lane(s, ctx, payload)


def after_fact(s, ctx, operation, subject):
    """Notifications, follows and handover settlement for one bound work fact (IO seam)."""
    from .notify import after

    after(s, ctx, operation, subject)


def project(s, ctx, pid, identity, *, lock=False):
    from pdos_next.core.request_proof import request_proof, scope_is_held

    require_access(s, ctx, pid, write=lock, lock=lock)
    held = None
    batch = s.info.get("npi_activation_definitions")
    if (
        batch is not None
        and batch["transaction"] is s.get_transaction()
        and batch["scope"] == (ctx.tenant_id, ctx.actor_id, ctx.requester_id, pid)
        and pid in request_proof(s).scope_locks
        and batch.get("project_epoch") == request_proof(s).project_epoch
        and s.get_nested_transaction() is None
    ):
        held = batch.get("project")
    elif not lock and s.info.get("read_snapshot") and scope_is_held(s, pid):
        held = request_proof(s).read_rows.get((Project, identity))
    if (
        held is not None
        and held.id == identity
        and held.product_id == pid
        and held.category_id == ctx.category_id
        and held.tenant_id == ctx.tenant_id
    ):
        return held
    query = select(Project).where(
        Project.tenant_id == ctx.tenant_id,
        Project.category_id == ctx.category_id,
        Project.product_id == pid,
        Project.id == identity,
    )
    row = s.scalar(query.with_for_update() if lock else query)
    require(row is not None, "项目不存在或不在当前受众内。", "FORBIDDEN_SCOPE", 403)
    return row


def retained(s, ctx, pid, row):
    require(
        row is not None
        and (row.tenant_id, row.category_id, row.product_id)
        == (ctx.tenant_id, ctx.category_id, pid),
        "固定工作记录不可读。",
        "FORBIDDEN_SCOPE",
        403,
    )
    require(digest(row.body) == row.body_sha256, "工作记录摘要无法核对。", "INTEGRITY_MISMATCH")
    common_group(
        s,
        ctx,
        pid,
        row,
        operation=row.operation,
        event=OPERATIONS[row.operation][1],
        key_binding="project_work",
    )
    return row


def retained_batch(s, ctx, pid, rows):
    """Batch version of retained() eliminating O(N) Receipt/Audit/Outbox queries."""
    if not rows:
        return {}
    items = []
    for row in rows:
        require(
            row is not None
            and (row.tenant_id, row.category_id, row.product_id)
            == (ctx.tenant_id, ctx.category_id, pid),
            "固定工作记录不可读。",
            "FORBIDDEN_SCOPE",
            403,
        )
        require(digest(row.body) == row.body_sha256, "工作记录摘要无法核对。", "INTEGRITY_MISMATCH")
        items.append((row, row.operation, OPERATIONS[row.operation][1]))
    return common_group_batch(s, ctx, pid, items, key_binding="project_work")


def current_task_query(tenant_id, project_id, *, states=(), lock=False):
    """Resolve this project's current set once, retaining both ordinary RLS checks."""
    return _current_tasks_query(
        tenant_id,
        WorkTaskCurrent.project_id == project_id,
        WorkTaskVersion.project_id == project_id,
        states=states,
        lock=lock,
    )


def current_tasks_query(tenant_id, project_ids):
    """The same current-version pairing over an already visible group of projects."""
    return _current_tasks_query(
        tenant_id,
        WorkTaskCurrent.project_id.in_(project_ids),
        WorkTaskVersion.project_id.in_(project_ids),
        states=(),
        lock=False,
    )


def _current_tasks_query(tenant_id, current_scope, version_scope, *, states, lock):
    current = select(WorkTaskCurrent.version_id).where(
        WorkTaskCurrent.tenant_id == tenant_id,
        current_scope,
    )
    if states:
        current = current.where(WorkTaskCurrent.state.in_(states))
    if lock:
        current = current.order_by(WorkTaskCurrent.task_id).with_for_update()
    current = current.cte("project_work_current").prefix_with("MATERIALIZED")
    return select(WorkTaskVersion).join(
        current, current.c.version_id == WorkTaskVersion.id,
    ).where(WorkTaskVersion.tenant_id == tenant_id, version_scope)


def task(s, ctx, pid, task_id, *, revision=None, lock=False, fixed=False):
    from . import plan_sources

    batch = plan_sources._active_batch(s, ctx, pid)
    if (
        batch is not None
        and batch.get("fact_atom_verified") is True
        and not fixed
        and revision in (None, 1)
        and task_id in batch.get("created_tasks", ())
    ):
        row, pointer = batch["created_tasks"][task_id]
        if (
            row is not None
            and pointer is not None
            and pointer.version_id == row.id
            and pointer.revision == 1
            and row.revision == 1
            and (row.tenant_id, row.category_id, row.product_id)
            == (ctx.tenant_id, ctx.category_id, pid)
        ):
            # SET CONSTRAINTS work_fact_atom IMMEDIATE already verified Receipt,
            # Audit, Outbox, RequestKey and Current atomically in PostgreSQL.
            require(
                digest(row.body) == row.body_sha256, "工作记录摘要无法核对。", "INTEGRITY_MISMATCH"
            )
            snapshot = TaskSnapshot.model_validate(row.body)
            require(
                snapshot.task_id == row.task_id
                and snapshot.revision == row.revision
                and snapshot.state == row.state,
                "任务快照与固定记录不一致。",
                "INTEGRITY_MISMATCH",
            )
            return row, snapshot, pointer
    pointer = s.scalar(
        select(WorkTaskCurrent)
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.product_id == pid,
            WorkTaskCurrent.task_id == task_id,
        )
        .with_for_update()
        if lock
        else select(WorkTaskCurrent).where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.product_id == pid,
            WorkTaskCurrent.task_id == task_id,
        )
    )
    require(pointer is not None, "任务不存在或不可读。", "FORBIDDEN_SCOPE", 403)
    if fixed:
        row = s.scalar(
            select(WorkTaskVersion).where(
                WorkTaskVersion.tenant_id == ctx.tenant_id,
                WorkTaskVersion.product_id == pid,
                WorkTaskVersion.task_id == task_id,
                WorkTaskVersion.revision == revision,
            )
        )
    else:
        require(
            revision is None or revision == pointer.revision,
            "任务已续版，请重新核对。",
            "VERSION_CONFLICT",
        )
        row = s.get(WorkTaskVersion, pointer.version_id)
    retained(s, ctx, pid, row)
    snapshot = TaskSnapshot.model_validate(row.body)
    require(
        snapshot.task_id == row.task_id
        and snapshot.revision == row.revision
        and snapshot.state == row.state,
        "任务快照与固定记录不一致。",
        "INTEGRITY_MISMATCH",
    )
    return row, snapshot, pointer


def _security_unchanged(s, ctx, state, fixed_epoch):
    """P233: a scan renewal moves the epoch on without changing what was fixed.

    Every scan request takes the next epoch and the scheduled rescan asks once a day, so
    equality alone turned every fixed original unreadable a day after it was fixed.
    Withdrawal also moves the epoch, but leaves the source withdrawn for good, which the
    caller checks. A later epoch therefore counts as unchanged only while the current
    request is the one at that epoch and its result is clean.
    """
    if state.epoch == fixed_epoch:
        return True
    if state.epoch < fixed_epoch or state.current_request_id is None:
        return False
    return (
        s.scalar(
            select(OriginalScanResult.id)
            .join(
                OriginalScanRequest,
                (OriginalScanRequest.tenant_id == OriginalScanResult.tenant_id)
                & (OriginalScanRequest.id == OriginalScanResult.request_id),
            )
            .where(
                OriginalScanResult.tenant_id == ctx.tenant_id,
                OriginalScanResult.request_id == state.current_request_id,
                OriginalScanResult.original_id == state.original_id,
                OriginalScanRequest.revision == state.epoch,
                OriginalScanResult.revision == state.epoch,
                OriginalScanResult.status == "clean",
            )
        )
        is not None
    )


def sources_current(s, ctx, pid, basis, *, withdrawn=None, replacement_prompt=False):
    """Recheck retained direct metadata, never reload historical source bodies."""
    for expected in basis.get("merge_sources", ()):
        from .merge import proof

        row, _, _ = task(
            s,
            ctx,
            pid,
            UUID(expected["task"]["id"]),
            revision=expected["task"]["revision"],
            fixed=True,
        )
        require(proof(row) == expected, "合并来源的固定事实无法核对。", "SOURCE_STALE")
        # Merge keeps each fixed source task as provenance. Its artifact pins are
        # checked once against the merged task's current, replaceable basis.
        native = {
            key: value for key, value in expected["source_basis"].items() if key != "artifacts"
        }
        sources_current(s, ctx, pid, native)
    if basis.get("g0_open_item") is not None:
        from .g0_sources import sources_current as g0_current

        g0_current(s, ctx, pid, basis["g0_open_item"])
    if basis.get("npi_plan_task") is not None:
        from .plan_sources import sources_current as plan_current

        plan_current(s, ctx, pid, basis["npi_plan_task"])
    for expected in basis.get("artifacts", []):
        actual = s.execute(
            select(
                Artifact.id,
                Artifact.revision,
                Artifact.status,
                Artifact.content_hash,
                Artifact.owner_id,
                Artifact.visibility,
                Artifact.original_id,
                Artifact.product_id,
            ).where(
                Artifact.tenant_id == ctx.tenant_id,
                Artifact.category_id == ctx.category_id,
                Artifact.id == UUID(expected["id"]),
            )
        ).first()
        require(actual is not None, "固定原件不在当前受众内。", "SOURCE_UNAVAILABLE", 403)
        if actual.status == "withdrawn":
            if withdrawn is not None:
                withdrawn.add(expected["id"])
                continue
            if replacement_prompt:
                from pdos_next.errors import DomainError

                raise DomainError(
                    "TASK_SOURCE_REPLACEMENT_REQUIRED",
                    "任务原件已撤回。请先用当前原件更换任务来源，再开始或提交。",
                    detail={
                        "operation": "work.task.revise",
                        "action": "replace_sources",
                        "artifact_id": expected["id"],
                    },
                )
        require(actual.status == "active", "固定原件已撤回。", "SOURCE_UNAVAILABLE")
        require(
            (actual.revision, actual.content_hash, str(actual.owner_id), actual.visibility)
            == (
                expected["revision"],
                expected["hash"],
                expected["owner_id"],
                expected["visibility"],
            ),
            "固定原件版本或受众已变化。",
            "SOURCE_STALE",
        )
        if "original" in expected:
            original = expected["original"]
            state = s.scalar(
                select(OriginalSecurity).where(
                    OriginalSecurity.tenant_id == ctx.tenant_id,
                    OriginalSecurity.original_id == actual.original_id,
                    OriginalSecurity.product_id.is_not_distinct_from(actual.product_id),
                )
            )
            require(
                state is not None
                and str(actual.original_id) == original["id"]
                and state.source_state == state.disposition == "active"
                and _security_unchanged(s, ctx, state, original["epoch"]),
                "固定原件的安全或撤回状态已变化。",
                "SOURCE_UNAVAILABLE",
            )
    return True
