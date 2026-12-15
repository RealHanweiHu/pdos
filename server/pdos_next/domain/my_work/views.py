"""Personal cross-category projections under the caller's ordinary RR/RLS scope."""

from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query
from pydantic import Field, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import load_only

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.category_scope import active_xiaopai_id
from pdos_next.core.database import require_context, tenant_session
from pdos_next.core.models import Artifact, Category, Grant, Principal, Product
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import Context
from pdos_next.domain.categories.preproject.models import ProjectOpenItem, Proposal
from pdos_next.domain.categories.products.models import DefinitionRevision, DefinitionSource
from pdos_next.domain.projects.governance.projection import (
    summaries_batch as governance_summaries_batch,
)
from pdos_next.domain.projects.models import (
    PlanRevision,
    Project,
    ProjectProductLink,
    ProjectTask,
    ProjectWorkPackage,
)
from pdos_next.domain.projects.work_summaries import latest as latest_work_updates
from pdos_next.errors import DomainError
from pdos_next.originals.security import preload_source_statuses, source_status


def _personal(session, ctx):
    require_context(session, ctx)
    if ctx.category_id is not None or ctx.actor_id != ctx.requester_id:
        raise DomainError("FORBIDDEN_SCOPE", "个人视图须使用本人会话。", 403)


def _page(
    session, ctx, model, *, cursor, page_size, extra=(), identity=None, fields=(), anchor_extra=None
):
    query = select(model).where(model.tenant_id == ctx.tenant_id, *extra)
    if fields:
        query = query.options(
            load_only(model.id, model.tenant_id, *(getattr(model, field) for field in fields))
        )
    if identity is not None:
        return list(session.scalars(query.where(model.id == identity))), None
    if cursor:
        anchor = session.scalar(
            select(model)
            .options(load_only(model.id, model.created_at))
            .where(
                model.tenant_id == ctx.tenant_id,
                model.id == cursor,
                *(extra if anchor_extra is None else anchor_extra),
            )
        )
        if anchor is None:
            raise DomainError("FORBIDDEN_SCOPE", "分页位置已不可读，请刷新列表。", 403)
        query = query.where(
            or_(
                model.created_at < anchor.created_at,
                and_(model.created_at == anchor.created_at, model.id < anchor.id),
            )
        )
    rows = list(
        session.scalars(
            query.order_by(model.created_at.desc(), model.id.desc()).limit(page_size + 1)
        )
    )
    return rows[:page_size], str(rows[page_size - 1].id) if len(rows) > page_size else None


def _heads(session, ctx, model, identities, fields):
    if not identities:
        return {}
    return {
        row.id: row
        for row in session.scalars(
            select(model)
            .where(
                model.tenant_id == ctx.tenant_id,
                model.id.in_(identities),
            )
            .options(load_only(model.id, model.tenant_id, *(getattr(model, f) for f in fields)))
        )
    }


def _g0_lineage(session, ctx, definitions, *, limit=64):
    """G0 decision of each definition's lineage root.

    A spec revised after G0 (P280 before any configuration, or D957 through
    a change order) is a new row whose ``parent_definition_id`` leads back to
    the G0 definition; the project link moves to it. The project keeps its
    fixed definition through that lineage, never through another product's
    or variant's definition. Only same-product parents are followed."""
    rows = dict(definitions)
    roots = {}
    for identity, row in definitions.items():
        current, seen = row, set()
        while current is not None and current.parent_definition_id and len(seen) < limit:
            seen.add(current.id)
            parent_id = current.parent_definition_id
            if parent_id in seen:
                current = None
                break
            if parent_id not in rows:
                rows.update(
                    _heads(
                        session,
                        ctx,
                        DefinitionRevision,
                        {parent_id},
                        ("product_id", "g0_decision_id", "parent_definition_id"),
                    )
                )
            parent = rows.get(parent_id)
            current = parent if parent is not None and parent.product_id == row.product_id else None
        if current is not None and not current.parent_definition_id:
            roots[identity] = current.g0_decision_id
    return roots


