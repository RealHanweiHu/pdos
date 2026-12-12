from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select, text

from pdos_next.core.models import Principal, Product
from pdos_next.core.request_proof import snapshot_get, snapshot_scalar
from pdos_next.domain.categories.products.definitions import definition_view
from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.domain.projects.planning.calendar import ScheduleError
from pdos_next.domain.projects.planning.scheduling import schedule
from pdos_next.domain.projects.team import daily_work
from pdos_next.errors import DomainError

from .models import (
    PlanProposal,
    PlanRevision,
    Project,
    ProjectProductLink,
    ProjectTask,
    ProjectWorkPackage,
    TaskDependency,
)
from .schemas import PlanApplyPayload, PlanProposePayload

category_lifecycle_fence = True


def _definition(s, ctx, product_id, definition_id, revision=None, *, parts=None):
    row = snapshot_get(s, DefinitionRevision, definition_id, scope_id=product_id)
    if not row or row.product_id != product_id or row.tenant_id != ctx.tenant_id:
        raise DomainError("SOURCE_UNAVAILABLE", "型号定义不在当前授权范围。", 403)
    value = (
        definition_view(s, ctx, row) if parts is None else definition_view(s, ctx, row, parts=parts)
    )
    if revision is not None and revision != row.revision:
        raise DomainError("VERSION_CONFLICT", "固定型号定义版本不匹配。")
    return row, value


def project_link(
    s, ctx, product_id, project_id, *, write=False, daily_roles=(), administrator=False
):
    if write:
        s.scalar(select(Product).where(Product.id == product_id).with_for_update())
    query = select(Project).where(
        Project.id == project_id,
        Project.product_id == product_id,
        Project.tenant_id == ctx.tenant_id,
    )
    row = snapshot_scalar(
        s, (Project, product_id, project_id), query, lock=write, scope_id=product_id
    )
    if not row or (
        write
        and row.owner_id != ctx.requester_id
        and not administrator
        and not (daily_roles and daily_work.allowed(s, ctx, product_id, project_id, daily_roles))
    ):
        raise DomainError("FORBIDDEN_SCOPE", "项目不可见或当前职责不能办理此操作。", 403)
    if write and row.status == "closed":
        raise DomainError("INVALID_STATE", "项目已关闭，不能继续修改计划。")
    link = snapshot_scalar(
        s,
        (ProjectProductLink, product_id, row.id),
        select(ProjectProductLink).where(ProjectProductLink.project_id == row.id),
        scope_id=product_id,
    )
    return row, link


def _project(s, ctx, product_id, project_id, *, write=False, daily_roles=(), administrator=False):
    row, link = project_link(
        s,
        ctx,
        product_id,
        project_id,
        write=write,
        daily_roles=daily_roles,
        administrator=administrator,
    )
    if link is None:
        raise DomainError("SOURCE_UNAVAILABLE", "该项目没有立项定义。", 409)
    _, definition = _definition(s, ctx, product_id, link.definition_id, link.definition_revision)
    return row, link, definition


def _proposal(s, ctx, product_id, payload):
    row = s.get(PlanProposal, payload.proposal_id)
    if (
        not row
        or row.tenant_id != ctx.tenant_id
        or row.product_id != product_id
        or row.project_id != payload.project_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "计划候选不在当前授权范围。", 403)
    return row


def t0_initial_plan(s, project):
    from .governance.models import GovernanceEvent

    return bool(
        project
        and project.framework_id
        and project.current_plan_id is None
        and not s.scalar(
            select(GovernanceEvent.id)
            .where(
                GovernanceEvent.tenant_id == project.tenant_id,
                GovernanceEvent.project_id == project.id,
                GovernanceEvent.operation == "work.baseline.approve",
            )
            .limit(1)
        )
    )


@dataclass
class PlanWrite:
    draft_inputs: tuple | None
    confirmation_id: UUID | None = None


