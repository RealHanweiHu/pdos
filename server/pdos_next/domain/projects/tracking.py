"""Named project observations and concept costs, independent of physical trial records."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from sqlalchemy import func, or_, select

from pdos_next.core.database import require_context
from pdos_next.core.models import Audit, Grant, Outbox, Receipt
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.categories.preproject.models import ProposalDecision
from pdos_next.domain.categories.preproject.views import read as read_proposal
from pdos_next.domain.projects.models import ProjectTrackingEntry as Entry
from pdos_next.domain.projects.team import daily_work
from pdos_next.domain.projects.team.models import ProjectMember
from pdos_next.domain.projects.work.owner import project as accessible_project
from pdos_next.errors import DomainError

Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
Text = Annotated[str, Field(min_length=1, max_length=2000)]


Severity = Literal["high", "medium", "low"]
DueDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class ReportIssue(StrictModel):
    kind: Literal["issue"]
    request_key: UUID
    # P258: one list, told apart by type. Earlier entries carry no type and read as "issue".
    type: Literal["issue", "risk"] = "issue"
    source: Literal["review", "tool_trial", "test", "customer", "supplier", "incoming", "other"]
    description: Text
    severity: Severity | None = Field(default=None, exclude_if=lambda v: v is None)
    assignee_id: UUID | None = None
    due_date: DueDate | None = None
    related_object: str | None = Field(default=None, max_length=200)


class UpdateIssue(StrictModel):
    """Only the fields sent are changed; an explicit null clears one."""

    kind: Literal["update"]
    request_key: UUID
    issue_id: UUID
    description: Text | None = None
    severity: Severity | None = None
    assignee_id: UUID | None = None
    due_date: DueDate | None = None

    @model_validator(mode="after")
    def changes_something(self):
        if not self.model_fields_set - {"kind", "request_key", "issue_id"}:
            raise ValueError("请至少修改一项。")
        if "description" in self.model_fields_set and self.description is None:
            raise ValueError("描述不能清空。")
        return self


class CloseIssue(StrictModel):
    kind: Literal["close"]
    request_key: UUID
    issue_id: UUID
    resolution: Text


class ReopenIssue(StrictModel):
    kind: Literal["reopen"]
    request_key: UUID
    issue_id: UUID
    reason: Text


class WithdrawIssue(StrictModel):
    """P292: the reporter takes back their own issue before anyone has followed it up.

    Not a close: the issue was recorded by mistake, so it leaves every list and count (it never
    counted as handled). Terminal; the entry and the reason stay in the log."""

    kind: Literal["withdraw"]
    request_key: UUID
    issue_id: UUID
    reason: Text


FOLLOW_UPS = ("update", "close", "reopen", "withdraw")
ISSUE_EVENTS = ("issue", *FOLLOW_UPS)


class ConceptCost(StrictModel):
    kind: Literal["cost"]
    request_key: UUID
    expected_revision: int = Field(ge=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    target: Money | None = None
    estimate: Money | None = None
    basis: Text
    # D848: whether these amounts include tax. A gap is only computed between amounts on the
    # same basis; omitted when unstated so earlier entries keep their exact body.
    includes_tax: bool | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def has_amount(self):
        if self.target is None and self.estimate is None:
            raise ValueError("请填写单件目标成本或当前估算。")
        return self


TrackingInput = Annotated[
    ReportIssue | UpdateIssue | CloseIssue | ReopenIssue | WithdrawIssue | ConceptCost,
    Field(discriminator="kind"),
]


def _member(s, ctx, project):
    return project.owner_id == ctx.requester_id or bool(
        s.scalar(
            select(ProjectMember.id).where(
                ProjectMember.tenant_id == ctx.tenant_id,
                ProjectMember.project_id == project.id,
                ProjectMember.principal_id == ctx.requester_id,
                ProjectMember.left_at.is_(None),
            )
        )
    )


def _entries(ctx, project_id):
    return select(Entry).where(Entry.tenant_id == ctx.tenant_id, Entry.project_id == project_id)


def _scope(s, ctx, product_id, project_id, *, lock=False):
    require_context(s, ctx)
    human(s, ctx)
    return accessible_project(s, ctx, product_id, project_id, lock=lock)


def _can_write(s, ctx):
    return bool(
        s.scalar(
            select(Grant.can_write).where(
                Grant.tenant_id == ctx.tenant_id,
                Grant.category_id == ctx.category_id,
                Grant.principal_id == ctx.requester_id,
            )
        )
    )


def fold_issues(s, ctx, project_ids):
    """P258: the project's issues and risks as one list, each with its current state.

    Logged issues and native G0 risks are both items; ``update``/``close``/``reopen`` events
    apply in the order they were recorded. Quality issues keep their own controlled lifecycle
    and are added by the readers that show them (``open_quality_query``)."""
    from pdos_next.domain.categories.preproject.models import ProjectOpenItem

    if not project_ids:
        return []
    items = {}
    for risk in s.scalars(
        select(ProjectOpenItem)
        .where(
            ProjectOpenItem.tenant_id == ctx.tenant_id,
            ProjectOpenItem.project_id.in_(project_ids),
            ProjectOpenItem.kind == "risk",
        )
        .order_by(ProjectOpenItem.created_at, ProjectOpenItem.id)
    ):
        items[risk.id] = {
            "id": risk.id,
            "project_id": risk.project_id,
            "type": "risk",
            "origin": "g0",
            "source": "g0",
            "description": "\n".join(part for part in (risk.title, risk.note) if part),
            "severity": None,
            "assignee_id": risk.owner_id,
            "due_date": risk.due_date.isoformat() if risk.due_date else None,
            "related_object": None,
            "created_at": risk.created_at,
            "reporter_id": None,
            "decision_id": risk.g0_decision_id,
            "named_owner_id": risk.owner_id,
        }
    events = s.scalars(
        select(Entry)
        .where(
            Entry.tenant_id == ctx.tenant_id,
            Entry.project_id.in_(project_ids),
            Entry.kind.in_(ISSUE_EVENTS),
        )
        .order_by(Entry.created_at, Entry.id)
    ).all()
    for entry in events:
        if entry.kind == "issue":
            body = entry.body
            items[entry.id] = {
                "id": entry.id,
                "project_id": entry.project_id,
                "type": body.get("type", "issue"),
                "origin": "logged",
                "source": body["source"],
                "description": body["description"],
                "severity": body.get("severity"),
                "assignee_id": UUID(body["assignee_id"]) if body.get("assignee_id") else None,
                "due_date": body.get("due_date"),
                "related_object": body.get("related_object"),
                "created_at": entry.created_at,
                "reporter_id": entry.actor_id,
            }
    for item in items.values():
        item.update(
            status="open",
            resolution=None,
            closed_at=None,
            closed_by_id=None,
            reopened=0,
            updated_at=item["created_at"],
            history=[],
        )
    withdrawn = set()
    for entry in events:
        if entry.kind == "issue":
            continue
        if entry.kind == "withdraw":
            # P292: recorded by mistake and taken back by its reporter; it leaves every list.
            withdrawn.add(entry.issue_id)
            continue
        item = items.get(entry.issue_id or entry.open_item_id)
        if item is None:
            continue
        body = entry.body
        item["updated_at"] = entry.created_at
        item["history"].append(
            {"kind": entry.kind, "at": entry.created_at, "by_id": entry.actor_id, "body": body}
        )
        if entry.kind == "update":
            for field in ("description", "severity", "due_date"):
                if field in body:
                    item[field] = body[field]
            if "assignee_id" in body:
                item["assignee_id"] = UUID(body["assignee_id"]) if body["assignee_id"] else None
        elif entry.kind == "close":
            item.update(
                status="closed",
                resolution=body["resolution"],
                closed_at=entry.created_at,
                closed_by_id=entry.actor_id,
            )
        else:
            item.update(
                status="open",
                resolution=None,
                closed_at=None,
                closed_by_id=None,
                reopened=item["reopened"] + 1,
            )
    return sorted(
        (item for key, item in items.items() if key not in withdrawn),
        key=lambda item: (item["created_at"], str(item["id"])),
        reverse=True,
    )


def issues(s, ctx, product_id, project_id):
    project = _scope(s, ctx, product_id, project_id)
    found = fold_issues(s, ctx, [project.id])
    # P225 keeps who reported and who closed; a closed issue is read only in this list,
    # so the names are shown here and not just stored.
    from pdos_next.core.models import Principal

    team_ids = {
        project.owner_id,
        *s.scalars(
            select(ProjectMember.principal_id).where(
                ProjectMember.tenant_id == ctx.tenant_id,
                ProjectMember.project_id == project.id,
                ProjectMember.left_at.is_(None),
            )
        ),
    }
    person_ids = team_ids | {
        identity
        for item in found
        for identity in (
            item["assignee_id"],
            item["reporter_id"],
            item["closed_by_id"],
            *(event["by_id"] for event in item["history"]),
        )
        if identity
    }
    names = dict(
        s.execute(
            select(Principal.id, Principal.name).where(
                Principal.tenant_id == ctx.tenant_id,
                Principal.id.in_(person_ids),
            )
        ).all()
    )

    def person(identity):
        if identity is None:
            return None
        uid = UUID(str(identity))
        if uid not in names:
            names[uid] = s.scalar(
                select(Principal.name).where(
                    Principal.tenant_id == ctx.tenant_id, Principal.id == uid
                )
            )
        return {"id": uid, "name": names.get(uid)}

    members = sorted(
        [{"id": uid, "name": names.get(uid) or "成员"} for uid in team_ids if uid in names],
        key=lambda item: item["name"],
    )
    can_report = _can_write(s, ctx) and _member(s, ctx, project)
    quality = quality_items(s, ctx, project.id, person)
    return {
        "can_report": can_report,
        "members": members,
        "quality": quality,
        # D981: 未关闭 N · 已关闭 M by type, counted here; 小Pai's status read uses the same.
        "counts": issue_counts(found, quality),
        "items": [
            {
                "id": item["id"],
                "type": item["type"],
                "origin": item["origin"],
                "source": item["source"],
                "description": item["description"],
                "severity": item["severity"],
                "status": item["status"],
                "assignee": person(item["assignee_id"]),
                "due_date": item["due_date"],
                "related_object": item["related_object"],
                "created_at": item["created_at"],
                "reporter": person(item["reporter_id"]),
                "resolution": item["resolution"],
                "closed_at": item["closed_at"],
                "closed_by": person(item["closed_by_id"]),
                "reopened": item["reopened"],
                "history": [
                    {
                        "kind": event["kind"],
                        "at": event["at"],
                        "by": person(event["by_id"]),
                        "note": event["body"].get("resolution") or event["body"].get("reason"),
                    }
                    for event in item["history"]
                    if event["kind"] != "update"
                ],
            }
            for item in found
        ],
    }


ISSUE_COUNT_TYPES = ("issue", "risk", "quality")


def issue_counts(items, quality):
    """Open and closed counts per type and in all, over the one issue list (P258, D981).

    `items` are the folded issues and risks (`fold_issues`), `quality` the quality-issue rows
    (`quality_items`); anything not open counts as closed, as the list's filter shows it.
    """
    counts = {key: {"open": 0, "closed": 0} for key in (*ISSUE_COUNT_TYPES, "all")}
    for item in (*items, *quality):
        state = "open" if item["status"] == "open" else "closed"
        counts[item["type"]][state] += 1
        counts["all"][state] += 1
    return counts


def project_issue_counts(s, ctx, project_id, *, include_private=True):
    """The tracking page's counts without its names and history, for 小Pai (D981)."""
    found = fold_issues(s, ctx, [project_id])
    quality = quality_items(s, ctx, project_id, lambda _identity: None,
                            include_private=include_private)
    return issue_counts(found, quality)


