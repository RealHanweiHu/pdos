"""Named project observations and concept costs, independent of physical trial records."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from sqlalchemy import func, or_, select

from pdos_next.core.database import require_context
from pdos_next.core.models import Grant
from pdos_next.core.schema_base import StrictModel
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.categories.preproject.models import ProposalDecision
from pdos_next.domain.categories.preproject.views import read as read_proposal
from pdos_next.domain.projects.models import ProjectTrackingEntry as Entry
from pdos_next.domain.projects.team.models import ProjectMember
from pdos_next.domain.projects.work.owner import project as accessible_project
from pdos_next.errors import DomainError

Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
Text = Annotated[str, Field(min_length=1, max_length=2000)]


class ReportIssue(StrictModel):
    kind: Literal["issue"]
    request_key: UUID
    source: Literal["review", "tool_trial", "test", "customer", "supplier", "incoming", "other"]
    description: Text
    assignee_id: UUID | None = None
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    related_object: str | None = Field(default=None, max_length=200)


class CloseIssue(StrictModel):
    kind: Literal["close"]
    request_key: UUID
    issue_id: UUID
    resolution: Text


class ConceptCost(StrictModel):
    kind: Literal["cost"]
    request_key: UUID
    expected_revision: int = Field(ge=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    target: Money | None = None
    estimate: Money | None = None
    basis: Text

    @model_validator(mode="after")
    def has_amount(self):
        if self.target is None and self.estimate is None:
            raise ValueError("请填写单件目标成本或当前估算。")
        return self


TrackingInput = Annotated[ReportIssue | CloseIssue | ConceptCost, Field(discriminator="kind")]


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


def issues(s, ctx, product_id, project_id):
    project = _scope(s, ctx, product_id, project_id)
    rows = list(
        s.scalars(
            _entries(ctx, project_id)
            .where(Entry.kind.in_(("issue", "close")))
            .order_by(Entry.created_at.desc(), Entry.id)
        )
    )
    closures = {r.issue_id: r for r in rows if r.kind == "close"}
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
    assignee_ids = {
        UUID(r.body["assignee_id"])
        for r in rows
        if r.kind == "issue" and r.body.get("assignee_id")
    }
    person_ids = {r.actor_id for r in rows} | team_ids | assignee_ids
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
        return {"id": uid, "name": names.get(uid)}

    members = sorted(
        [{"id": uid, "name": names.get(uid) or "成员"} for uid in team_ids if uid in names],
        key=lambda item: item["name"],
    )

    return {
        "can_report": _can_write(s, ctx) and _member(s, ctx, project),
        "members": members,
        "items": [
            {
                "id": r.id,
                "source": r.body["source"],
                "description": r.body["description"],
                "assignee": person(r.body.get("assignee_id")),
                "due_date": r.body.get("due_date"),
                "related_object": r.body.get("related_object"),
                "created_at": r.created_at,
                "reporter": person(r.actor_id),
                "resolution": closures[r.id].body["resolution"] if r.id in closures else None,
                "closed_at": closures[r.id].created_at if r.id in closures else None,
                "closed_by": person(closures[r.id].actor_id) if r.id in closures else None,
            }
            for r in rows
            if r.kind == "issue"
        ],
    }


def record(s, ctx, product_id, project_id, data):
    project = _scope(s, ctx, product_id, project_id, lock=True)
    if not _member(s, ctx, project) or (
        data.kind == "cost" and project.owner_id != ctx.requester_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "请由项目成员登记问题，成本由项目负责人更新。", 403)
    query = _entries(ctx, project_id)
    body = data.model_dump(mode="json", exclude={"request_key"})
    prior = s.scalar(
        query.where(Entry.actor_id == ctx.actor_id, Entry.request_key == data.request_key)
    )
    if prior:
        if prior.body != body:
            raise DomainError("VERSION_CONFLICT", "此请求已经保存了其他内容。", 409)
        return {"id": prior.id}
    revision = None
    if data.kind == "close":
        issue = s.scalar(query.where(Entry.id == data.issue_id, Entry.kind == "issue"))
        if issue is None:
            raise DomainError("NOT_FOUND", "此项目中找不到这条问题。", 404)
        if s.scalar(query.where(Entry.issue_id == issue.id)):
            raise DomainError("VERSION_CONFLICT", "问题已关闭，请刷新。", 409)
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
        issue_id=data.issue_id if data.kind == "close" else None,
    )
    s.add(entry)
    s.flush([entry])
    if data.kind == "issue":
        from pdos_next.domain.my_work.notifications import service as notifications

        recipients = {project.owner_id}
        if data.assignee_id:
            recipients.add(data.assignee_id)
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
                latest={"issue_id": str(entry.id)},
            )
    return {"id": entry.id}


def commercial_goals(document):
    """A conflicting or unknown field is never silently selected as the target."""
    found = {}
    for item in document.get("items", []):
        content = item["content"]
        if item["kind"] == "section" and content.get("key") == "launch_window":
            found.setdefault("launch_window", set()).add(content.get("text"))
        if item["kind"] == "commercial_target":
            for field in ("target_price", "cost", "tooling", "volume"):
                value = content.get(field) or {}
                if value.get("amount") is not None:
                    found.setdefault(field, set()).add(
                        (Decimal(str(value["amount"])), value.get("currency"))
                    )
    result = {}
    for field, values in found.items():
        if len(values) == 1:
            value = next(iter(values))
            result[field] = (
                value
                if field == "launch_window"
                else {"amount": str(value[0]), "currency": value[1]}
            )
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
    return commercial_goals({"items": values})


def cost_view(goals, latest):
    readable = goals is not None
    goals = goals or {}
    body = latest.body if latest else {}
    target = (
        {"amount": body["target"], "currency": body["currency"]}
        if body.get("target") is not None
        else goals.get("cost")
    )
    estimate = body.get("estimate")
    delta = None
    if estimate is not None and target and body["currency"] == target["currency"]:
        delta = str(Decimal(estimate) - Decimal(target["amount"]))
    return {
        "goals_readable": readable,
        "goals": goals,
        "target": target,
        "estimate": estimate,
        "currency": body.get("currency"),
        "target_override": body.get("target"),
        "basis": body.get("basis"),
        "revision": latest.cost_revision if latest else 0,
        "delta": delta,
    }


def project_cost(s, ctx, project):
    latest = s.scalar(
        _entries(ctx, project.id)
        .where(Entry.kind == "cost")
        .order_by(Entry.cost_revision.desc())
        .limit(1)
    )
    return {
        **cost_view(g0_goals(s, ctx, project.g0_decision_id), latest),
        "can_edit": project.owner_id == ctx.requester_id and _can_write(s, ctx),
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
            QualityIssueVersion.status != "closed",
        )
    )


def open_issue_summaries(s, ctx, project_id, people):
    closed = select(Entry.issue_id).where(Entry.project_id == project_id, Entry.kind == "close")
    entries = s.scalars(
        _entries(ctx, project_id).where(Entry.kind == "issue", Entry.id.not_in(closed))
    )
    return [
        {
            "id": str(entry.id),
            "revision": 1,
            "title": entry.body["description"],
            "status": "open",
            "risk": None,
            "risk_label": "未分级",
            "owner": people(entry.body.get("assignee_id") or entry.actor_id),
            "due_date": entry.body.get("due_date"),
            "related_object": entry.body.get("related_object"),
            "recorded_at": entry.created_at.isoformat(),
        }
        for entry in entries
    ]


def cockpit_metrics(s, ctx, project_ids):
    """Read only the current reader's visible records, grouped across visible projects."""
    from dataclasses import replace

    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.quality.execution.models import QualityIssueVersion

    if not project_ids:
        return {}
    counts = dict(
        s.execute(
            select(
                Entry.project_id,
                func.count().filter(Entry.kind == "issue")
                - func.count().filter(Entry.kind == "close"),
            )
            .where(Entry.tenant_id == ctx.tenant_id, Entry.project_id.in_(project_ids))
            .group_by(Entry.project_id)
        ).all()
    )
    quality = s.execute(
        open_quality_query(ctx, project_ids)
        .with_only_columns(QualityIssueVersion.project_id, func.count())
        .group_by(QualityIssueVersion.project_id)
    )
    for project_id, count in quality:
        counts[project_id] = counts.get(project_id, 0) + count
    metrics = {
        key: {"open_issues": counts.get(key, 0), "cost_delta": None, "currency": None}
        for key in project_ids
    }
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
    for entry, decision in latest:
        needs_target = entry.body.get("estimate") is not None and entry.body.get("target") is None
        goals = (
            g0_goals(s, replace(ctx, category_id=entry.category_id), decision)
            if needs_target
            else {}
        )
        cost = cost_view(goals, entry)
        metrics[entry.project_id].update(cost_delta=cost["delta"], currency=cost["currency"])
    return metrics