def validate(s, ctx, command, product, payload):
    from pdos_next.core.service import source_for
    from pdos_next.domain.categories.preproject.baseline import validate_sources

    actor = s.get(Principal, ctx.actor_id)
    automated = bool(ctx.agent_run_id and ctx.agent_call_id and actor.kind == "agent")
    if not automated and (
        ctx.run_id or ctx.agent_run_id or ctx.actor_id != ctx.requester_id or actor.kind != "human"
    ):
        raise DomainError("NAMED_DECISION_REQUIRED", "此计划由项目负责人本人确认。", 403)
    if command.expected_revision != product.revision:
        raise DomainError("VERSION_CONFLICT", "型号范围版本已变化。")
    project, link, definition = _project(s, ctx, product.id, payload.project_id, write=True)
    if project.revision != payload.expected_project_revision:
        raise DomainError("VERSION_CONFLICT", "项目版本已变化，请重新核对候选。")
    has_npi = bool(
        project.framework_id
        or getattr(payload.draft if isinstance(payload, PlanApplyPayload) else payload, "npi", None)
    )
    if has_npi and s.info.get("read_snapshot") is not True:
        s.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"project-role-catalog:{ctx.tenant_id}"},
        )
    validate_sources(s, ctx, definition)
    if automated:
        from .npi.automatic import needs_confirmation, require_context
        from .npi.candidate import consecutive_failures, events

        require_context(s, ctx, project, command.operation)
        if consecutive_failures(events(s, ctx.agent_run_id)) >= 2:
            needs_confirmation("连续两次框架检查未通过，请由项目负责人办理例外。")
        if not isinstance(payload, PlanApplyPayload) or payload.draft is None:
            needs_confirmation("旧计划候选须由项目负责人核对当前材料后一次确认。")
        if payload.draft.npi is not None and payload.draft.npi.framework_id != project.framework_id:
            needs_confirmation("框架升级须由项目负责人核对差异后一次确认。")
        if payload.draft.execution_recipient_id is not None:
            from .npi.automatic import execution_recipient

            if str(payload.draft.execution_recipient_id) != execution_recipient(s, project):
                needs_confirmation("首次指定或调整成果接收人须由负责人一次确认。")
    if getattr(
        payload.draft if isinstance(payload, PlanApplyPayload) else payload, "activate_work", False
    ):
        if automated:
            from .npi.automatic import needs_confirmation

            needs_confirmation("自动执行须逐项取得领域工具回执，整次接续由负责人一次确认。")
        if (
            project.framework_id is None
            and getattr(
                payload.draft if isinstance(payload, PlanApplyPayload) else payload, "npi", None
            )
            is None
        ):
            raise DomainError("CONFIRMATION_REQUIRED", "计划接续须由负责人核对后一次确认。")
    from pdos_next.schemas.planning import ScheduleInput

    from .npi.planning import scheduling_calendar, validate_plan
    from .npi.rules import PlanBasis

    draft = payload.draft if isinstance(payload, PlanApplyPayload) else payload
    if draft is None:
        proposal = _proposal(s, ctx, product.id, payload)
        if (
            proposal.project_revision != project.revision
            or proposal.base_plan_id != project.current_plan_id
        ):
            raise DomainError("VERSION_CONFLICT", "候选已过期，请从当前计划准备新候选。")
        raw = proposal.input_snapshot.get("npi")
        if raw or project.framework_id:
            fixed_schedule = ScheduleInput.model_validate(
                {key: proposal.input_snapshot[key] for key in ("start", "calendar", "tasks")}
            )
            metadata = validate_plan(
                s,
                ctx,
                project,
                link,
                PlanBasis.model_validate(raw["basis"]) if raw else None,
                fixed_schedule,
                command.source_read_set,
                allow_upgrade=not automated,
            )
            _, basis = scheduling_calendar(s, ctx, fixed_schedule)
            if metadata != raw["checked"] or basis != proposal.input_snapshot["calendar_basis"]:
                raise DomainError(
                    "VERSION_CONFLICT", "定义、团队或日历已变化，请重新准备并核对计划。"
                )
    else:
        from .resources import validate_demands

        if draft.base_plan_id != project.current_plan_id:
            raise DomainError("VERSION_CONFLICT", "请基于当前计划版本准备候选。")
        metadata = validate_plan(
            s,
            ctx,
            project,
            link,
            draft.npi,
            draft.schedule,
            command.source_read_set,
            allow_upgrade=not automated,
        )
        plan_input, basis = (
            scheduling_calendar(s, ctx, draft.schedule) if metadata else (draft.schedule, None)
        )
        forecast = calculate(plan_input)
        validate_demands(s, ctx, product.id, draft.project_id, draft.resource_demands)
    recipient_id = (
        draft.execution_recipient_id
        if draft
        else proposal.input_snapshot.get("execution_recipient_id")
    )
    if recipient_id:
        from .npi.execution import recipient

        recipient(s, ctx, project, UUID(str(recipient_id)))
    reads = {str(read.artifact_id): read.expected_revision for read in command.source_read_set}
    for reference in definition["sources"]:
        if reads.get(reference["artifact_id"]) != reference["expected_revision"]:
            raise DomainError("MISSING_REQUIRED_EVIDENCE", "项目和计划需要固定定义的全部来源版本。")
        source_for(
            s, ctx, product.id, UUID(reference["artifact_id"]), reference["expected_revision"]
        )
    return PlanWrite((plan_input, forecast, metadata, basis) if draft else None)