QUALITY_STATES = {
    "open": "待分诊",
    "triaged": "已分诊",
    "actioning": "处理中",
    "awaiting_verification": "待验证",
    "closed": "已关闭",
}


def quality_items(s, ctx, project_id, person, *, include_private=True):
    """Quality issues of this project as rows of the one issue list (P258). They keep their
    own controlled lifecycle; the list only shows them and links to their handling.

    A read not bound to private project context leaves the requester's private ones out."""
    from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion

    rows = s.scalars(
        select(QualityIssueVersion)
        .join(
            QualityIssueCurrent,
            (QualityIssueCurrent.tenant_id == QualityIssueVersion.tenant_id)
            & (QualityIssueCurrent.product_id == QualityIssueVersion.product_id)
            & (QualityIssueCurrent.issue_version_id == QualityIssueVersion.id),
        )
        .where(
            QualityIssueVersion.tenant_id == ctx.tenant_id,
            QualityIssueVersion.project_id == project_id,
            or_(
                QualityIssueVersion.visibility != "private",
                QualityIssueVersion.owner_id == ctx.requester_id,
            )
            if include_private
            else QualityIssueVersion.visibility != "private",
            QualityIssueVersion.issue_snapshot["merged_into"].astext.is_(None),
        )
        .order_by(QualityIssueVersion.created_at.desc())
    )
    return [
        {
            "id": row.issue_id,
            "type": "quality",
            "description": (row.issue_snapshot or {}).get("title") or "未命名质量问题",
            "severity": (row.issue_snapshot or {}).get("risk"),
            "status": "closed" if row.status == "closed" else "open",
            "stage": QUALITY_STATES.get(row.status, row.status),
            "assignee": person(row.owner_id),
            "updated_at": row.created_at,
        }
        for row in rows
    ]