def _plan_summaries(session, ctx, rows):
    plans = (
        {
            row.id: row
            for row in session.execute(
                select(
                    PlanRevision.id,
                    PlanRevision.project_id,
                    PlanRevision.product_id,
                    PlanRevision.revision,
                    PlanRevision.status,
                    PlanRevision.forecast["earliest_finish"].astext.label("earliest_finish"),
                    PlanRevision.forecast["latest_finish"].astext.label("latest_finish"),
                ).where(
                    PlanRevision.tenant_id == ctx.tenant_id,
                    PlanRevision.id.in_(
                        {row.current_plan_id for row in rows if row.current_plan_id}
                    ),
                )
            )
        }
        if any(row.current_plan_id for row in rows)
        else {}
    )
    packages = defaultdict(list)
    tasks = {}
    if plans:
        for package in session.execute(
            select(
                ProjectWorkPackage.plan_id,
                ProjectWorkPackage.id,
                ProjectWorkPackage.discipline,
            ).where(
                ProjectWorkPackage.tenant_id == ctx.tenant_id, ProjectWorkPackage.plan_id.in_(plans)
            )
        ):
            packages[package.plan_id].append(
                {"id": str(package.id), "discipline": package.discipline}
            )
        tasks = dict(
            session.execute(
                select(ProjectTask.plan_id, func.count(ProjectTask.id))
                .where(ProjectTask.tenant_id == ctx.tenant_id, ProjectTask.plan_id.in_(plans))
                .group_by(ProjectTask.plan_id)
            ).all()
        )
    return plans, packages, tasks


def _task_finishes(session, ctx, rows, plans):
    """P258 / D859 part 1: each planned project's finish, computed from its tasks."""
    from pdos_next.domain.projects.work.forecast import current_forecasts

    planned = (row for row in rows if row.current_plan_id in plans)
    return {
        row.id: computed["finish"]
        for row, computed in current_forecasts(session, ctx, planned)
        if computed["status"] != "no_tasks"
    }


def _open_items(session, ctx, project_ids, *, mine):
    open_items = defaultdict(list)
    risk_states = None
    if project_ids:
        for item in session.execute(
            select(
                ProjectOpenItem.id,
                ProjectOpenItem.project_id,
                ProjectOpenItem.kind,
                ProjectOpenItem.title,
                ProjectOpenItem.owner_id,
                ProjectOpenItem.due_date,
                ProjectOpenItem.status,
            )
            .where(
                ProjectOpenItem.tenant_id == ctx.tenant_id,
                ProjectOpenItem.project_id.in_(project_ids),
                *((ProjectOpenItem.owner_id == ctx.requester_id,) if mine else ()),
            )
            .order_by(ProjectOpenItem.due_date, ProjectOpenItem.id)
        ):
            status = item.status
            if item.kind == "risk":
                # P258: a G0 risk's state lives in the project issue list. Folded once per
                # read, on the first risk (D905: not once per risk).
                if risk_states is None:
                    risk_states = _risk_states(session, ctx, project_ids)
                status = risk_states.get(item.id, status)
            open_items[item.project_id].append(
                {
                    "id": str(item.id),
                    "kind": item.kind,
                    "title": item.title,
                    "owner_id": str(item.owner_id),
                    "due_date": item.due_date.isoformat(),
                    "status": status,
                }
            )
    return open_items


def _risk_states(session, ctx, project_ids):
    from pdos_next.domain.projects.tracking import fold_issues

    return {
        item["id"]: "closed"
        for item in fold_issues(session, ctx, project_ids)
        if item["origin"] == "g0" and item["status"] == "closed"
    }


