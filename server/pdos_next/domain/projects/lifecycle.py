"""Named project handover and close. Retain original issue versions and their evidence."""

from uuid import UUID, uuid5

from sqlalchemy import func, or_, select, text

from pdos_next.core.models import Principal, Receipt
from pdos_next.domain.categories.preproject.access import human, member
from pdos_next.domain.change.execution.models import ChangeCurrent, ChangeRequestVersion
from pdos_next.domain.my_work.notifications.service import emit
from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion
from pdos_next.domain.quality.field_feedback.models import (
    FieldFeedbackCurrent,
    FieldFeedbackVersion,
)

from .external_wait.models import ExternalWaitCurrent, ExternalWaitVersion
from .lifecycle_schemas import CLOSE, OPEN, TRANSFER
from .models import Project
from .tracking import fold_issues
from .work.models import WorkTaskCurrent, WorkTaskVersion
from .work.owner import project as scoped_project
from .work.rules import require


def home(s, ctx, pid):
    return s.scalar(
        select(Project).where(
            Project.tenant_id == ctx.tenant_id,
            Project.category_id == ctx.category_id,
            Project.product_id == pid,
            Project.trigger_type == "sustaining",
        )
    )


def ensure_home(s, ctx, product):
    found = home(s, ctx, product.id)
    if found:
        return found
    row = Project(
        id=uuid5(product.id, "model-sustaining"),
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        owner_id=product.owner_id,
        visibility=product.visibility,
        name=f"{product.name} · 持续工程",
        purpose="承接现场反馈、质量问题、纠正措施与工程变更。",
        scope="型号持续工程",
        status="active",
        revision=1,
        trigger_type="sustaining",
        trigger_id=product.id,
    )
    s.add(row)
    s.flush([row])
    return row


def inventory(s, ctx, project):
    result = []

    def add(kind, identity, revision, title):
        result.append({"kind": kind, "id": str(identity), "revision": revision, "title": title})

    for pointer, version, kind, key, states in (
        (WorkTaskCurrent, WorkTaskVersion, "task", "task_id", ("completed", "cancelled")),
        (ExternalWaitCurrent, ExternalWaitVersion, "wait", "wait_id", ("closed",)),
    ):
        rows = s.scalars(
            select(version)
            .join(pointer, pointer.version_id == version.id)
            .where(
                pointer.tenant_id == ctx.tenant_id,
                pointer.project_id == project.id,
                pointer.state.not_in(states),
            )
        )
        for row in rows:
            add(kind, getattr(row, key), row.revision, row.body["title"])
    for item in fold_issues(s, ctx, [project.id]):
        if item["status"] == "open":
            add("issue", item["id"], 1 + len(item["history"]), item["description"])
    issues = s.scalars(
        select(QualityIssueVersion)
        .join(QualityIssueCurrent, QualityIssueCurrent.issue_version_id == QualityIssueVersion.id)
        .where(
            QualityIssueVersion.tenant_id == ctx.tenant_id,
            QualityIssueVersion.project_id == project.id,
            QualityIssueVersion.status.not_in(("closed", "merged")),
        )
    )
    for row in issues:
        snap = row.issue_snapshot
        if snap.get("merged_into"):
            continue
        add("quality_issue", row.issue_id, row.revision, snap["title"])
        if capa := snap.get("capa"):
            add("capa", capa["id"], row.revision, snap["title"])
            result[-1]["issue_id"] = str(row.issue_id)
    changes = s.scalars(
        select(ChangeRequestVersion)
        .join(ChangeCurrent, ChangeCurrent.version_id == ChangeRequestVersion.id)
        .where(
            ChangeRequestVersion.tenant_id == ctx.tenant_id,
            ChangeRequestVersion.project_id == project.id,
            ChangeRequestVersion.status.not_in(("closed", "withdrawn", "voided")),
        )
    )
    for row in changes:
        add("ecn", row.change_id, row.revision, row.request_snapshot.get("title", "工程变更"))
    return sorted(result, key=lambda x: (x["kind"], x["id"]))