def confirmation_subject(s, ctx, command, product, payload):
    if isinstance(payload, PlanApplyPayload) and payload.proposal_id:
        return "proposal", _proposal(s, ctx, product.id, payload)
    return "product", product


def calculate(schedule_input):
    try:
        return schedule(schedule_input).model_dump(mode="json")
    except ScheduleError as error:
        raise DomainError(
            error.code, "日历、估计或依赖无法计算，请核对计划输入。", 422, detail=error.as_dict()
        ) from None


def semantic(payload):
    value = payload.model_dump(mode="json")
    value.pop("confirmation_token", None)
    if value.get("npi") is None:
        value.pop("npi", None)
    if "schedule" in value:
        value["schedule"]["tasks"] = sorted(
            value["schedule"]["tasks"], key=lambda task: task["key"]
        )
        for task in value["schedule"]["tasks"]:
            task["depends_on"] = sorted(task["depends_on"])
    return value


def preview_view(s, ctx, command, product, payload):
    prepared = validate(s, ctx, command, product, payload)
    project, link, _ = _project(s, ctx, product.id, payload.project_id, write=True)
    if payload.draft:
        plan_input, forecast, metadata, basis = prepared.draft_inputs
        input_snapshot = plan_input.model_dump(mode="json")
        input_snapshot.update(
            npi={"basis": payload.draft.npi.model_dump(mode="json"), "checked": metadata},
            calendar_basis=basis,
        )
        forecast["calendar_basis"] = basis
        proposal = PlanProposal(
            base_plan_id=payload.draft.base_plan_id,
            reason=payload.draft.reason,
            resource_demands=[
                item.model_dump(mode="json") for item in payload.draft.resource_demands
            ],
            forecast=forecast,
            input_snapshot=input_snapshot,
            revision=0,
        )
    else:
        proposal = _proposal(s, ctx, product.id, payload)
    from .resources import analyze, compare

    current = s.get(PlanRevision, project.current_plan_id) if project.current_plan_id else None
    activate_work = bool(
        payload.draft.activate_work
        if payload.draft
        else proposal.input_snapshot.get("activate_work", False)
    )
    recipient_id = (
        payload.draft.execution_recipient_id
        if payload.draft
        else proposal.input_snapshot.get("execution_recipient_id")
    )
    from .npi.execution import recipient

    return {
        "comparison": compare(current.forecast if current else None, proposal.forecast),
        "resources": analyze(
            s, ctx, product.id, project, proposal.forecast, proposal.resource_demands
        ),
        "base_plan_id": str(proposal.base_plan_id) if proposal.base_plan_id else None,
        "operation": command.operation,
        "project_id": str(project.id),
        "name": project.name,
        "project_revision": project.revision,
        "current_plan_id": str(project.current_plan_id) if project.current_plan_id else None,
        "proposal_id": str(proposal.id) if proposal.id else None,
        "proposal_revision": proposal.revision,
        "definition_id": str(link.definition_id),
        "input_snapshot": proposal.input_snapshot,
        "framework_upgrade": (proposal.input_snapshot.get("npi") or {})
        .get("checked", {})
        .get("framework_upgrade"),
        "activate_work": activate_work,
        "execution_recipient": recipient(s, ctx, project, UUID(str(recipient_id)))
        if recipient_id
        else None,
        "reason": proposal.reason,
        "forecast": proposal.forecast,
        "effect": (
            # P258 / D858 step 2c: adopting a plan makes each plan item a task.
            (
                "为计划里的每一项建立任务，带排期和计划完成日作截止日期"
                "（后续阶段的任务在本阶段门禁通过后才能开始），按所示框架采用阶段路径；"
                if activate_work
                and ((proposal.input_snapshot.get("npi") or {}).get("checked") or {}).get(
                    "activation_mode"
                )
                == "stage_gated"
                else "为计划里的每一项建立任务，带排期和计划完成日作截止日期，"
                "按所示框架采用阶段路径；"
                if activate_work
                else "为计划里新增的每一项建立任务，带排期和计划完成日作截止日期；"
                if "npi" not in proposal.input_snapshot
                else ""
            )
            + (
                "按当前无歧义角色分派新建任务，等待受派人开始；"
                if recipient_id and activate_work
                else "固定所示成果接收人，供后续分派核对；"
                if recipient_id
                else ""
            )
            + "生成新的计划版本；"
            "保留历史计划、已有任务、基线与实绩，"
            "不改动实际预约。"
        ),
    }