def _target(s, ctx, project, issue_id):
    """The issue or G0 risk a follow-up names, with its current state (a withdrawn one is gone)."""
    for item in fold_issues(s, ctx, [project.id]):
        if item["id"] == issue_id:
            return item
    raise DomainError("NOT_FOUND", "此项目中找不到这条问题或风险。", 404)


def record(s, ctx, product_id, project_id, data):
    project = _scope(s, ctx, product_id, project_id, lock=True)
    follow_up_owner = None
    if project.status == "closed":
        from .lifecycle import continuation

        decision, home_id = continuation(s, ctx, project, "issue", getattr(data, "issue_id", None))
        follow_up_owner = decision.get("follow_up_owner_id")
        sustaining = accessible_project(s, ctx, product_id, home_id)
    else:
        sustaining = project
    target = _target(s, ctx, project, data.issue_id) if data.kind in FOLLOW_UPS else None
    # P258: the person a G0 decision named for a risk may follow it up without being a member.
    named = target is not None and target.get("named_owner_id") == ctx.requester_id
    if not (_member(s, ctx, sustaining) or named or str(ctx.requester_id) == follow_up_owner) or (
        data.kind == "cost"
        and project.owner_id != ctx.requester_id
        and not daily_work.allowed(s, ctx, product_id, project.id, daily_work.COST)
    ):
        raise DomainError(
            "FORBIDDEN_SCOPE", "请由项目成员登记问题，成本由项目负责人或成本相关专业成员更新。", 403
        )
    query = _entries(ctx, project_id)
    body = data.model_dump(
        mode="json",
        exclude={"request_key", "kind", "issue_id"} if data.kind in FOLLOW_UPS else {"request_key"},
        exclude_unset=data.kind == "update",
    )
    if data.kind == "update":
        body.pop("kind", None)
        body.pop("request_key", None)
        body.pop("issue_id", None)
    prior = s.scalar(
        query.where(Entry.actor_id == ctx.actor_id, Entry.request_key == data.request_key)
    )
    if prior:
        same_target = (
            data.kind not in FOLLOW_UPS or (prior.issue_id or prior.open_item_id) == data.issue_id
        )
        if prior.kind != data.kind or prior.body != body or not same_target:
            raise DomainError("VERSION_CONFLICT", "此请求已经保存了其他内容。", 409)
        if data.kind == "cost" and s.get(Receipt, prior.id):
            return {"id": prior.id, "receipt_id": prior.id}
        return {"id": prior.id}
    revision = issue_id = open_item_id = None
    if data.kind == "withdraw":
        # P292: only the reporter, only a logged issue nobody has followed up, never on a
        # closed project (the database checks the same in ``require_issue_withdraw``).
        if project.status == "closed":
            raise DomainError(
                "INVALID_STATE",
                "项目已结项，它的问题按结项处置跟进，不能撤回；请关闭并写明原因。",
                409,
            )
        if (
            target["origin"] != "logged"
            or target["reporter_id"] != ctx.actor_id
            or target["history"]
        ):
            raise DomainError(
                "VERSION_CONFLICT",
                "只能撤回本人登记、还没有人跟进的问题；已有跟进的请关闭并写明原因。",
                409,
            )
    if data.kind in FOLLOW_UPS:
        wanted = "closed" if data.kind == "reopen" else "open"
        if target["status"] != wanted:
            raise DomainError(
                "VERSION_CONFLICT",
                "这条已经关闭，请刷新。" if wanted == "open" else "这条已经重新打开，请刷新。",
                409,
            )
        if target["origin"] == "g0":
            open_item_id = target["id"]
        else:
            issue_id = target["id"]
    if data.kind == "cost":
        latest = (
            s.scalar(
                select(func.max(Entry.cost_revision)).where(
                    Entry.tenant_id == ctx.tenant_id, Entry.project_id == project_id
                )
            )
            or 0
        )
        if latest != data.expected_revision:
            raise DomainError("VERSION_CONFLICT", "成本已更新，请刷新后核对新值。", 409)
        revision = latest + 1
    entry = Entry(
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product_id,
        project_id=project_id,
        actor_id=ctx.actor_id,
        kind=data.kind,
        body=body,
        request_key=data.request_key,
        cost_revision=revision,
        issue_id=issue_id,
        open_item_id=open_item_id,
    )
    s.add(entry)
    s.flush([entry])
    if data.kind == "cost":
        receipt = Receipt(
            id=entry.id,
            tenant_id=ctx.tenant_id,
            category_id=ctx.category_id,
            product_id=product_id,
            command_id=entry.id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            operation="project.concept_cost.record",
            subject_type="project_tracking_entry",
            subject_id=entry.id,
            subject_revision=revision,
            visibility="private",
            request_digest=digest(body),
            intent_digest=digest(["project.concept_cost.record", entry.id]),
            result={"project_id": str(project.id), "cost_revision": revision},
        )
        s.add(receipt)
        s.flush()
        s.add_all(
            [
                Audit(
                    tenant_id=ctx.tenant_id,
                    category_id=ctx.category_id,
                    receipt_id=receipt.id,
                    actor_id=ctx.actor_id,
                    operation=receipt.operation,
                ),
                Outbox(
                    tenant_id=ctx.tenant_id,
                    category_id=ctx.category_id,
                    receipt_id=receipt.id,
                    actor_id=ctx.actor_id,
                    type="project.concept_cost_recorded",
                    subject_id=entry.id,
                    subject_revision=revision,
                    correlation_id=entry.id,
                ),
            ]
        )
        return {"id": entry.id, "receipt_id": receipt.id}
    assignee = data.assignee_id if data.kind in ("issue", "update") else None
    if data.kind == "issue" or (data.kind == "update" and assignee):
        from pdos_next.domain.my_work.notifications import service as notifications

        recipients = (
            {assignee} - {ctx.requester_id}
            if data.kind == "update"
            else {project.owner_id, assignee} - {None}
        )
        for recipient in recipients:
            notifications.emit(
                s,
                ctx,
                recipient,
                "assigned",
                "issue.reported",
                project_id=project.id,
                kind="project",
                subject_id=project.id,
                latest={"issue_id": str(data.issue_id if data.kind == "update" else entry.id)},
            )
    return {"id": entry.id}