def close_blockers(s, ctx, project):
    if project.status != "active" or project.trigger_type == "sustaining":
        return []
    rows = s.execute(
        text("SELECT * FROM project_close_execution_blockers(:t,:p) ORDER BY kind,title,id"),
        {"t": ctx.tenant_id, "p": project.id},
    ).mappings()
    blockers = [dict(row) for row in rows]
    if project.owner_id == ctx.actor_id and len(blockers) < s.scalar(
        select(func.project_close_execution_count(ctx.tenant_id, project.id))
    ):
        blockers.append({"kind": "restricted"})
    return blockers


def require_execution_ended(s, ctx, project):
    reasons = []
    for row in close_blockers(s, ctx, project):
        if row["kind"] == "build":
            reasons.append(f"请先结束试制「{row['title']}」（{row['id']}）")
        elif row["kind"] == "test_run":
            reasons.append(f"请先完成或作废测试「{row['title']}」（{row['id']}）")
        else:
            reasons.append("仍有不可见的试制或测试，请联系相关负责人结束试制、完成或作废测试")
    require(not reasons, "项目暂不能关闭。" + "。".join(reasons))


def close_receipts(s, ctx, pid):
    return s.scalars(
        select(Receipt).where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.category_id == ctx.category_id,
            Receipt.product_id == pid,
            Receipt.operation == CLOSE,
        )
    )


def close_receipt(s, ctx, project):
    return s.scalar(
        select(Receipt).where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.category_id == ctx.category_id,
            Receipt.product_id == project.product_id,
            Receipt.subject_id == project.id,
            Receipt.operation == CLOSE,
        )
    )


def closed_item_dispositions(s, ctx, project, kind):
    if project.status != "closed":
        return {}
    receipt = close_receipt(s, ctx, project)
    if not receipt:
        return {}
    return {
        d["id"]: {
            **d,
            "receipt_id": str(receipt.id),
            "sustaining_project_id": receipt.result["sustaining_project_id"],
            "recorded_at": receipt.created_at.isoformat(),
            "actor_id": str(receipt.actor_id),
        }
        for d in receipt.result["dispositions"]
        if d["kind"] == kind
    }


def continuation(s, ctx, project, kind, identity):
    """Resolve the accepted close decision for one retained native identity."""
    receipt = close_receipt(s, ctx, project)
    decisions = receipt.result["dispositions"] if receipt else ()
    decision = next((d for d in decisions if d["kind"] == kind and d["id"] == str(identity)), None)
    require(
        decision is not None and decision["action"] != "cancel",
        "项目已关闭，此事项没有可继续办理的移交。",
        "INVALID_STATE",
    )
    return decision, UUID(receipt.result["sustaining_project_id"])


def continuing_scope(s, ctx, project, kind, identity):
    return (
        continuation(s, ctx, project, kind, identity)[1]
        if project.status == "closed"
        else project.id
    )


def professional_scope(s, ctx, origin_id, kind, identity):
    project = s.get(Project, origin_id)
    if project and project.status == "closed":
        return continuing_scope(s, ctx, project, kind, identity)
    return origin_id


def sustaining_view(s, ctx, product):
    row = home(s, ctx, product.id)
    if not row:
        return {"project_id": None, "items": []}
    items = inventory(s, ctx, row)
    for receipt in close_receipts(s, ctx, product.id):
        origin = s.get(Project, receipt.subject_id)
        if not origin:
            continue
        dispositions = {
            (d["kind"], d["id"]): d
            for d in receipt.result["dispositions"]
            if d["action"] != "cancel"
        }
        for item in inventory(s, ctx, origin):
            if disposition := dispositions.get((item["kind"], item["id"])):
                items.append(
                    {
                        **disposition,
                        **item,
                        "source_project_id": str(origin.id),
                        "receipt_id": str(receipt.id),
                    }
                )
    assignees = {UUID(i["follow_up_owner_id"]) for i in items if i.get("follow_up_owner_id")}
    if assignees:
        names = dict(
            s.execute(
                select(Principal.id, Principal.name).where(
                    Principal.tenant_id == ctx.tenant_id, Principal.id.in_(assignees)
                )
            ).all()
        )
        for item in items:
            if assignee := item.get("follow_up_owner_id"):
                item["follow_up_owner_name"] = names.get(UUID(assignee))
    feedback = s.scalars(
        select(FieldFeedbackVersion)
        .join(FieldFeedbackCurrent, FieldFeedbackCurrent.version_id == FieldFeedbackVersion.id)
        .where(
            FieldFeedbackCurrent.tenant_id == ctx.tenant_id,
            FieldFeedbackCurrent.product_id == product.id,
            or_(
                FieldFeedbackCurrent.project_id.is_(None),
                FieldFeedbackCurrent.project_id == row.id,
                FieldFeedbackCurrent.project_id.in_(
                    select(Project.id).where(
                        Project.product_id == product.id, Project.status == "closed"
                    )
                ),
            ),
        )
    )
    for record in feedback:
        items.append(
            {
                "kind": "feedback",
                "id": str(record.feedback_id),
                "revision": record.revision,
                "title": record.body["title"],
            }
        )
    return {"project_id": str(row.id) if row else None, "items": items}