def create_project(
    s,
    ctx,
    product,
    *,
    owner_id,
    name,
    purpose,
    scope,
    visibility,
    definition_id,
    definition_revision,
    project_id,
    decision,
    variant_id=None,
):
    from pdos_next.domain.categories.preproject.models import (
        Proposal,
        ProposalDecision,
        ProposalSubmission,
    )
    from pdos_next.domain.categories.products.service import require_creation
    from pdos_next.domain.categories.products.variant_models import Variant

    if decision is None or not project_id or not getattr(decision, "id", None):
        raise DomainError("NAMED_DECISION_REQUIRED", "项目只随实际立项批准建立。", 403)
    decision = s.get(ProposalDecision, decision.id, populate_existing=True)
    if decision is None:
        raise DomainError("NAMED_DECISION_REQUIRED", "实际立项决定不可用。", 403)
    require_creation(s, ctx, product_id=product.id, decision=decision)
    product = s.get(Product, product.id, populate_existing=True)
    proposal = s.get(Proposal, decision.proposal_id, populate_existing=True)
    submission = s.get(ProposalSubmission, decision.submission_id, populate_existing=True)
    if (
        not product
        or product.tenant_id != ctx.tenant_id
        or product.category_id != ctx.category_id
        or not proposal
        or proposal.tenant_id != ctx.tenant_id
        or proposal.category_id != ctx.category_id
        or proposal.owner_id != decision.owner_id
        or not submission
        or submission.tenant_id != ctx.tenant_id
        or submission.category_id != ctx.category_id
        or submission.proposal_id != proposal.id
        or proposal.current_submission_id != submission.id
        or submission.owner_id != decision.owner_id
        or str(submission.reviewer_id)
        != decision.signer_grant_snapshot.get("on_behalf_of", str(decision.decided_by))
        or decision.review_digest != submission.document_digest
        or project_id != decision.created_project_id
        or definition_id != decision.created_definition_id
        or owner_id != decision.project_owner_id
        or variant_id != decision.created_variant_id
        or name != decision.creation["project_name"]
        or purpose != proposal.brief
        or scope != proposal.brief
        or visibility != proposal.effective_visibility
    ):
        raise DomainError("FORBIDDEN_SCOPE", "项目须准确对应本次立项决定及固定立项书。", 403)
    # G0 seals with SQL after assembling children; refresh the identity-map row
    # so checks use the actual stored seal and provenance, not its prior draft.
    definition = s.get(DefinitionRevision, definition_id, populate_existing=True)
    if (
        not definition
        or definition.tenant_id != ctx.tenant_id
        or definition.category_id != ctx.category_id
        or definition.product_id != product.id
        or definition_revision != 1
        or definition.revision != 1
        or not definition.sealed
        or definition.status != "draft"
        or definition.variant_id != variant_id
        or definition.g0_decision_id != decision.id
        or definition.source_proposal_id != proposal.id
        or definition.source_submission_id != submission.id
        or definition.source_proposal_revision != submission.revision
        or definition.owner_id != proposal.owner_id
        or definition.visibility != visibility
    ):
        raise DomainError("SOURCE_UNAVAILABLE", "项目须固定本次立项封存的型号定义 v1。")
    if variant_id is not None:
        variant = s.get(Variant, variant_id, populate_existing=True)
        if (
            not variant
            or variant.tenant_id != ctx.tenant_id
            or variant.category_id != ctx.category_id
            or variant.product_id != product.id
            or variant.g0_decision_id != decision.id
        ):
            raise DomainError("SOURCE_UNAVAILABLE", "项目变体须属于本次立项结果。")
    trigger_type = (
        "parent_product"
        if proposal.baseline_product_id is not None
        else "customer_request"
        if proposal.entry_kind == "customer_request"
        else "proposal"
    )
    from .npi.catalog import effective

    kind = "derivative" if trigger_type == "parent_product" else "new_product"
    framework = effective(s, ctx, kind)
    trigger_id = proposal.baseline_product_id or proposal.id
    project = Project(
        id=project_id,
        tenant_id=ctx.tenant_id,
        product_id=product.id,
        owner_id=owner_id,
        name=name,
        purpose=purpose,
        scope=scope,
        visibility=visibility,
        g0_decision_id=decision.id,
        trigger_type=trigger_type,
        trigger_id=trigger_id,
        framework_id=framework.id if framework else None,
    )
    s.add(project)
    s.flush([project])
    s.add(
        ProjectProductLink(
            tenant_id=ctx.tenant_id,
            product_id=product.id,
            variant_id=variant_id,
            project_id=project.id,
            definition_id=definition_id,
            definition_revision=definition_revision,
            scope=scope,
        )
    )
    s.flush()
    return project