def commercial_goals(document, target_price_item_id=None):
    """A conflicting or unknown field is never silently selected as the target; a target
    price the G0 reviewer picked (P251 / D819) is the only one read for that field."""
    found = {}
    for item in document.get("items", []):
        content = item["content"]
        if item["kind"] == "section" and content.get("key") == "launch_window":
            found.setdefault("launch_window", set()).add(content.get("text"))
        if item["kind"] == "commercial_target":
            for field in ("target_price", "net_price", "cost", "tooling", "volume"):
                if (
                    field == "target_price"
                    and target_price_item_id
                    and item.get("item_id") != target_price_item_id
                ):
                    continue
                value = content.get(field) or {}
                if value.get("amount") is not None:
                    found.setdefault(field, set()).add(
                        (
                            Decimal(str(value["amount"])),
                            value.get("currency"),
                            value.get("includes_tax"),
                        )
                    )
    result = {}
    for field, values in found.items():
        if len(values) == 1:
            value = next(iter(values))
            if field == "launch_window":
                result[field] = value
            else:
                result[field] = {"amount": str(value[0]), "currency": value[1]}
                if value[2] is not None:
                    result[field]["includes_tax"] = value[2]
    return result


def g0_goals(s, ctx, decision_id):
    if not decision_id:
        return {}
    decision = s.get(ProposalDecision, decision_id)
    if not decision or decision.outcome != "approved":
        return None
    try:
        submission = read_proposal(s, ctx, decision.proposal_id)["submission"]
    except DomainError as error:
        if error.code not in {"NOT_FOUND", "FORBIDDEN_SCOPE", "SOURCE_UNAVAILABLE", "SOURCE_STALE"}:
            raise
        return None
    if (
        not submission
        or submission["id"] != str(decision.submission_id)
        or not submission["frozen_document"]
    ):
        return None
    from pdos_next.domain.categories.preproject.baseline import validate_sources
    from pdos_next.domain.categories.preproject.schemas import Reference

    frozen = submission["frozen_document"]
    values = [
        item
        for item in frozen["items"]
        if item["kind"] == "commercial_target"
        or (item["kind"] == "section" and item["content"].get("key") == "launch_window")
    ]
    refs = [
        *frozen.get("source_refs", []),
        *frozen.get("context_refs", []),
        *(ref for item in values for ref in item.get("source_refs", [])),
    ]
    try:
        validate_sources(s, ctx, None, extra_refs=[Reference.model_validate(ref) for ref in refs])
    except DomainError as error:
        if error.code not in {"NOT_FOUND", "FORBIDDEN_SCOPE", "SOURCE_UNAVAILABLE", "SOURCE_STALE"}:
            raise
        return None
    return commercial_goals(
        {"items": values}, (decision.creation or {}).get("target_price_item_id")
    )