def projects(session, ctx, *, cursor=None, page_size=50, project_id=None, category_id=None,
             view="full"):
    _personal(session, ctx)
    # Project, product and upstream audiences follow the human requester under RLS.
    # A delegated run additionally needs its unique active writer's category grant.
    if view != "navigation":
        writer = active_xiaopai_id(session, ctx.tenant_id)
        pai_categories = select(Grant.category_id).where(
            Grant.tenant_id == ctx.tenant_id,
            Grant.principal_id == writer,
            or_(Grant.expires_at.is_(None), Grant.expires_at > func.statement_timestamp()),
        )
    filters = [Project.category_id == category_id] if category_id else []
    if project_id is None:
        # A model's sustaining container is not a G0 project: no G0 decision and
        # no fixed definition by design. Its home is the model's "现场反馈 → 型号
        # 持续工程与售后" panel, so personal project lists leave it out instead
        # of reporting it as unreadable (walkthrough N6).
        filters.append(
            or_(Project.trigger_type.is_(None), Project.trigger_type != "sustaining")
        )
    if view == "pai":
        filters.append(Project.category_id.in_(pai_categories))
    rows, next_cursor = _page(
        session,
        ctx,
        Project,
        cursor=cursor,
        page_size=page_size,
        identity=project_id,
        extra=filters,
        fields=(
            "category_id",
            "product_id",
            "owner_id",
            "name",
            "status",
            "g0_decision_id",
            "trigger_type",
        )
        + (
            ("purpose", "scope", "visibility", "revision", "current_plan_id", "created_at")
            if view == "full"
            else ()
        ),
    )
    labels = ("name", "purpose") if view == "full" else ("name",)
    categories = _heads(session, ctx, Category, {row.category_id for row in rows}, labels)
    products = _heads(
        session, ctx, Product, {row.product_id for row in rows}, ("category_id", *labels)
    )
    project_ids = {row.id for row in rows}
    links = (
        list(
            session.scalars(
                select(ProjectProductLink).where(
                    ProjectProductLink.tenant_id == ctx.tenant_id,
                    ProjectProductLink.project_id.in_(project_ids),
                )
            )
        )
        if project_ids
        else []
    )
    definitions = _heads(
        session,
        ctx,
        DefinitionRevision,
        {link.definition_id for link in links},
        (
            "category_id",
            "product_id",
            "revision",
            "title",
            "status",
            "g0_decision_id",
            "parent_definition_id",
        ),
    )
    lineage = _g0_lineage(session, ctx, definitions)
    sources = (
        list(
            session.scalars(
                select(DefinitionSource)
                .where(
                    DefinitionSource.tenant_id == ctx.tenant_id,
                    DefinitionSource.definition_id.in_(definitions),
                )
                .options(
                    load_only(
                        DefinitionSource.id,
                        DefinitionSource.definition_id,
                        DefinitionSource.artifact_id,
                        DefinitionSource.source_revision,
                    )
                )
            )
        )
        if definitions
        else []
    )
    artifacts = _heads(
        session,
        ctx,
        Artifact,
        {source.artifact_id for source in sources},
        ("category_id", "product_id", "original_id", "revision", "status", "owner_id", "visibility")
        if view == "full"
        else (),
    )
    by_definition = defaultdict(list)
    for source in sources:
        by_definition[source.definition_id].append(source)
    by_project = defaultdict(list)
    for link in links:
        by_project[link.project_id].append(link)
    visible, unavailable, blocked, containers = [], 0, [], []
    for row in rows:
        if row.trigger_type == "sustaining":
            containers.append(row)
            continue
        product, category = products.get(row.product_id), categories.get(row.category_id)
        # The G0 root remains the project's fixed definition even if later links
        # associate another model or variant. No proposal body is needed here.
        fixed = [
            (link, definitions[link.definition_id])
            for link in by_project[row.id]
            if link.definition_id in definitions
            and link.product_id == row.product_id
            and lineage.get(link.definition_id) == row.g0_decision_id
        ]
        if not product or not category or product.category_id != row.category_id or len(fixed) != 1:
            unavailable += 1
            blocked.append(row)
            continue
        link, definition = fixed[0]
        refs = by_definition[definition.id]
        if (
            definition.category_id != row.category_id
            or definition.product_id != row.product_id
            or (definition.revision != link.definition_revision)
            or any(source.artifact_id not in artifacts for source in refs)
        ):
            unavailable += 1
            blocked.append(row)
            continue
        visible.append((row, product, category, definition, refs))
    rows = [row for row, *_ in visible]
    ask_categories = (
        set(session.scalars(pai_categories.where(Grant.category_id.in_(categories))))
        if rows and view in ("work", "full") else set()
    )
    project_ids = {row.id for row in rows}
    entries = []
    if view in ("work", "full"):
        open_items = _open_items(session, ctx, project_ids, mine=view == "work")
    if view == "full":
        plans, packages, tasks = _plan_summaries(session, ctx, rows)
        finishes = _task_finishes(session, ctx, rows, plans)
        people = _heads(
            session,
            ctx,
            Principal,
            {row.owner_id for row in rows}
            | {UUID(item["owner_id"]) for items in open_items.values() for item in items},
            ("name",),
        )
        for items in open_items.values():
            for item in items:
                person = people.get(UUID(item["owner_id"]))
                item["owner_name"] = person.name if person else None
        updates = latest_work_updates(session, ctx, rows)
        from pdos_next.domain.projects.work.status_cadence import batch_cadence_states

        cadences = batch_cadence_states(
            session,
            ctx.tenant_id,
            [row.id for row in rows],
            {pid: u["created_at"] for pid, u in updates.items() if u and u.get("created_at")},
        )
        preload_source_statuses(session, artifacts.values())
        source_states = {
            identity: source_status(session, row) for identity, row in artifacts.items()
        }
        from pdos_next.domain.projects.governance.models import GovernanceEvent

        governance_present = (
            set(
                session.scalars(
                    select(GovernanceEvent.project_id)
                    .where(
                        GovernanceEvent.tenant_id == ctx.tenant_id,
                        GovernanceEvent.project_id.in_(project_ids),
                    )
                    .distinct()
                )
            )
            if project_ids
            else set()
        )
        governance_by_project = governance_summaries_batch(
            session, ctx, rows, present_ids=governance_present
        )
    from pdos_next.domain.projects.team import daily_work

    held = (
        daily_work.by_project(session, ctx, [row.id for row, *_ in visible])
        if view == "full"
        else {}
    )
    for row, product, category, definition, refs in visible:
        if view != "full":
            entry = {
                "category": {"id": str(category.id), "name": category.name},
                "product": {"id": str(product.id), "name": product.name},
                "project": {
                    "id": str(row.id),
                    "name": row.name,
                    "status": row.status,
                    "owner_id": str(row.owner_id),
                },
            }
            if view == "work":
                entry["openItems"] = open_items[row.id]
                entry["project"]["can_ask_pai"] = row.category_id in ask_categories
            entries.append(entry)
            continue
        current = all(
            source_states[source.artifact_id] == "active"
            and artifacts[source.artifact_id].revision == source.source_revision
            for source in refs
        )
        state = "current" if current else "needs_recheck"
        plan = plans.get(row.current_plan_id)
        if plan and (plan.project_id != row.id or plan.product_id != row.product_id):
            plan = None
        entries.append(
            {
                "category": {
                    "id": str(category.id),
                    "name": category.name,
                    "purpose": category.purpose,
                },
                "product": {
                    "id": str(product.id),
                    "name": product.name,
                    "purpose": product.purpose,
                },
                "project": {
                    "id": str(row.id),
                    "name": row.name,
                    "purpose": row.purpose,
                    "scope": row.scope,
                    "owner_id": str(row.owner_id),
                    "can_create_build": row.owner_id == ctx.requester_id
                    or bool(held.get(row.id, set()) & daily_work.BUILD),
                    "owner_name": people[row.owner_id].name if row.owner_id in people else None,
                    "can_ask_pai": row.category_id in ask_categories,
                    "visibility": row.visibility,
                    "revision": row.revision,
                    "status": row.status,
                    "created_at": row.created_at.isoformat(),
                    "latest_status_update": updates.get(row.id),
                    "status_cadence_configured": row.id in cadences,
                    "status_update_missing": _update_missing(row, cadences, updates),
                    "governance": governance_by_project[row.id],
                    "source_status": state,
                    "definition": {
                        "id": str(definition.id),
                        "title": definition.title,
                        "revision": definition.revision,
                        "status": definition.status,
                        "source_status": state,
                    },
                    "plan": {
                        "id": str(plan.id),
                        "revision": plan.revision,
                        "status": plan.status,
                        "forecast": {
                            "earliest_finish": finishes[row.id]["earliest"]
                            if row.id in finishes
                            else plan.earliest_finish,
                            "latest_finish": finishes[row.id]["latest"]
                            if row.id in finishes
                            else plan.latest_finish,
                        },
                    }
                    if plan
                    else None,
                    "plan_state": "available"
                    if plan
                    else "unavailable"
                    if row.current_plan_id
                    else "not_created",
                    "work_packages": packages[row.current_plan_id] if plan else [],
                    "task_count": tasks.get(row.current_plan_id, 0) if plan else None,
                },
                "openItems": open_items[row.id],
                "openItemsError": "",
            }
        )
    # The project row is readable here but its model or definition is not. Say which
    # project and whom to ask: the reader cannot work that out alone (walkthrough EN2).
    owners = _heads(session, ctx, Principal, {row.owner_id for row in blocked}, ("name",))
    withheld = [
        {
            "id": str(row.id),
            "name": row.name,
            "owner_name": owners[row.owner_id].name if row.owner_id in owners else None,
            "mine": row.owner_id == ctx.requester_id,
        }
        for row in blocked
    ]
    if project_id is not None and not entries and containers:
        product = products.get(containers[0].product_id)
        model = f"型号“{product.name}”" if product else "这个型号"
        raise DomainError(
            "NOT_FOUND",
            f"“{containers[0].name}”是{model}的售后持续工程，不是单独立项的项目，"
            "没有项目页。请在该型号项目的“现场反馈 → 型号持续工程与售后”里查看和办理。",
            404,
        )
    if project_id is not None and not entries:
        if withheld and withheld[0]["mine"]:
            # P231: only a source the proposal owner does not own is left closed at G0.
            raise DomainError(
                "NOT_FOUND",
                f"你是项目“{withheld[0]['name']}”的负责人，但它的立项资料引用了没有向你开放的原件，"
                "暂时打不开。请联系提出这次立项的人。",
                404,
            )
        if withheld:
            lead = withheld[0]["owner_name"] or "项目负责人"
            raise DomainError(
                "NOT_FOUND",
                f"你能看到项目“{withheld[0]['name']}”，但还读不到它的型号或立项资料。"
                f"请联系{lead}在项目“团队”里把你加入或重新保存成员。",
                404,
            )
        raise DomainError("NOT_FOUND", "此项目当前不可见或来源权限需要重核。", 404)
    return {
        "items": entries,
        "next_cursor": next_cursor,
        "unavailable_count": unavailable,
        "unavailable": withheld,
        "as_of": session.scalar(select(func.transaction_timestamp())).isoformat(),
    }