def _save_proposal(s, ctx, product, project, payload, value):
    schedule_input, forecast, metadata, basis = value
    fixed_input = schedule_input.model_dump(mode="json")
    if payload.activate_work:
        fixed_input["activate_work"] = True
    if payload.execution_recipient_id:
        fixed_input["execution_recipient_id"] = str(payload.execution_recipient_id)
    if metadata:
        fixed_input.update(
            npi={"basis": payload.npi.model_dump(mode="json"), "checked": metadata},
            calendar_basis=basis,
        )
        forecast["calendar_basis"] = basis
    calendar = fixed_input["calendar"]
    calendar["timezone_rules_sha256"] = forecast["calendar_ref"]["timezone_rules_sha256"]
    calendar["working_weekdays"] = sorted(calendar["working_weekdays"])
    calendar["holidays"] = sorted(calendar["holidays"])
    if "makeup_workdays" in calendar:
        calendar["makeup_workdays"] = sorted(calendar["makeup_workdays"])
    calendar["intervals"] = sorted(calendar["intervals"], key=lambda item: item["start_minute"])
    for previous in s.scalars(select(PlanProposal).where(PlanProposal.project_id == project.id)):
        old = previous.input_snapshot["calendar"]
        if (old["key"], old["version"]) == (calendar["key"], calendar["version"]):
            if old != calendar:
                raise DomainError(
                    "VERSION_CONFLICT", "这个日历版本已固定；修改工作日或时段须使用新版本。"
                )
    revision = (
        s.scalar(
            select(func.max(PlanProposal.revision)).where(
                PlanProposal.project_id == project.id,
            )
        )
        or 0
    )
    proposal = PlanProposal(
        tenant_id=ctx.tenant_id,
        product_id=product.id,
        project_id=project.id,
        project_revision=project.revision,
        revision=revision + 1,
        owner_id=ctx.requester_id,
        visibility=project.visibility,
        input_snapshot=fixed_input,
        base_plan_id=payload.base_plan_id,
        resource_demands=[d.model_dump(mode="json") for d in payload.resource_demands],
        forecast=forecast,
        reason=payload.reason,
    )
    return proposal