COVERAGE = {"materials_only": "仅物料", "materials_and_process": "物料与工艺"}


def build_estimates(s, ctx, project_ids):
    """D848: each project's newest complete per-unit estimate from a trial round the reader
    can see. Row security still applies; private rows are limited to their owner here too."""
    from pdos_next.domain.builds.models import Build
    from pdos_next.domain.manufacturing.cost_execution.models import CostEstimate

    if not project_ids:
        return {}
    rows = s.execute(
        select(CostEstimate, Build.name)
        .join(
            Build,
            (Build.tenant_id == CostEstimate.tenant_id) & (Build.id == CostEstimate.build_id),
        )
        .where(
            CostEstimate.tenant_id == ctx.tenant_id,
            CostEstimate.project_id.in_(project_ids),
            or_(CostEstimate.visibility != "private", CostEstimate.owner_id == ctx.requester_id),
        )
        .order_by(CostEstimate.project_id, CostEstimate.created_at.desc())
    )
    found = {}
    for row, build_name in rows:
        if row.project_id in found:
            continue
        result = (row.projection or {}).get("result") or {}
        scope = (result.get("input_snapshot") or {}).get("scope") or {}
        amount = result.get("per_product_candidate")
        if amount is None or not result.get("complete_in_selected_scope"):
            continue
        tax = scope.get("tax_basis")
        found[row.project_id] = {
            "amount": str(amount),
            "currency": result.get("currency"),
            "includes_tax": None if tax not in ("inclusive", "exclusive") else tax == "inclusive",
            "label": "、".join(
                part
                for part in (
                    "含税" if tax == "inclusive" else "不含税" if tax == "exclusive" else None,
                    COVERAGE.get(scope.get("coverage")),
                    "不含一次性费用"
                    if scope.get("nre_policy") != "amortize"
                    else "含一次性费用摊销",
                )
                if part
            ),
            "build": build_name,
            "at": row.created_at,
        }
    return found