def run_activity(session, ctx, *, cursor=None, page_size=50, waiting=False):
    _personal(session, ctx)
    filters = [
        AgentRun.requester_id == ctx.requester_id,
        or_(AgentRun.proposal_id.is_(None), AgentRun.proposal_id.in_(select(Proposal.id))),
    ]
    anchor_scope = tuple(filters)
    if waiting:
        from pdos_next.core.run_waits import current_wait_answered

        filters.extend(
            (
                AgentRun.state == "waiting_input",
                AgentRun.reverted_at.is_(None),
                ~current_wait_answered(),
            )
        )
    rows, next_cursor = _page(
        session,
        ctx,
        AgentRun,
        cursor=cursor,
        page_size=page_size,
        extra=filters,
        anchor_extra=anchor_scope,
        fields=(
            "requester_id",
            "category_id",
            "product_id",
            "proposal_id",
            "goal",
            "state",
            "cancel_epoch",
            "created_at",
        ),
    )
    categories = _heads(
        session, ctx, Category, {row.category_id for row in rows if row.category_id}, ("name",)
    )
    return {
        "items": [
            {
                "run_id": str(row.id),
                "goal": row.goal,
                "status": row.state,
                "reading_token": f"{row.state}:{row.cancel_epoch}",
                "created_at": row.created_at.isoformat(),
                "product_id": str(row.product_id) if row.product_id else None,
                "scope": "category" if row.category_id else "personal",
                "categoryId": str(row.category_id) if row.category_id else "",
                "categoryName": categories[row.category_id].name if row.category_id else "个人",
            }
            for row in rows
            if row.category_id is None or row.category_id in categories
        ],
        "next_cursor": next_cursor,
        "as_of": session.scalar(select(func.transaction_timestamp())).isoformat(),
    }