def apply_validated(s, ctx, command, product, payload, value):
    project, _, _ = _project(s, ctx, product.id, payload.project_id, write=True)
    if project.revision != payload.expected_project_revision:
        raise DomainError("VERSION_CONFLICT", "项目已变化，请重新查看实际范围。")
    if isinstance(payload, PlanProposePayload):
        proposal = _save_proposal(s, ctx, product, project, payload, value.draft_inputs)
        return proposal, "plan_proposal", project.visibility
    if payload.draft:
        proposal = _save_proposal(s, ctx, product, project, payload.draft, value.draft_inputs)
        s.add(proposal)
        s.flush([proposal])
    else:
        proposal = _proposal(s, ctx, product.id, payload)
    if (
        proposal.project_revision != project.revision
        or proposal.base_plan_id != project.current_plan_id
    ):
        raise DomainError("VERSION_CONFLICT", "计划候选针对的项目版本已经过期。")
    from .resources import validate_demands
    from .schemas import ResourceDemand

    validate_demands(
        s,
        ctx,
        product.id,
        project.id,
        [ResourceDemand.model_validate(d) for d in proposal.resource_demands],
    )
    plan = PlanRevision(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        product_id=product.id,
        project_id=project.id,
        proposal_id=proposal.id,
        owner_id=ctx.requester_id,
        revision=s.scalar(
            select(func.coalesce(func.max(PlanRevision.revision), 0)).where(
                PlanRevision.tenant_id == ctx.tenant_id,
                PlanRevision.project_id == project.id,
            )
        )
        + 1,
        visibility=project.visibility,
        forecast=proposal.forecast,
    )
    s.add(plan)
    s.flush()
    packages = {
        discipline: ProjectWorkPackage(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            product_id=product.id,
            project_id=project.id,
            plan_id=plan.id,
            discipline=discipline,
        )
        for discipline in ("engineering", "npi")
    }
    s.add_all(packages.values())
    s.flush()
    from .npi.task_details import fixed as fixed_task_details

    npi = proposal.input_snapshot.get("npi")
    task_details = fixed_task_details(proposal)
    tasks = {
        item["key"]: ProjectTask(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            product_id=product.id,
            project_id=project.id,
            plan_id=plan.id,
            work_package_id=packages[item["discipline"]].id,
            key=item["key"],
            title=item["title"],
            forecast=item | task_details.get(item["key"], {}),
        )
        for item in proposal.forecast["tasks"]
    }
    s.add_all(tasks.values())
    s.flush()
    s.add_all(
        [
            TaskDependency(
                tenant_id=ctx.tenant_id,
                product_id=product.id,
                project_id=project.id,
                plan_id=plan.id,
                task_id=tasks[item["key"]].id,
                predecessor_id=tasks[predecessor].id,
            )
            for item in proposal.forecast["tasks"]
            for predecessor in item["depends_on"]
        ]
    )
    project.current_plan_id = plan.id
    project.revision += 1
    plan.confirmation_id = value.confirmation_id
    upgrade = npi["checked"].get("framework_upgrade") if npi else None
    if upgrade:
        if value.confirmation_id is None or ctx.agent_run_id:
            raise DomainError("CONFIRMATION_REQUIRED", "框架升级须由项目负责人确认。")
        project.framework_id = UUID(upgrade["to"]["id"])
    if ctx.agent_run_id:
        plan.action_result = {
            "npi_write_tier": "T0",
            "project_revision": project.revision,
            "plan_tasks": [
                {"id": str(task.id), "revision": plan.revision, "key": task.key}
                for task in tasks.values()
            ],
            "role_exceptions": npi["checked"]["role_exceptions"],
            "execution_recipient_id": proposal.input_snapshot.get("execution_recipient_id"),
        }
    plan.action_result = {
        **getattr(plan, "action_result", {}),
        "project_id": str(project.id),
        "proposal_id": str(proposal.id),
        **({"framework_upgrade": upgrade} if upgrade else {}),
        **(
            {"calendar_basis": proposal.input_snapshot["calendar_basis"]}
            if "calendar_basis" in proposal.input_snapshot
            else {}
        ),
        "work_package_ids": [str(package.id) for package in packages.values()],
        "task_ids": [str(task.id) for task in tasks.values()],
    }
    if npi and not ctx.agent_run_id:
        from types import SimpleNamespace

        from .npi.origins import candidate, metadata

        origin = candidate(s, ctx, project, command)
        if origin is not None:
            plan.candidate_origin = origin
            plan.candidate_adoption_id = uuid4()
            plan.prepared_by_run_id = origin[1].id
            plan.action_result.update(metadata(
                SimpleNamespace(id=plan.candidate_adoption_id),
                origin[1].writer_id, ctx.requester_id,
            ))
    return plan, "plan_revision", project.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    if command.operation != "work.plan.apply":
        return
    proposal = s.get(PlanProposal, subject.proposal_id)
    if ctx.agent_run_id:
        from .npi.candidate import record_applied

        record_applied(s, ctx, command, proposal, receipt)
    from .npi.origins import finalize

    adoption = finalize(s, ctx, subject, receipt)
    if proposal.input_snapshot.get("activate_work"):
        from .npi.execution import activate

        activate(s, ctx, command, product, subject, proposal, adoption=adoption, new_plan=True)
    elif "npi" not in proposal.input_snapshot and not ctx.agent_run_id:
        _plan_items_as_tasks(s, ctx, command, product, subject, proposal)
    if not ctx.agent_run_id:
        _customer_sample_signoff(s, ctx, product, subject, proposal)


SIGNOFF_TITLE = "客户确认样（签样）"


def _customer_sample_signoff(s, ctx, product, plan, proposal):
    """D811 B4: a project born from a customer request carries a customer sign-off node.

    Decided by the project's origin (the approved 立项书 was a customer request), not by an
    NPI applicability condition: those read the definition, and an unanswered one counts as
    applicable, which would add the node to every project. Created once, on the first plan
    adoption; its identity is derived from the project, so later adoptions find it."""
    from uuid import uuid5

    from pdos_next.core.contracts import Command
    from pdos_next.core.service import execute
    from pdos_next.domain.projects.work.models import WorkTaskVersion

    project = s.get(Project, plan.project_id)
    if project is None or project.trigger_type != "customer_request":
        return
    identity = uuid5(project.id, "customer-sample-signoff")
    if s.scalar(
        select(WorkTaskVersion.id).where(
            WorkTaskVersion.tenant_id == ctx.tenant_id, WorkTaskVersion.command_id == identity
        )
    ):
        return
    execute(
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
                "plan_task": None,
                "title": SIGNOFF_TITLE,
                "goal": "请客户确认样品并签样，留存签样记录。",
                "outcomes": [{"key": "signed_sample", "text": "客户签样记录", "required": True}],
                "reason": "客户需求立项的项目带客户确认样节点",
                "sources": [],
                "schedule": {"discipline": "customer"},
            },
        ),
    )