def compare(target, estimate):
    """D848: a gap only between amounts on one basis. Returns (delta, note)."""
    if not target or not estimate:
        return None, None
    if target.get("currency") != estimate.get("currency"):
        return None, "币种不同，无法比较"
    left, right = target.get("includes_tax"), estimate.get("includes_tax")
    if left is not None and right is not None and left != right:
        return None, "含税口径不同，无法比较"
    # Both unstated is the common case for hand-entered figures and is not flagged on every
    # line; one side stated and the other not is.
    note = "一方未注明是否含税" if (left is None) != (right is None) else None
    return str(Decimal(str(estimate["amount"])) - Decimal(str(target["amount"]))), note


def cost_view(goals, latest, build=None):
    readable = goals is not None
    goals = goals or {}
    body = latest.body if latest else {}
    target = (
        {
            "amount": body["target"],
            "currency": body["currency"],
            **({"includes_tax": body["includes_tax"]} if "includes_tax" in body else {}),
        }
        if body.get("target") is not None
        else goals.get("cost")
    )
    manual = (
        {
            "amount": body["estimate"],
            "currency": body["currency"],
            **({"includes_tax": body["includes_tax"]} if "includes_tax" in body else {}),
        }
        if body.get("estimate") is not None
        else None
    )
    # The newest trial-round estimate is preferred over an older hand-entered one.
    use_build = bool(build) and (manual is None or (latest and build["at"] > latest.created_at))
    chosen = build if use_build else manual
    delta, note = compare(target, chosen)
    return {
        "goals_readable": readable,
        "goals": goals,
        "target": target,
        "estimate": chosen["amount"] if chosen else None,
        "currency": chosen["currency"] if chosen else body.get("currency"),
        "estimate_source": ("build" if use_build else "manual") if chosen else None,
        "estimate_label": (
            f"试制轮次“{build['build']}”估算（{build['label']}）" if use_build else None
        ),
        "includes_tax": body.get("includes_tax"),
        "manual_estimate": body.get("estimate"),
        "target_override": body.get("target"),
        "basis": body.get("basis"),
        "revision": latest.cost_revision if latest else 0,
        "delta": delta,
        "delta_note": note,
    }


