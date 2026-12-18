"""Small object metadata lookup inside the personal caller's existing RR/RLS snapshot."""

from uuid import UUID

from sqlalchemy import Uuid, and_, case, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased

from pdos_next.core.models import Artifact, Category, Product
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.models import Proposal
from pdos_next.domain.projects.models import Project, ProjectTrackingEntry
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.errors import DomainError

# F5 (D811): tasks, project issues and files are found by their own words too. Each branch
# reads its rows under the caller's row security, so only what the person can open appears.
WORK_KINDS = ("task", "issue", "file")


def _work_branches(ctx, kind, query, pattern, identity):
    def ranked(model_id, title):
        exact = model_id == identity if identity else literal(False)
        return exact, case((exact, 2), (func.lower(title) == query.lower(), 1), else_=0)

    branches = []
    if kind in {"all", "task"}:
        title = WorkTaskVersion.body["title"].astext
        exact, rank = ranked(WorkTaskCurrent.task_id, title)
        branches.append(
            select(
                literal("task").label("kind"), WorkTaskCurrent.task_id.label("id"),
                title.label("title"), WorkTaskCurrent.category_id.label("category_id"),
                Category.name.label("category_name"),
                WorkTaskCurrent.product_id.label("product_id"),
                WorkTaskCurrent.project_id.label("project_id"),
                WorkTaskVersion.created_at.label("created_at"), rank.label("rank"),
            )
            .join(WorkTaskVersion, and_(
                WorkTaskVersion.tenant_id == WorkTaskCurrent.tenant_id,
                WorkTaskVersion.id == WorkTaskCurrent.version_id,
            ))
            .join(Category, and_(
                Category.id == WorkTaskCurrent.category_id,
                Category.tenant_id == WorkTaskCurrent.tenant_id,
            ))
            .where(
                WorkTaskCurrent.tenant_id == ctx.tenant_id,
                WorkTaskCurrent.state != "cancelled",
                or_(exact, title.ilike(pattern, escape="\\")),
            )
        )
    if kind in {"all", "issue"}:
        withdrawn = aliased(ProjectTrackingEntry)
        title = ProjectTrackingEntry.body["description"].astext
        exact, rank = ranked(ProjectTrackingEntry.id, title)
        branches.append(
            select(
                literal("issue").label("kind"), ProjectTrackingEntry.id.label("id"),
                title.label("title"), ProjectTrackingEntry.category_id.label("category_id"),
                Category.name.label("category_name"),
                ProjectTrackingEntry.product_id.label("product_id"),
                ProjectTrackingEntry.project_id.label("project_id"),
                ProjectTrackingEntry.created_at.label("created_at"), rank.label("rank"),
            )
            .join(Category, and_(
                Category.id == ProjectTrackingEntry.category_id,
                Category.tenant_id == ProjectTrackingEntry.tenant_id,
            ))
            .where(
                ProjectTrackingEntry.tenant_id == ctx.tenant_id,
                ProjectTrackingEntry.kind == "issue",
                # P292: an issue its reporter withdrew leaves search like every other list.
                ~select(withdrawn.id)
                .where(
                    withdrawn.tenant_id == ProjectTrackingEntry.tenant_id,
                    withdrawn.issue_id == ProjectTrackingEntry.id,
                    withdrawn.kind == "withdraw",
                )
                .exists(),
                or_(exact, title.ilike(pattern, escape="\\")),
            )
        )
    if kind in {"all", "file"}:
        exact, rank = ranked(Artifact.id, Artifact.title)
        branches.append(
            select(
                literal("file").label("kind"), Artifact.id.label("id"),
                Artifact.title.label("title"), Artifact.category_id.label("category_id"),
                Category.name.label("category_name"), Artifact.product_id.label("product_id"),
                literal(None, type_=Uuid).label("project_id"),
                Artifact.created_at.label("created_at"), rank.label("rank"),
            )
            .join(Category, and_(
                Category.id == Artifact.category_id, Category.tenant_id == Artifact.tenant_id,
            ))
            .where(
                Artifact.tenant_id == ctx.tenant_id,
                Artifact.status == "active",
                or_(exact, Artifact.title.ilike(pattern, escape="\\")),
            )
        )
    return branches


def search(session, ctx, query, *, kind="all", cursor=None, page_size=20):
    pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    try:
        identity = UUID(query)
    except ValueError:
        identity = None
    branches = []
    for label, model, title in (
        ("category", Category, Category.name),
        ("project", Project, Project.name),
        ("product", Product, Product.name),
        ("proposal", Proposal, Proposal.title),
    ):
        if kind not in {"all", label}:
            continue
        category_id = model.id if model is Category else model.category_id
        exact = model.id == identity if identity else literal(False)
        branch = select(
            literal(label).label("kind"),
            model.id.label("id"),
            title.label("title"),
            category_id.label("category_id"),
            Category.name.label("category_name"),
            (
                model.product_id
                if model is Project
                else model.id
                if model is Product
                else literal(None, type_=model.id.type)
            ).label("product_id"),
            (model.id if model is Project else literal(None, type_=Uuid)).label("project_id"),
            model.created_at.label("created_at"),
            case((exact, 2), (func.lower(title) == query.lower(), 1), else_=0).label("rank"),
        ).where(
            model.tenant_id == ctx.tenant_id,
            or_(exact, title.ilike(pattern, escape="\\")),
        )
        if model is not Category:
            branch = branch.join(
                Category,
                and_(
                    Category.id == category_id,
                    Category.tenant_id == model.tenant_id,
                ),
            )
        branches.append(branch)
    branches.extend(_work_branches(ctx, kind, query, pattern, identity))
    matches = union_all(*branches).subquery("object_matches")
    request_digest = digest([query, kind])[:16]
    statement = select(matches)
    if cursor:
        anchor_kind, anchor_id, fingerprint = cursor.split(":")
        if fingerprint != request_digest:
            raise DomainError("SOURCE_STALE", "搜索条件已变化，请重新搜索。")
        anchor = session.execute(
            select(matches).where(
                matches.c.kind == anchor_kind,
                matches.c.id == UUID(anchor_id),
            )
        ).first()
        if not anchor:
            raise DomainError("SOURCE_STALE", "分页位置已不可读，请重新搜索。")
        statement = statement.where(
            or_(
                matches.c.rank < anchor.rank,
                and_(matches.c.rank == anchor.rank, matches.c.created_at < anchor.created_at),
                and_(
                    matches.c.rank == anchor.rank,
                    matches.c.created_at == anchor.created_at,
                    matches.c.kind > anchor.kind,
                ),
                and_(
                    matches.c.rank == anchor.rank,
                    matches.c.created_at == anchor.created_at,
                    matches.c.kind == anchor.kind,
                    matches.c.id > anchor.id,
                ),
            )
        )
    rows = session.execute(
        statement.order_by(
            matches.c.rank.desc(),
            matches.c.created_at.desc(),
            matches.c.kind,
            matches.c.id,
        ).limit(page_size + 1)
    ).all()
    page = rows[:page_size]
    return {
        "query": query,
        "kind": kind,
        "items": [
            {
                "kind": row.kind,
                "id": str(row.id),
                "title": row.title,
                "category_id": str(row.category_id),
                "category_name": row.category_name,
                "product_id": str(row.product_id) if row.product_id else None,
                "project_id": str(row.project_id) if row.project_id else None,
            }
            for row in page
        ],
        "next_cursor": f"{page[-1].kind}:{page[-1].id}:{request_digest}"
        if len(rows) > page_size
        else None,
        "as_of": session.scalar(select(func.transaction_timestamp())).isoformat(),
    }