def validate(s, ctx, command, product, payload):
    human(s, ctx)
    require(product.revision == command.expected_revision, "型号版本已变化。", "VERSION_CONFLICT")
    if command.operation == OPEN:
        require(product.owner_id == ctx.actor_id, "由型号负责人开启售后。", "FORBIDDEN_SCOPE", 403)
        return None
    project = scoped_project(s, ctx, product.id, payload.project_id, lock=True)
    require(
        project.status == "active" and project.revision == payload.expected_project_revision,
        "项目状态或版本已变化。",
        "VERSION_CONFLICT",
    )
    require(project.owner_id == ctx.actor_id, "由项目负责人办理。", "FORBIDDEN_SCOPE", 403)
    if command.operation == TRANSFER:
        require(
            payload.new_owner_id != project.owner_id
            and member(s, ctx, payload.new_owner_id).can_write,
            "接手人须是另一位具备写权限的在职成员。",
            "FORBIDDEN_SCOPE",
            403,
        )
    else:
        require(project.trigger_type != "sustaining", "型号持续工程容器须可继续承接售后。")
        require_execution_ended(s, ctx, project)
        require(
            bool(payload.lessons) == bool(payload.lesson_sources),
            "结项经验须附可供知识候选使用的原件。",
            "MISSING_REQUIRED_EVIDENCE",
            422,
        )
        if payload.lessons:
            from pdos_next.domain.knowledge.provenance import direct_basis

            artifacts, private = direct_basis(
                s, ctx, product, payload.lesson_sources, command.source_read_set
            )
            require(
                all(a["product_id"] in (None, str(product.id)) for a in artifacts)
                and (not private or project.visibility == "private"),
                "结项评审引用的原文须属于当前品类或型号，并覆盖本项目的受众。",
                "FORBIDDEN_SCOPE",
                403,
            )
        items = inventory(s, ctx, project)
        expected = {(x["kind"], x["id"], x["revision"]) for x in items}
        given = {(x.kind, str(x.id), x.revision) for x in payload.dispositions}
        require(
            given == expected and len(given) == len(payload.dispositions),
            "请逐项处置当前版本的全部未结事项。",
            "VERSION_CONFLICT",
        )
        cancelled_issues = {
            str(d.id)
            for d in payload.dispositions
            if d.kind == "quality_issue" and d.action == "cancel"
        }
        retained_capas = {
            str(d.id) for d in payload.dispositions if d.kind == "capa" and d.action != "cancel"
        }
        require(
            not any(
                i["kind"] == "capa"
                and i["id"] in retained_capas
                and i["issue_id"] in cancelled_issues
                for i in items
            ),
            "仍需办理 CAPA 的质量问题须一并保留。",
            "INVALID_STATE",
        )
        for item in payload.dispositions:
            if item.follow_up_owner_id:
                require(
                    member(s, ctx, item.follow_up_owner_id).can_write
                    and s.scalar(
                        select(
                            func.notification_subject_open(
                                ctx.tenant_id,
                                item.follow_up_owner_id,
                                "project",
                                project.id,
                                project.id,
                            )
                        )
                    ),
                    "跟进人须具备品类写权限，并能查阅此项目的处置回执。",
                    "FORBIDDEN_SCOPE",
                    403,
                )
    return project


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"approval_token", "confirmation_token"})