def project_cost(s, ctx, project):
    latest = s.scalar(
        _entries(ctx, project.id)
        .where(Entry.kind == "cost")
        .order_by(Entry.cost_revision.desc())
        .limit(1)
    )
    return {
        **cost_view(
            g0_goals(s, ctx, project.g0_decision_id),
            latest,
            build_estimates(s, ctx, [project.id]).get(project.id),
        ),
        "can_edit": (project.owner_id == ctx.requester_id and _can_write(s, ctx))
        or daily_work.allowed(s, ctx, project.product_id, project.id, daily_work.COST),
    }


def open_quality_query(ctx, project_ids):
    from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion

    return (
        select(QualityIssueVersion)
        .join(
            QualityIssueCurrent,
            (QualityIssueCurrent.tenant_id == QualityIssueVersion.tenant_id)
            & (QualityIssueCurrent.product_id == QualityIssueVersion.product_id)
            & (QualityIssueCurrent.issue_version_id == QualityIssueVersion.id),
        )
        .where(
            QualityIssueVersion.tenant_id == ctx.tenant_id,
            QualityIssueVersion.project_id.in_(project_ids),
            or_(
                QualityIssueVersion.visibility != "private",
                QualityIssueVersion.owner_id == ctx.requester_id,
            ),
            QualityIssueVersion.issue_snapshot["merged_into"].astext.is_(None),
            QualityIssueVersion.status.not_in(("closed", "merged")),
        )
    )