def _plan_items_as_tasks(s, ctx, parent, product, plan, proposal):
    """P258 / D858 step 2c: adopting a plan makes every new plan item a task.

    Each carries the item's place in the plan as its own schedule (predecessors as task ids,
    created first) and the item's planned finish as its due date. Items already done as a task
    in an earlier plan revision (same key) keep that task."""
    from uuid import UUID, uuid5

    from pdos_next.core.contracts import Command
    from pdos_next.core.service import execute
    from pdos_next.domain.projects.work.owner import current_task_query

    project = s.get(Project, plan.project_id)
    items = {
        row.key: row
        for row in s.scalars(
            select(ProjectTask).where(
                ProjectTask.tenant_id == ctx.tenant_id,
                ProjectTask.project_id == project.id,
                ProjectTask.plan_id == plan.id,
            )
        )
    }
    keys_by_item = dict(
        s.execute(
            select(ProjectTask.id, ProjectTask.key).where(
                ProjectTask.tenant_id == ctx.tenant_id, ProjectTask.project_id == project.id
            )
        ).all()
    )
    task_of_key = {}
    for row in s.scalars(current_task_query(ctx.tenant_id, project.id)):
        ref = (row.body or {}).get("plan_task")
        if row.state != "cancelled" and ref and UUID(ref["id"]) in keys_by_item:
            task_of_key.setdefault(keys_by_item[UUID(ref["id"])], row.task_id)
    pending = {key: item for key, item in items.items() if key not in task_of_key}
    while pending:
        ready = sorted(
            key
            for key, item in pending.items()
            if all(pred not in pending for pred in item.forecast.get("depends_on", ()))
        ) or sorted(pending)
        for key in ready:
            item = pending.pop(key)
            forecast = item.forecast
            goal = forecast.get("deliverable") or item.title
            schedule = {
                "discipline": forecast.get("discipline"),
                "depends_on": [
                    str(task_of_key[pred])
                    for pred in forecast.get("depends_on", ())
                    if pred in task_of_key
                ],
                "duration_min_minutes": forecast.get("duration_min_minutes"),
                "duration_max_minutes": forecast.get("duration_max_minutes"),
                "estimate_source": forecast.get("estimate_source"),
                "not_before": forecast.get("not_before"),
            }
            identity = uuid5(parent.command_id, "plan-item-task:" + key)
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
                        "plan_task": {"id": str(item.id), "revision": plan.revision},
                        "title": item.title,
                        "goal": goal,
                        "outcomes": [{"key": "deliverable", "text": goal, "required": True}],
                        "reason": proposal.reason,
                        "sources": [],
                        **(
                            {"due_at": forecast["latest_finish"]}
                            if forecast.get("latest_finish")
                            else {}
                        ),
                        "schedule": {
                            name: value
                            for name, value in schedule.items()
                            if value not in (None, [], "")
                        },
                    },
                ),
            )
            task_of_key[key] = UUID(created["result"]["task_id"])