def confirmation_subject(s, ctx, command, product, payload):
    return "product", product


def preview_view(s, ctx, command, product, payload):
    project = validate(s, ctx, command, product, payload)
    return {
        "before": {"owner_id": str(project.owner_id), "status": project.status} if project else {},
        "after": semantic(payload),
        "effect": command.operation,
    }


def apply_validated(s, ctx, command, product, payload, project):
    if command.operation == OPEN:
        project = ensure_home(s, ctx, product)
        project.action_result = {"project_id": str(project.id)}
    elif command.operation == TRANSFER:
        project.action_result = {
            "previous_owner_id": str(project.owner_id),
            "owner_id": str(payload.new_owner_id),
            "reason": payload.reason,
        }
        from .team.service import include_handover_members

        include_handover_members(
            s, ctx, project, payload.new_owner_id, uuid5(project.id, command.idempotency_key)
        )
        s.execute(
            select(
                func.transfer_project_team_owner(
                    ctx.tenant_id, project.id, project.revision, payload.new_owner_id
                )
            )
        )
        s.refresh(project, ["owner_id", "revision"])
    else:
        sustaining = ensure_home(s, ctx, product)
        project.status = "closed"
        project.revision += 1
        project.action_result = {
            "sustaining_project_id": str(sustaining.id),
            "dispositions": [x.model_dump(mode="json") for x in payload.dispositions],
            "lessons": list(payload.lessons),
            "lesson_sources": [ref.model_dump(mode="json") for ref in payload.lesson_sources],
            "reason": payload.reason,
        }
    return project, "project", project.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    if command.operation == TRANSFER:
        recipients = {ctx.requester_id, payload.new_owner_id}
        reason = "project.owner.transferred"
    elif command.operation == CLOSE:
        recipients = {d.follow_up_owner_id for d in payload.dispositions if d.follow_up_owner_id}
        reason = "project.close.follow_up"
    else:
        return
    for person in recipients:
        emit(
            s,
            ctx,
            person,
            "assigned",
            reason,
            project_id=subject.id,
            kind="project",
            subject_id=subject.id,
            latest={"receipt_id": str(receipt.id)},
        )


def knowledge_offers(s, ctx, project, receipt=None):
    """Build editable candidate payloads under the reader's current source audience."""
    if project.status != "closed":
        return []
    receipt = receipt or close_receipt(s, ctx, project)
    if not receipt:
        return []
    offers = []

    def offer(title, lesson, sources):
        offers.append(
            {
                "operation": "knowledge.candidate.create",
                "payload": {
                    "project_id": None,
                    "project_close_receipt_id": str(receipt.id),
                    "visibility": "private",
                    "title": title[:200],
                    "lesson": lesson,
                    "evidence_summary": "项目关闭评审保留的经验与依据",
                    "applicability_hypothesis": f"供{project.name}所属型号的后续开发复核",
                    "reason": "结项经验回流品类知识候选",
                    "sources": sources,
                },
            }
        )

    for lesson in receipt.result.get("lessons", ()):
        offer(project.name + " · 结项经验", lesson, receipt.result.get("lesson_sources", []))
    for item in fold_issues(s, ctx, [project.id]):
        if item["status"] == "closed" and item["closed_at"] <= receipt.created_at:
            offer(item["description"], item["resolution"], [])
    for row in s.scalars(
        select(QualityIssueVersion)
        .join(QualityIssueCurrent, QualityIssueCurrent.issue_version_id == QualityIssueVersion.id)
        .where(
            QualityIssueVersion.tenant_id == ctx.tenant_id,
            QualityIssueVersion.project_id == project.id,
            QualityIssueVersion.status == "closed",
            QualityIssueVersion.created_at <= receipt.created_at,
        )
    ):
        closure = row.issue_snapshot.get("closure") or {}
        offer(
            row.issue_snapshot["title"],
            closure.get("text") or row.reason,
            [x for x in row.sources if x.get("kind") == "artifact"],
        )
    return offers
