"""Task and named status writes through the common command UOW."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select

from pdos_next.core.models import now
from pdos_next.core.service import command_digest, digest
from pdos_next.core.source_current import direct_source_basis
from pdos_next.domain.categories.preproject.access import human, member
from pdos_next.domain.projects.models import PlanRevision, ProjectTask

from . import g0_sources, owner, plan_sources, rules
from .constants import (
    ASSIGN,
    CREATE,
    DIRECT_ACTIONS,
    REVIEW,
    REVISE,
    START,
    STATUS,
    STEP_BACK,
    SUBMIT,
    TASK_OPERATIONS,
)
from .models import (
    ProjectStatusUpdate,
    WorkTaskCurrent,
    WorkTaskVersion,
)
from .schemas import PAYLOADS

category_lifecycle_fence = True
semantic = rules.semantic


@dataclass
class Validated:
    session: object
    transaction: object
    fingerprint: str
    project: object
    plan: object
    previous: object
    pointer: object
    task: object
    sources: list
    reads: list
    source_basis: dict
    review: dict
    confirmation_id: object = None
    used: bool = False
    merges: tuple = ()
    business_epoch: int | None = None


def _validation_fingerprint(command):
    payload = PAYLOADS[command.operation].model_validate(command.payload).model_dump(mode="json")
    payload.pop("confirmation_token", None)
    return digest(
        {
            "operation": command.operation,
            "category_id": command.category_id,
            "product_id": command.product_id,
            "expected_revision": command.expected_revision,
            "source_read_set": [r.model_dump(mode="json") for r in command.source_read_set],
            "payload": payload,
        }
    )


def _cache_key(ctx, command):
    return ("project-work", digest(vars(ctx)), _validation_fingerprint(command))


def _without_recorded(value):
    if isinstance(value, dict):
        return {key: _without_recorded(item) for key, item in value.items() if key != "recorded_at"}
    if isinstance(value, list):
        return [_without_recorded(item) for item in value]
    return value


def _sources(payload):
    refs = {ref: ref for ref in payload.sources}
    for result in getattr(payload, "results", ()):
        for ref in result.sources:
            refs[ref] = ref
    return sorted(refs.values(), key=lambda ref: (str(ref.id), ref.revision, ref.position))


def _apart_from_epoch(value):
    original = value.get("original")
    if not isinstance(original, dict):
        return value, 0
    rest = {key: item for key, item in original.items() if key != "epoch"}
    return {**value, "original": rest}, original.get("epoch") or 0


def _merge_basis(*groups):
    values = {}
    for group in groups:
        for value in group.get("artifacts", []):
            old = values.get(value["id"])
            if old is not None and old != value:
                # P233: one original fixed before and after a scan renewal differs only in
                # its security epoch. Callers have checked both current; keep the later.
                (before, was), (after, now) = _apart_from_epoch(old), _apart_from_epoch(value)
                rules.require(before == after, "固定原件存在不一致版本。", "SOURCE_STALE")
                if was >= now:
                    continue
            values[value["id"]] = deepcopy(value)
    return {"artifacts": [values[key] for key in sorted(values)]}


def _assignment_member(s, ctx, command, identity):
    batch = s.info.get("npi_activation_definitions")
    if not (
        batch
        and batch.get("assignment_id") == command.command_id
        and batch["transaction"] is s.get_transaction()
        and batch["scope"] == (ctx.tenant_id, ctx.actor_id, ctx.requester_id, command.product_id)
        and command.category_id == ctx.category_id
        and s.get_nested_transaction() is None
    ):
        return member(s, ctx, identity)
    from pdos_next.core.request_proof import request_proof

    scope = request_proof(s).authority.get(
        (ctx.tenant_id, ctx.category_id, ctx.actor_id, ctx.requester_id)
    )
    if not scope or not scope["locked"]:
        return member(s, ctx, identity)
    # member() share-locks both rows. Discard the batch observations whenever
    # the normal command proof is invalidated (including rollback or authority
    # edits), and check temporary grant deadlines on every use.
    if batch.get("member_scope") is not scope:
        batch["member_scope"], batch["member_grants"] = scope, {}
    grants = batch["member_grants"]
    grant = grants.get(identity)
    if grant is None or (grant.expires_at is not None and grant.expires_at <= now()):
        grant = grants[identity] = member(s, ctx, identity)
    return grant


def _last_step(s, ctx, task_row):
    """P250 / D816: the task's newest step and the version before it, for `step_back`.

    Returns (operation, actor, body before the step).
    """
    if task_row is None or task_row.previous_id is None:
        return None
    before = s.scalar(
        select(WorkTaskVersion).where(
            WorkTaskVersion.tenant_id == ctx.tenant_id,
            WorkTaskVersion.id == task_row.previous_id,
        )
    )
    if before is None:
        return None
    return task_row.operation, task_row.actor_id, before.body


def validate(s, ctx, command, product, payload):
    from pdos_next.core.request_proof import request_proof

    proof = request_proof(s)
    batch = plan_sources._active_batch(s, ctx, product.id)
    if command.operation == CREATE and not ctx.agent_run_id:
        if batch is None or command.command_id not in batch.get("non_candidate_commands", ()):
            from pdos_next.agent.enterprise_search.work_followup_candidates import check_command

            check_command(s, ctx, command)
    key = _cache_key(ctx, command)
    cached = s.info.get(key)
    if (
        cached is not None
        and cached.transaction is s.get_transaction()
        and not cached.used
        and cached.business_epoch == proof.business_epoch
    ):
        if command.operation == ASSIGN:
            for identity in {payload.assignee_id, payload.recipient_id}:
                grant = _assignment_member(s, ctx, command, identity)
                rules.require(
                    grant.can_write,
                    "所选办理人在这个品类只有只读权限，不能承接任务。",
                    "VALIDATION_FAILED",
                    422,
                )
        return cached
    rules.require(
        command.expected_revision == product.revision, "型号范围版本已变化。", "VERSION_CONFLICT"
    )
    owner.handover_lane(s, ctx, payload)
    project = owner.project(s, ctx, product.id, payload.project_id, lock=True)
    if project.status == "closed":
        from pdos_next.domain.projects.lifecycle import continuing_scope

        ref = getattr(payload, "task", None)
        continuing_scope(s, ctx, project, "task", ref.id if ref else None)
    automated = bool(ctx.agent_run_id)
    if automated:
        from pdos_next.domain.projects.npi.automatic import require_context

        require_context(s, ctx, project, command.operation)
    else:
        human(s, ctx)
    calendar_ids = [
        cid
        for cid in (
            getattr(payload, "calendar_id", None),
        )
        if cid is not None
    ]
    if calendar_ids:
        from pdos_next.domain.work_calendar.service import calendar as get_work_calendar

        for cid in calendar_ids:
            get_work_calendar(s, ctx.tenant_id, cid)
    previous, pointer, task_row, task_snapshot = None, None, None, None
    replacing = command.operation == REVISE and payload.action == "replace_sources"
    administrative = command.operation == ASSIGN or (
        command.operation == REVISE and payload.action in {"replace_sources", "cancel"}
    )
    withdrawn = set()
    if hasattr(payload, "task"):
        task_row, task_snapshot, pointer = owner.task(
            s,
            ctx,
            product.id,
            payload.task.id,
            revision=payload.task.revision,
            lock=True,
        )
        rules.require(
            task_row.project_id == project.id, "任务不属于当前项目。", "FORBIDDEN_SCOPE", 403
        )
        if command.operation != REVIEW:
            owner.sources_current(
                s,
                ctx,
                product.id,
                task_row.source_basis,
                withdrawn=withdrawn if administrative else None,
                replacement_prompt=command.operation in {START, SUBMIT},
            )
            if replacing:
                rules.require(withdrawn, "任务没有已撤回的来源。", "VALIDATION_FAILED", 422)
        elif task_row.source_basis.get("g0_open_item") or task_row.source_basis.get(
            "npi_plan_task"
        ):
            # P245 (W13-01): reviewing does not inherit the executor's private artifact sources;
            # keep verifying native G0 / NPI plan anchors.
            owner.sources_current(
                s,
                ctx,
                product.id,
                {
                    key: task_row.source_basis[key]
                    for key in ("g0_open_item", "npi_plan_task")
                    if key in task_row.source_basis
                },
            )
        if automated:
            from pdos_next.domain.projects.npi.automatic import require_own_unaccepted

            require_own_unaccepted(s, ctx, project, task_row)
    if automated and command.operation == CREATE and payload.plan_task is None:
        from pdos_next.domain.projects.npi.automatic import needs_confirmation

        needs_confirmation("自动建任务须来自当前检查通过的框架计划。")
    if automated and command.operation == CREATE:
        planned = s.get(ProjectTask, payload.plan_task.id)
        rules.require(
            planned is not None and planned.plan_id == project.current_plan_id,
            "自动建任务须引用当前检查通过的计划版本。",
            "VERSION_CONFLICT",
        )
    if command.operation == CREATE and payload.npi_template is not None:
        rules.require(
            False,
            "旧模板直接建任务已退役。请使用项目框架与当前资料，历史任务仍保留原模板引用。",
            "SOURCE_UNAVAILABLE",
        )
    plan_basis = None
    if command.operation == CREATE and payload.plan_task is not None:
        batch = plan_sources._active_batch(s, ctx, product.id)
        fixed = (
            batch.get("plan_tasks", {}).get(payload.plan_task.id) if batch is not None else None
        )
        if fixed is not None and fixed.project_id == project.id and batch.get("plan") is not None:
            plan = (
                batch["plan"]
                if fixed.plan_id == batch["plan"].id
                else s.get(PlanRevision, fixed.plan_id)
            )
        else:
            fixed = s.scalar(
                select(ProjectTask).where(
                    ProjectTask.tenant_id == ctx.tenant_id,
                    ProjectTask.product_id == product.id,
                    ProjectTask.project_id == project.id,
                    ProjectTask.id == payload.plan_task.id,
                )
            )
            plan = s.get(PlanRevision, fixed.plan_id) if fixed else None
        rules.require(
            plan is not None and plan.revision == payload.plan_task.revision,
            "计划任务须固定实际计划版本。",
            "VERSION_CONFLICT",
        )
        if fixed.forecast.get("role"):
            plan_basis = plan_sources.resolve(
                s, ctx, product.id, project.id, payload.plan_task.model_dump(mode="json")
            )
            rules.require(
                project.owner_id == ctx.requester_id
                and plan.id == project.current_plan_id
                and payload.g0_open_item is None,
                "执行任务由本项目负责人从当前检查通过的计划任务建立。",
                "FORBIDDEN_SCOPE",
                403,
            )
            rules.require(
                set(fixed.forecast["outcome_keys"])
                <= {item.key for item in payload.outcomes if item.required},
                "任务须保留计划中的全部必需成果。",
                "MISSING_REQUIRED_EVIDENCE",
                422,
            )
            plan_sources.require_new_execution(s, ctx, project, plan, fixed)
        else:
            # P258 / D858 step 2c: one plan item is one task; adopting the plan already made it.
            from .schedule import live_task_for_plan_key

            rules.require(
                live_task_for_plan_key(s, ctx, project.id, fixed.key) is None,
                "这项计划已经有任务了，请在任务列表里找到它继续办理。",
                "VERSION_CONFLICT",
                409,
            )
    if command.operation == ASSIGN:
        rules.require(
            ctx.requester_id == project.owner_id,
            "责任分派由本项目负责人确认。",
            "FORBIDDEN_SCOPE",
            403,
        )
        if task_snapshot.plan_task:
            plan_task = s.get(ProjectTask, task_snapshot.plan_task.id)
            role = plan_task.forecast.get("role") if plan_task else None
            if role is not None:
                from pdos_next.domain.projects.npi.planning import assignments

                candidates = assignments(s, ctx, project).get(role, ())
                from pdos_next.domain.projects.npi.automatic import execution_recipient

                fixed_recipient = task_row.body.get("recipient_id") or execution_recipient(
                    s, project
                )
                if automated and (
                    candidates != [str(payload.assignee_id)]
                    or str(payload.recipient_id) != fixed_recipient
                ):
                    from pdos_next.domain.projects.npi.automatic import needs_confirmation

                    needs_confirmation("自动分派须有唯一负责角色成员和已经具名指定的成果接收人。")
                # P245 (W13-21): human assignment treats role as a suggestion; team membership
                # and category write permission are checked immediately below.
        for identity in {payload.assignee_id, payload.recipient_id}:
            grant = _assignment_member(s, ctx, command, identity)
            rules.require(
                grant.can_write,
                "所选办理人在这个品类只有只读权限，不能承接任务。",
                "VALIDATION_FAILED",
                422,
            )
        if project.visibility != "category":
            # Only its team can open a private project, so a task given to anyone else
            # could never be accepted (walkthrough PJ9).
            from pdos_next.domain.projects.team.models import ProjectMember

            people = {payload.assignee_id, payload.recipient_id} - {project.owner_id}
            on_team = set(
                s.scalars(
                    select(ProjectMember.principal_id).where(
                        ProjectMember.tenant_id == ctx.tenant_id,
                        ProjectMember.project_id == project.id,
                        ProjectMember.left_at.is_(None),
                        ProjectMember.principal_id.in_(people),
                    )
                )
            )
            rules.require(
                people <= on_team,
                "这个项目只对团队成员开放，所选的人还不在项目团队里。请先在“团队”里把他加入，再分派。",
                "VALIDATION_FAILED",
                422,
            )
    refs = _sources(payload)
    native_basis = None
    if command.operation == CREATE and payload.g0_open_item is not None:
        native_basis = g0_sources.resolve(
            s, ctx, product.id, project.id, payload.g0_open_item, lock=True
        )
        existing = s.scalar(
            select(WorkTaskVersion.task_id).where(
                WorkTaskVersion.tenant_id == ctx.tenant_id,
                WorkTaskVersion.g0_open_item_id == payload.g0_open_item.id,
                WorkTaskVersion.revision == 1,
            )
        )
        rules.require(
            existing is None,
            "原立项事项已有执行任务，请继续办理该任务。",
            "VERSION_CONFLICT",
        )
    elif command.operation in TASK_OPERATIONS and task_row is not None:
        native_basis = task_row.source_basis.get("g0_open_item")
    if task_row is not None:
        plan_basis = task_row.source_basis.get("npi_plan_task")
    basis, private = direct_source_basis(s, ctx, product, refs, command.source_read_set)
    rules.require(
        not private or project.visibility == "private",
        "私有原件不能随任务或周报扩大到共享项目。",
        "FORBIDDEN_SCOPE",
        403,
    )
    source_basis = {"artifacts": basis}
    if task_row is not None:
        if command.operation != REVIEW:
            retained = task_row.source_basis.get("artifacts", [])
            if replacing:
                retained = [item for item in retained if item["id"] not in withdrawn]
            source_basis = _merge_basis({"artifacts": retained}, source_basis)
        if task_row.source_basis.get("merge_sources"):
            source_basis["merge_sources"] = deepcopy(task_row.source_basis["merge_sources"])
    if native_basis is not None:
        source_basis["g0_open_item"] = deepcopy(native_basis)
    if plan_basis is not None:
        source_basis["npi_plan_task"] = deepcopy(plan_basis)
        if task_row is None:
            owner.sources_current(s, ctx, product.id, source_basis)
    at = now()
    merges = ()
    consented = False
    if getattr(payload, "change_request", None) is not None:
        from .changes import authorize

        consented = authorize(s, ctx, project, command, payload)
    elif command.operation == ASSIGN and not automated and ctx.requester_id == project.owner_id:
        # P253 step 4: the project owner reassigns a started task directly; the previous
        # assignee is told (notify.after_task). No change request round trip any more.
        consented = True
    elif (
        command.operation == REVISE
        and not automated
        and ctx.requester_id == project.owner_id
        and (payload.action in DIRECT_ACTIONS or payload.action == "replace_sources")
    ):
        # P251 item 7 / P270: the project owner edits, cancels or splits a started task
        # directly; the executor is told via notification. Merging still needs a change request.
        consented = True
    owner_review = (
        command.operation == REVIEW and not automated and ctx.requester_id == project.owner_id
    )
    step = None
    if command.operation == REVISE and payload.action == STEP_BACK:
        step = _last_step(s, ctx, task_row)
    if command.operation in TASK_OPERATIONS:
        previous = task_row
        plan = rules.transition(
            command.operation,
            payload,
            current=task_snapshot,
            actor_id=ctx.requester_id,
            at=at,
            task_id=uuid4(),
            recorded_by=ctx.actor_id,
            consented=consented,
            step=step,
            owner_review=owner_review,
        )
        if command.operation == START and task_snapshot.schedule is not None:
            from pdos_next.domain.projects.npi.execution import stage_closed

            rules.require(
                not stage_closed(s, ctx, project, task_snapshot.schedule.stage_key),
                "这项任务属于后面的阶段，本阶段门禁通过后才能开始。",
                "VALIDATION_FAILED",
                422,
            )
        if command.operation in {CREATE, REVISE}:
            from .schedule import check as check_schedule

            check_schedule(s, ctx, project.id, plan.task_id, plan.schedule)
        if command.operation == REVISE:
            from .merge import prepare as prepare_merge
            from .revision import validate_revision
            from .split import validate as validate_split

            validate_split(s, ctx, project, task_snapshot, payload)
            merges = prepare_merge(
                s,
                ctx,
                project,
                task_snapshot,
                plan,
                payload,
                source_basis,
                task_row,
                consented=consented,
            )
            validate_revision(
                s,
                ctx,
                project,
                task_snapshot,
                plan,
                removed_task_ids={row.task_id for row in merges},
                source_basis=source_basis,
            )
    else:
        from pdos_next.domain.projects.team.models import ProjectMember

        # P270: the project owner or any active project team member may publish the weekly report.
        is_member = ctx.requester_id == project.owner_id or (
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
        rules.require(
            command.operation == STATUS and is_member,
            "具名项目周报由本项目负责人或项目团队成员发布。",
            "FORBIDDEN_SCOPE",
            403,
        )
        snapshots = []
        for ref in payload.task_refs:
            row, snapshot, _ = owner.task(
                s, ctx, product.id, ref.id, revision=ref.revision, fixed=True
            )
            rules.require(
                row.project_id == project.id, "周报不能引用其他项目任务。", "FORBIDDEN_SCOPE", 403
            )
            # P245 (W13-01): status updates trace tasks by fixed task_refs without inheriting
            # private executor artifacts that the project owner cannot read.
            snapshots.append(snapshot)
        plan = rules.status_plan(payload, tasks=tuple(snapshots), actor_id=ctx.requester_id, at=at)

    review = {
        "operation": command.operation,
        "project": {
            "id": str(project.id),
            "revision": project.revision,
            "name": project.name,
            "owner_id": str(project.owner_id),
            "visibility": project.visibility,
        },
        "declaration": semantic(payload),
        **({"withdrawn_artifacts": sorted(withdrawn)} if withdrawn else {}),
        "before": task_snapshot.model_dump(mode="json") if task_snapshot else None,
        "after": _without_recorded(plan.model_dump(mode="json")),
        "sources": [ref.model_dump(mode="json") for ref in refs],
        "source_basis": source_basis,
        **(
            {
                "merge_effects": [
                    {
                        "task": {"id": str(row.task_id), "revision": row.revision},
                        "title": row.body["title"],
                        "state": row.state,
                        "assignee_id": row.body["assignee_id"],
                        "result": "cancelled",
                        "superseded_by": {"id": str(plan.task_id), "revision": plan.revision},
                    }
                    for row in merges
                ]
            }
            if merges
            else {}
        ),
        "effect": (
            "任务分派、开始、成果提交和验收分别保存；周报仅追加引用，不改四时间或业务状态。"
        ),
    }
    value = Validated(
        s,
        s.get_transaction(),
        _validation_fingerprint(command),
        project,
        plan,
        previous,
        pointer,
        task_row,
        review["sources"],
        [item.model_dump(mode="json") for item in command.source_read_set],
        source_basis,
        review,
        merges=merges,
        business_epoch=proof.business_epoch,
    )
    s.info[key] = value
    return value


def confirmation_subject(s, ctx, command, product, payload):
    # The saved review also fixes the exact task version and material.
    return "product", product


def preview_view(s, ctx, command, product, payload):
    return validate(s, ctx, command, product, payload).review


def inputs(s, ctx, pid, command):
    from pdos_next.core.service import command_scope

    from . import changes
    from .change_schemas import DECIDE, PROPOSE, DecidePayload, ProposePayload

    payloads = {**PAYLOADS, PROPOSE: ProposePayload, DECIDE: DecidePayload}

    rules.require(
        command.product_id == pid and command.category_id == ctx.category_id,
        "材料命令与当前范围不一致。",
        "FORBIDDEN_SCOPE",
        403,
    )
    rules.require(
        command.operation in payloads, "此入口只接受已登记项目工作操作。", "FORBIDDEN_SCOPE", 403
    )
    payload = payloads[command.operation].model_validate(command.payload)
    refs = _sources(payload)
    from pdos_next.domain.quality.execution.evidence import merge_reads

    reads = merge_reads(
        [{"artifact_id": str(ref.id), "expected_revision": ref.revision} for ref in refs]
    )
    prepared = command.model_copy(update={"source_read_set": []})
    from pdos_next.core.contracts import Command

    prepared = Command.model_validate(
        {**prepared.model_dump(mode="json"), "source_read_set": reads}
    )
    product = command_scope(s, ctx, prepared, lock=True)
    validator = changes.validate if command.operation in {PROPOSE, DECIDE} else validate
    value = validator(s, ctx, prepared, product, payload)
    return {"payload": semantic(payload), "required_source_read_set": reads, "review": value.review}


def _common(ctx, command, project, value):
    body = value.plan.model_dump(mode="json")
    envelope = command.model_dump(mode="json", exclude={"idempotency_key"})
    envelope["payload"] = semantic(PAYLOADS[command.operation].model_validate(command.payload))
    return dict(
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=command.product_id,
        project_id=project.id,
        owner_id=value.previous.owner_id if value.previous else project.owner_id,
        visibility=project.visibility,
        writer_id=ctx.actor_id,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        operation=command.operation,
        command_id=command.command_id,
        command={
            "envelope": envelope,
            "review": value.review,
            "original_key_sha256": sha256(command.idempotency_key.encode()).hexdigest(),
        },
        body=body,
        body_sha256=digest(body),
        source_basis=value.source_basis,
        sources=value.sources,
        reads=value.reads,
        receipt_id=uuid4(),
        confirmation_id=value.confirmation_id,
        request_digest=command_digest(command),
        intent_digest=digest(
            {
                "operation": command.operation,
                "category": command.category_id,
                "product": command.product_id,
                "payload": envelope["payload"],
                "named_actor": ctx.requester_id,
                "source_revision": None,
                "private_owner": ctx.requester_id,
            }
        ),
    )


def apply_validated(s, ctx, command, product, payload, value):
    rules.require(
        value.session is s
        and value.transaction is s.get_transaction()
        and value.fingerprint == _validation_fingerprint(command)
        and not value.used,
        "须使用本次实际事务核对过的材料。",
        "INTEGRITY_MISMATCH",
    )
    value.used = True
    data = _common(ctx, command, value.project, value)
    if ctx.agent_run_id:
        from pdos_next.domain.projects.npi.derivations import prepared_receipt

        derived_receipt = prepared_receipt(s, ctx, command)
        if derived_receipt is not None:
            data["receipt_id"] = derived_receipt
    plan = value.plan
    if command.operation in TASK_OPERATIONS:
        previous = value.previous
        row = WorkTaskVersion(
            id=plan.task_id if previous is None else uuid4(),
            revision=plan.revision,
            task_id=plan.task_id,
            previous_id=previous.id if previous else None,
            previous_revision=previous.revision if previous else None,
            action=command.operation.rsplit(".", 1)[1],
            state=plan.state,
            g0_open_item_id=plan.g0_open_item.id if plan.g0_open_item else None,
            g0_decision_id=plan.g0_open_item.decision_id if plan.g0_open_item else None,
            **data,
        )
        s.add(row)
        s.flush([row])
        if value.pointer is None:
            current_row = WorkTaskCurrent(
                tenant_id=row.tenant_id,
                category_id=row.category_id,
                product_id=product.id,
                project_id=row.project_id,
                owner_id=row.owner_id,
                visibility=row.visibility,
                task_id=row.task_id,
                version_id=row.id,
                revision=row.revision,
                state=row.state,
            )
            s.add(current_row)
            batch = plan_sources._active_batch(s, ctx, product.id)
            if batch is not None and command.operation == CREATE:
                batch.setdefault("created_tasks", {})[row.task_id] = (row, current_row)
        else:
            value.pointer.version_id, value.pointer.revision, value.pointer.state = (
                row.id,
                row.revision,
                row.state,
            )
        kind = "work_task"
        row.action_result = {
            "task_id": str(row.task_id),
            "state": row.state,
            "project_id": str(row.project_id),
        }
        if ctx.agent_run_id and value.merges:
            from pdos_next.domain.projects.npi.derivations import result

            row.action_result["derived_receipts"] = result(command, value.merges)
        if command.operation in {CREATE, ASSIGN}:
            from pdos_next.domain.projects.npi.origins import attach

            attach(s, ctx, row)
    else:
        row = ProjectStatusUpdate(
            id=uuid4(),
            revision=1,
            fact_summary=plan.fact_summary,
            next_steps=plan.next_steps,
            task_refs=[ref.model_dump(mode="json") for ref in plan.task_refs],
            **data,
        )
        s.add(row)
        kind = "project_status_update"
        row.action_result = {"project_id": str(row.project_id)}
    row.prepared_receipt_id = row.receipt_id
    row._work_phase = value
    return row, kind, row.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    value = getattr(subject, "_work_phase", None)
    rules.require(
        value is not None
        and value.used
        and value.session is s
        and value.transaction is s.get_transaction()
        and subject.receipt_id == receipt.id
        and subject.body_sha256 == digest(subject.body),
        "工作记录缺原事务的共同回执绑定。",
        "INTEGRITY_MISMATCH",
    )
    withdrawn = set()
    owner.sources_current(
        s,
        ctx,
        product.id,
        value.source_basis,
        withdrawn=withdrawn
        if command.operation == ASSIGN
        or (command.operation == REVISE and payload.action == "cancel")
        else None,
    )
    if withdrawn:
        rules.require(
            sorted(withdrawn) == value.review.get("withdrawn_artifacts"),
            "任务来源已变化，请重新核对。",
            "SOURCE_STALE",
        )
    del subject._work_phase
    owner.after_fact(s, ctx, command.operation, subject)
    if command.operation in TASK_OPERATIONS:
        from pdos_next.domain.projects.team.service import claim_shared

        claim_shared(s, ctx, subject.project_id)
    if value.merges:
        from .merge import finish

        finish(s, ctx, command, product, subject, value.merges)


def auto_accept_if_assigned(s, ctx, product, command, payload):
    """P245: work.task.start natively transitions assigned -> in_progress in one version."""
    return command, payload


def workspace(s, ctx, pid, project_id):
    from .views import workspace as read_workspace

    return read_workspace(s, ctx, pid, project_id)