TYPE_NAMES = {"issue": "问题", "risk": "风险", "quality": "质量问题"}


def open_issue_summaries(s, ctx, project_id, people, types=("issue", "risk")):
    """Open logged issues and risks (P258), in the shape the quality summaries use."""
    return [
        {
            "id": str(item["id"]),
            "revision": 1 + len(item["history"]),
            "type": item["type"],
            "type_label": TYPE_NAMES[item["type"]],
            "title": item["description"],
            "status": "open",
            "risk": item["severity"],
            "risk_label": {"high": "高", "medium": "中", "low": "低"}.get(
                item["severity"], "未分级"
            ),
            "owner": people(item["assignee_id"] or item["reporter_id"]),
            "due_date": item["due_date"],
            "related_object": item["related_object"],
            "recorded_at": item["created_at"].isoformat(),
        }
        for item in fold_issues(s, ctx, [project_id])
        if item["status"] == "open" and item["type"] in types
    ]


def open_counts(s, ctx, project_ids):
    """Open logged issues and risks per project and type (P258)."""
    counts = {}
    for item in fold_issues(s, ctx, project_ids):
        if item["status"] == "open":
            per = counts.setdefault(item["project_id"], {"issue": 0, "risk": 0})
            per[item["type"]] += 1
    return counts


def cockpit_metrics(s, ctx, project_ids):
    """Read only the current reader's visible records, grouped across visible projects."""
    from dataclasses import replace

    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.quality.execution.models import QualityIssueVersion

    if not project_ids:
        return {}
    # P258: risks are counted on their own (the portfolio's risk column); this is the
    # open issue count — logged issues plus open quality issues.
    counts = {key: value["issue"] for key, value in open_counts(s, ctx, project_ids).items()}
    quality = s.execute(
        open_quality_query(ctx, project_ids)
        .with_only_columns(QualityIssueVersion.project_id, func.count())
        .group_by(QualityIssueVersion.project_id)
    )
    for project_id, count in quality:
        counts[project_id] = counts.get(project_id, 0) + count
    metrics = {
        key: {
            "open_issues": counts.get(key, 0),
            "cost_delta": None,
            "currency": None,
            "cost_note": None,
        }
        for key in project_ids
    }
    builds = build_estimates(s, ctx, project_ids)
    latest = s.execute(
        select(Entry, Project.g0_decision_id)
        .join(Project, Project.id == Entry.project_id)
        .where(
            Entry.tenant_id == ctx.tenant_id,
            Entry.project_id.in_(project_ids),
            Entry.kind == "cost",
        )
        .distinct(Entry.project_id)
        .order_by(Entry.project_id, Entry.cost_revision.desc())
    )
    seen = set()
    for entry, decision in latest:
        seen.add(entry.project_id)
        build = builds.get(entry.project_id)
        needs_target = (entry.body.get("estimate") is not None or build) and entry.body.get(
            "target"
        ) is None
        goals = (
            g0_goals(s, replace(ctx, category_id=entry.category_id), decision)
            if needs_target
            else {}
        )
        cost = cost_view(goals, entry, build)
        metrics[entry.project_id].update(
            cost_delta=cost["delta"], currency=cost["currency"], cost_note=cost["delta_note"]
        )
    # A project with a trial-round estimate but no hand-entered cost entry still compares
    # against its approved 立项 target.
    pending = [key for key in builds if key not in seen]
    if pending:
        for project in s.scalars(select(Project).where(Project.id.in_(pending))):
            goals = g0_goals(
                s, replace(ctx, category_id=project.category_id), project.g0_decision_id
            )
            cost = cost_view(goals, None, builds[project.id])
            metrics[project.id].update(
                cost_delta=cost["delta"], currency=cost["currency"], cost_note=cost["delta_note"]
            )
    return metrics