def list_projects(s, ctx, product_id, *, project_id=None):
    from pdos_next.core.service import require_access

    require_access(s, ctx, product_id)
    query = select(Project).where(
        Project.product_id == product_id, Project.trigger_type.is_distinct_from("sustaining")
    )
    if project_id is not None:
        query = query.where(Project.id == project_id)
    rows = s.scalars(query.order_by(Project.created_at.desc()).limit(101)).all()
    if project_id is not None and not rows:
        raise DomainError("NOT_FOUND", "当前项目不可读，请核对范围和权限。", 404)
    page_rows = rows[:100]
    page_project_ids = [row.id for row in page_rows]
    held = daily_work.by_project(s, ctx, page_project_ids, product_id)
    plan_ids = [row.current_plan_id for row in page_rows if row.current_plan_id]
    plans_by_id = (
        {
            plan.id: plan
            for plan in s.scalars(
                select(PlanRevision).where(PlanRevision.id.in_(plan_ids))
            )
        }
        if plan_ids
        else {}
    )
    tasks_by_plan: dict[UUID, list[ProjectTask]] = {}
    packages_by_plan: dict[UUID, list[ProjectWorkPackage]] = {}
    if plans_by_id:
        for task in s.scalars(
            select(ProjectTask).where(ProjectTask.plan_id.in_(plans_by_id))
        ):
            tasks_by_plan.setdefault(task.plan_id, []).append(task)
        for package in s.scalars(
            select(ProjectWorkPackage).where(ProjectWorkPackage.plan_id.in_(plans_by_id))
        ):
            packages_by_plan.setdefault(package.plan_id, []).append(package)
    proposals_by_project: dict[UUID, list[PlanProposal]] = {}
    proposals_by_id: dict[UUID, PlanProposal] = {}
    if page_project_ids:
        for prop in s.scalars(
            select(PlanProposal)
            .where(PlanProposal.project_id.in_(page_project_ids))
            .order_by(PlanProposal.project_id, PlanProposal.revision.desc())
        ):
            proposals_by_id[prop.id] = prop
            bucket = proposals_by_project.setdefault(prop.project_id, [])
            if len(bucket) < 100:
                bucket.append(prop)
    missing_applied = {
        plan.proposal_id
        for plan in plans_by_id.values()
        if plan.proposal_id not in proposals_by_id
    }
    if missing_applied:
        for prop in s.scalars(
            select(PlanProposal).where(PlanProposal.id.in_(missing_applied))
        ):
            proposals_by_id[prop.id] = prop

    from pdos_next.domain.projects.governance.projection import summary as governance_summary

    from .npi.task_details import fixed as fixed_task_details
    from .resources import lineage

    items, unavailable = [], 0
    for row in page_rows:
        try:
            _, link, definition = _project(s, ctx, product_id, row.id)
        except DomainError as error:
            if project_id is not None or error.code != "SOURCE_UNAVAILABLE":
                raise
            unavailable += 1
            continue
        proposals = proposals_by_project.get(row.id, [])
        plan = plans_by_id.get(row.current_plan_id) if row.current_plan_id else None
        if project_id is not None and row.current_plan_id and plan is None:
            raise DomainError("SOURCE_UNAVAILABLE", "当前计划暂不可读，请核对权限后刷新。", 403)
        current_tasks = tasks_by_plan.get(plan.id, []) if plan else []
        task_lineage = lineage(s, row.id, current_tasks)
        applied_proposal = proposals_by_id.get(plan.proposal_id) if plan else None
        display_details = fixed_task_details(applied_proposal) if applied_proposal else {}
        items.append(
            {
                "id": str(row.id),
                "name": row.name,
                "purpose": row.purpose,
                "scope": row.scope,
                "owner_id": str(row.owner_id),
                "visibility": row.visibility,
                "revision": row.revision,
                "status": row.status,
                "governance": governance_summary(s, ctx, row),
                "can_create_build": row.owner_id == ctx.requester_id
                or bool(held.get(row.id, set()) & daily_work.BUILD),
                "definition": {
                    key: definition[key]
                    for key in ("id", "title", "revision", "status", "source_status")
                },
                "required_source_read_set": list(
                    {
                        ref["artifact_id"]: {
                            "artifact_id": ref["artifact_id"],
                            "expected_revision": ref["expected_revision"],
                        }
                        for ref in definition["sources"]
                    }.values()
                ),
                "proposals": [
                    {
                        "id": str(p.id),
                        "revision": p.revision,
                        "reason": p.reason,
                        "forecast": p.forecast,
                        "input_snapshot": p.input_snapshot,
                        "project_revision": p.project_revision,
                        "base_plan_id": str(p.base_plan_id) if p.base_plan_id else None,
                        "resource_demands": p.resource_demands,
                    }
                    for p in proposals
                ],
                "plan": {
                    "id": str(plan.id),
                    "revision": plan.revision,
                    "status": plan.status,
                    "proposal_id": str(plan.proposal_id),
                    "input_snapshot": applied_proposal.input_snapshot,
                    "resource_demands": applied_proposal.resource_demands,
                    "forecast": plan.forecast,
                }
                if plan
                else None,
                "timeline": {
                    "baseline": None,
                    "forecast": plan.forecast if plan else None,
                    "commitment": None,
                    "actual": None,
                },
                "work_packages": [
                    {"id": str(package.id), "discipline": package.discipline}
                    for package in packages_by_plan.get(plan.id, [])
                ]
                if plan
                else [],
                "tasks": [
                    {
                        "id": str(task.id),
                        "key": task.key,
                        "lineage_ids": task_lineage[task.key],
                        "work_package_id": str(task.work_package_id),
                        "forecast": task.forecast | display_details.get(task.key, {}),
                    }
                    for task in current_tasks
                ]
                if plan
                else [],
                "source_status": definition["source_status"],
                "created_at": row.created_at.isoformat(),
            }
        )
    return {"items": items, "has_more": len(rows) > 100, "unavailable_count": unavailable}