class ProjectPage(StrictModel):
    cursor: UUID | None = None
    page_size: int = Field(default=50, ge=1, le=200)


class PortfolioPage(ProjectPage):
    view: Literal["full", "navigation", "work", "pai"] = "full"


class ActivityPage(ProjectPage):
    waiting: bool = False


class G0ReviewPage(ProjectPage):
    page_size: int = Field(default=50, ge=1, le=100)


class PersonalProjectWorkPage(ProjectPage):
    queue: Literal["receive", "verify", "tasks"]
    page_size: int = Field(default=20, ge=1, le=100)


class SearchPage(StrictModel):
    q: str = Field(min_length=1, max_length=200)
    kind: Literal[
        "all", "category", "project", "product", "proposal", "task", "issue", "file"
    ] = "all"
    cursor: str | None = Field(
        default=None,
        pattern=(
            r"^(?:category|project|product|proposal):"
            r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}:[a-f0-9]{16}$"
        ),
    )
    page_size: int = Field(default=20, ge=1, le=100)

    @field_validator("q")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请输入名称或完整 ID。")
        return value.strip()


def register_routes(app, engine, auth_dependency):
    def scope(ctx):
        return tenant_session(
            engine,
            ctx.tenant_id,
            actor_id=ctx.actor_id,
            requester_id=ctx.requester_id,
            read_snapshot=True,
        )

    @app.get("/v1/personal/projects")
    def portfolio(page: Annotated[PortfolioPage, Query()], ctx: Context = auth_dependency):
        with scope(ctx) as session:
            return projects(
                session, ctx, cursor=page.cursor, page_size=page.page_size, view=page.view
            )

    @app.get("/v1/personal/projects/{project_id}")
    def project_detail(project_id: UUID, ctx: Context = auth_dependency):
        with scope(ctx) as session:
            return projects(session, ctx, project_id=project_id)

    @app.get("/v1/personal/project-work")
    def project_work(
        page: Annotated[PersonalProjectWorkPage, Query()], ctx: Context = auth_dependency
    ):
        from pdos_next.domain.my_work.project_work import read

        with scope(ctx) as session:
            return read(
                session, ctx, queue=page.queue, cursor=page.cursor, page_size=page.page_size
            )

    @app.get("/v1/personal/run-decisions")
    def run_decisions(before: datetime | None = None, ctx: Context = auth_dependency):
        """要我决定 · 小Pai 运行分组 (D78): one category read snapshot per category.

        D426: `before` reads the next older page."""
        from pdos_next.domain.my_work.run_decisions import read

        if before is not None and before.utcoffset() is None:
            raise DomainError("VALIDATION_FAILED", "翻页时间须带时区。", 422)
        return read(engine, ctx, before=before)

    @app.get("/v1/personal/boards")
    def boards(
        projects: bool = False,
        only: Literal["reminder"] | None = None,
        ctx: Context = auth_dependency,
    ):
        """我的工作三块看板的数字与行 (D794/D796): the same read 小Pai's my_work.read uses.

        ``projects=true`` adds the person's projects with stage and health (D795, P237): the
        status card in 小Pai's welcome answers the two fixed questions from it, without a model.
        ``only=reminder`` returns just the sidebar badge's count (D902), read from the queues
        it counts and nothing else.
        """
        from pdos_next.domain.my_work.boards import read, reminder

        if only == "reminder":
            if projects:
                raise DomainError("VALIDATION_FAILED", "只读提醒数时不带项目。", 422)
            return reminder(engine, ctx)
        return read(engine, ctx, with_projects=projects, include_sources=not projects)

    @app.get("/v1/personal/run-activity")
    def activity(page: Annotated[ActivityPage, Query()], ctx: Context = auth_dependency):
        with scope(ctx) as session:
            return run_activity(
                session, ctx, cursor=page.cursor, page_size=page.page_size, waiting=page.waiting
            )

    @app.get("/v1/personal/search")
    def object_search(page: Annotated[SearchPage, Query()], ctx: Context = auth_dependency):
        from pdos_next.domain.my_work.search import search

        with scope(ctx) as session:
            _personal(session, ctx)
            return search(
                session,
                ctx,
                page.q,
                kind=page.kind,
                cursor=page.cursor,
                page_size=page.page_size,
            )

    @app.get("/v1/personal/g0-reviews")
    def g0_reviews(page: Annotated[G0ReviewPage, Query()], ctx: Context = auth_dependency):
        from pdos_next.domain.my_work.g0_reviews import read

        with scope(ctx) as session:
            return read(session, ctx, cursor=page.cursor, page_size=page.page_size)


def _update_missing(row, cadences, updates):
    """D848: one rule for "周报缺失" wherever it is counted.

    A project with its own cadence follows it; every other project is missing an update
    once five working days have passed since the last one (or since it was created), the
    same rule that reminds its owner (P252 item 2, ``status_prompt``). Before, only projects
    with a cadence counted, so managers saw none missing while owners were being reminded.
    """
    from datetime import datetime

    from pdos_next.core.clock import now
    from pdos_next.domain.projects.work import business_days
    from pdos_next.domain.projects.work.status_prompt import WORKDAYS

    if row.id in cadences:
        return bool(cadences[row.id].get("missing"))
    latest = (updates.get(row.id) or {}).get("created_at")
    anchor = (
        datetime.fromisoformat(latest.replace("Z", "+00:00"))
        if isinstance(latest, str)
        else latest or row.created_at
    )
    return business_days.is_past(anchor, WORKDAYS, now())
