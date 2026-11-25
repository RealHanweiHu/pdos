"""Run-bound personal cross-project work & attention reads (D675) under requester RR/RLS.

Answers personal queries such as "我有什么任务没完成 / 我有哪些承诺与待处理注意项"
across all currently readable categories and projects without allowing model arguments
to widen tenant, requester, category, product, project, or private-context boundaries.
"""

# The common model registry initializes before its domain children.
# ruff: noqa: I001
from functools import partial
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import and_, exists, func, or_, select

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Category, Principal, Product
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import Context, digest
from pdos_next.domain.categories.preproject.models import Proposal
from pdos_next.domain.my_work import attention as personal_attention
from pdos_next.domain.my_work import project_work as personal_project_work
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work.models import WorkCommitmentVersion, WorkTaskVersion
from pdos_next.errors import DomainError

from .execution import check_run_binding

PROJECTION = "personal-work-read/v1"
PROJECT_WORK_QUEUES = ("tasks", "commitments", "received")
ATTENTION_QUEUES = ("decide", "receive", "verify", "external")
ALL_QUEUES = (*PROJECT_WORK_QUEUES, *ATTENTION_QUEUES)
PersonalWorkQueue = Literal[
    "all",
    "tasks",
    "receive",
    "verify",
    "commitments",
    "received",
    "decide",
    "external",
]
OVERVIEW_BUCKET_LIMIT = 20


class PersonalWorkReadInput(StrictModel):
    queue: PersonalWorkQueue = Field(
        default="all",
        description=(
            "读取分组：all（默认，跨项目汇总本人全部进行中任务、待承接/待验收、承诺与注意项）、"
            "tasks（承接中/进行中/已提交任务）、receive（待承接任务与接收注意项）、"
            "verify（待本人验收与履约核对）、commitments（本人向他人的时间承诺）、"
            "received（他人向本人的时间承诺）、decide（待本人评审/决策/到期提醒）、"
            "external（外部等待与供应承诺）。"
        ),
    )
    category_id: UUID | None = Field(
        default=None,
        description="可选，仅在个人运行中按品类收窄结果；品类/项目运行不可扩大范围。",
    )
    project_id: UUID | None = Field(
        default=None,
        description="可选，按项目收窄结果；项目运行不可扩大范围。",
    )
    cursor: str | None = Field(
        default=None,
        min_length=1,
        max_length=2048,
        description="分页游标，仅在指定单一 queue（非 all）时使用。",
    )
    page_size: int = Field(default=20, ge=1, le=50)


SCHEMAS = {
    "my_work.read": PersonalWorkReadInput,
}


def _effective_scope(scope, payload: PersonalWorkReadInput):
    if scope.category_id is not None and payload.category_id not in (None, scope.category_id):
        raise DomainError("FORBIDDEN_SCOPE", "工具对象与服务器绑定范围不同。", 403)
    if scope.project_id is not None and payload.project_id not in (None, scope.project_id):
        raise DomainError("FORBIDDEN_SCOPE", "工具对象与服务器绑定范围不同。", 403)
    return (
        scope.category_id if scope.category_id is not None else payload.category_id,
        scope.product_id,
        scope.project_id if scope.project_id is not None else payload.project_id,
    )


def _public_attention_filter(ctx, page):
    """Non-private runs only expose category-visible projects, products, and proposals."""
    project_public = exists(
        select(Project.id).where(
            Project.tenant_id == ctx.tenant_id,
            Project.id == page.c.project_id,
            Project.visibility == "category",
        )
    )
    product_public = exists(
        select(Product.id).where(
            Product.tenant_id == ctx.tenant_id,
            Product.id == page.c.product_id,
            Product.visibility == "category",
        )
    )
    proposal_public = exists(
        select(Proposal.id).where(
            Proposal.tenant_id == ctx.tenant_id,
            Proposal.id == page.c.source_id,
            Proposal.effective_visibility == "category",
        )
    )
    return and_(
        or_(page.c.visibility.is_(None), page.c.visibility == "category"),
        or_(page.c.product_id.is_(None), product_public),
        or_(page.c.project_id.is_(None), project_public),
        or_(page.c.target != "proposal", proposal_public),
    )


def _read_project_work(
    session,
    ctx,
    queue,
    *,
    category_id,
    product_id,
    project_id,
    allow_private,
    cursor,
    page_size,
    as_of,
):
    committed = queue in personal_project_work.COMMITMENT_QUEUES
    base = personal_project_work._records(ctx, queue)
    if category_id is not None:
        base = base.where(WorkTaskVersion.category_id == category_id)
    if product_id is not None:
        base = base.where(WorkTaskVersion.product_id == product_id)
    if project_id is not None:
        base = base.where(WorkTaskVersion.project_id == project_id)

    private_excluded = False
    if not allow_private:
        public_filter = and_(
            WorkTaskVersion.visibility == "category",
            Product.visibility == "category",
        )
        private_excluded = bool(
            session.scalar(select(exists(base.where(~public_filter).subquery())))
        )
        base = base.where(public_filter)

    identity, created = (
        (WorkCommitmentVersion.id, WorkCommitmentVersion.created_at)
        if committed
        else (WorkTaskVersion.task_id, WorkTaskVersion.created_at)
    )
    query = base
    if cursor is not None:
        try:
            anchor_id = UUID(cursor)
        except (TypeError, ValueError, AttributeError):
            raise DomainError("VALIDATION_FAILED", "分页位置须为此队列事项 UUID。", 422) from None
        anchor = session.execute(base.where(identity == anchor_id)).mappings().first()
        if anchor is None:
            raise DomainError("FORBIDDEN_SCOPE", "分页位置已不属于当前可读队列，请刷新。", 403)
        personal_project_work._entry(anchor, ctx, queue, as_of)
        total = session.scalar(select(func.count()).select_from(base.subquery()))
        anchor_created = anchor["commitment_created_at" if committed else "task_created_at"]
        query = query.where(
            or_(created < anchor_created, and_(created == anchor_created, identity < anchor_id))
        )
    else:
        query = query.add_columns(func.count().over().label("total_records"))

    rows = (
        session.execute(query.order_by(created.desc(), identity.desc()).limit(page_size + 1))
        .mappings()
        .all()
    )
    if cursor is None:
        total = rows[0]["total_records"] if rows else 0
    entries = [personal_project_work._entry(row, ctx, queue, as_of) for row in rows]
    visible = entries[:page_size]
    has_more = len(entries) > page_size
    return {
        "total_records": total,
        "has_more": has_more,
        "next_cursor": visible[-1]["id"] if has_more else None,
        "items": visible,
    }, private_excluded


def _read_attention(
    session,
    ctx,
    queue,
    *,
    category_id,
    product_id,
    project_id,
    allow_private,
    cursor,
    page_size,
):
    if cursor is None and (
        session.scalar(select(Category.id).where(Category.tenant_id == ctx.tenant_id).limit(1))
        is None
    ):
        return {"total_records": 0, "has_more": False, "next_cursor": None, "items": []}, False

    page = personal_attention.records(ctx, queue).subquery("personal_work_attention")
    base = select(page)
    if category_id is not None:
        base = base.where(page.c.category_id == category_id)
    if product_id is not None:
        base = base.where(page.c.product_id == product_id)
    if project_id is not None:
        base = base.where(page.c.project_id == project_id)

    private_excluded = False
    if not allow_private:
        public_filter = _public_attention_filter(ctx, page)
        private_excluded = bool(
            session.scalar(select(exists(base.where(~public_filter).subquery())))
        )
        base = base.where(public_filter)

    query = base
    if cursor is not None:
        key, watermark = personal_attention._decode(cursor, ctx, queue)
        anchor = session.execute(base.where(page.c.key == key)).mappings().one_or_none()
        if anchor is None or personal_attention._watermark(anchor) != watermark:
            raise DomainError("FORBIDDEN_SCOPE", "分页来源已变化或不可读，请刷新队列。", 403)
        total = session.scalar(select(func.count()).select_from(base.subquery()))
        query = query.where(
            or_(
                page.c.recorded_at < anchor["recorded_at"],
                and_(page.c.recorded_at == anchor["recorded_at"], page.c.key < key),
            )
        )
    else:
        query = query.add_columns(func.count().over().label("total_records"))

    rows = list(
        session.execute(
            query.order_by(page.c.recorded_at.desc(), page.c.key.desc()).limit(page_size + 1)
        ).mappings()
    )
    if cursor is None:
        total = rows[0]["total_records"] if rows else 0
    selected = rows[:page_size]
    has_more = len(rows) > page_size
    return {
        "total_records": total,
        "has_more": has_more,
        "next_cursor": personal_attention._cursor(ctx, queue, selected[-1]) if has_more else None,
        "items": [personal_attention.entry(row, ctx, queue) for row in selected],
    }, private_excluded


class PersonalWorkReads:
    def __init__(self, store, commands):
        self.store, self.commands = store, commands

    def call(self, scope, arguments, *, name="my_work.read"):
        payload = tool_arguments(SCHEMAS[name], arguments)
        if scope.isolation != "main":
            raise DomainError("FORBIDDEN_SCOPE", "个人工作读取仅在主对话运行中可用。", 403)
        if payload.queue == "all" and payload.cursor is not None:
            raise DomainError(
                "VALIDATION_FAILED",
                "汇总模式不支持分页游标，请指定具体 queue 后翻页。",
                422,
            )
        category_id, product_id, project_id = _effective_scope(scope, payload)

        with self.store.transaction(scope) as (writer_session, run):
            check_run_binding(run, scope, for_write=False)
            self.store.authority(writer_session, scope)
            if "internal" not in run.data_categories:
                raise DomainError("FORBIDDEN_SCOPE", "本运行未绑定内部业务资料出站类别。", 403)

        # Always open a read-only personal RR/RLS snapshot bound to the Run's
        # stored Human requester; model arguments can never supply a principal.
        with tenant_session(
            self.store.engine,
            scope.tenant_id,
            actor_id=scope.requester_id,
            requester_id=scope.requester_id,
            category_id=None,
            read_snapshot=True,
        ) as session:
            run = session.get(AgentRun, scope.run_id)
            check_run_binding(run, scope, for_write=False)
            actor = session.get(Principal, run.requester_id)
            if actor is None or not actor.active or actor.kind != "human":
                raise DomainError("FORBIDDEN_SCOPE", "个人工作读取请求者已不可用。", 403)
            ctx = Context(run.tenant_id, run.requester_id, run.requester_id, category_id=None)
            allow_private = bool(run.private_context)
            as_of = personal_project_work._aware(
                session.scalar(select(func.transaction_timestamp()))
            )
            scope_view = {
                "category_id": str(category_id) if category_id is not None else None,
                "product_id": str(product_id) if product_id is not None else None,
                "project_id": str(project_id) if project_id is not None else None,
            }
            if payload.queue == "all":
                limit = min(payload.page_size, OVERVIEW_BUCKET_LIMIT)
                buckets, summary = {}, {}
                private_excluded = False
                for queue in PROJECT_WORK_QUEUES:
                    bucket, excluded = _read_project_work(
                        session,
                        ctx,
                        queue,
                        category_id=category_id,
                        product_id=product_id,
                        project_id=project_id,
                        allow_private=allow_private,
                        cursor=None,
                        page_size=limit,
                        as_of=as_of,
                    )
                    buckets[queue] = bucket
                    summary[queue] = bucket["total_records"]
                    private_excluded = private_excluded or excluded
                for queue in ATTENTION_QUEUES:
                    bucket, excluded = _read_attention(
                        session,
                        ctx,
                        queue,
                        category_id=category_id,
                        product_id=product_id,
                        project_id=project_id,
                        allow_private=allow_private,
                        cursor=None,
                        page_size=limit,
                    )
                    buckets[queue] = bucket
                    summary[queue] = bucket["total_records"]
                    private_excluded = private_excluded or excluded
                result = {
                    "projection": PROJECTION,
                    "principal_id": str(ctx.requester_id),
                    "as_of": as_of.isoformat(),
                    "queue": "all",
                    "scope": scope_view,
                    "summary": summary,
                    "buckets": buckets,
                    "private_items_excluded": private_excluded,
                }
            elif payload.queue in PROJECT_WORK_QUEUES:
                bucket, private_excluded = _read_project_work(
                    session,
                    ctx,
                    payload.queue,
                    category_id=category_id,
                    product_id=product_id,
                    project_id=project_id,
                    allow_private=allow_private,
                    cursor=payload.cursor,
                    page_size=payload.page_size,
                    as_of=as_of,
                )
                result = {
                    "projection": PROJECTION,
                    "principal_id": str(ctx.requester_id),
                    "as_of": as_of.isoformat(),
                    "queue": payload.queue,
                    "scope": scope_view,
                    **bucket,
                    "private_items_excluded": private_excluded,
                }
            else:
                bucket, private_excluded = _read_attention(
                    session,
                    ctx,
                    payload.queue,
                    category_id=category_id,
                    product_id=product_id,
                    project_id=project_id,
                    allow_private=allow_private,
                    cursor=payload.cursor,
                    page_size=payload.page_size,
                )
                result = {
                    "projection": PROJECTION,
                    "principal_id": str(ctx.requester_id),
                    "as_of": as_of.isoformat(),
                    "queue": payload.queue,
                    "scope": scope_view,
                    **bucket,
                    "private_items_excluded": private_excluded,
                }

        with self.store.transaction(scope) as (writer_session, current_run):
            self.store.authority(writer_session, scope)
            check_run_binding(current_run, scope, for_write=False)
        return result

    def restore(self, scope, arguments, previous, *, name="my_work.read"):
        current = self.call(scope, arguments, name=name)
        if (
            not isinstance(previous, dict)
            or not isinstance(previous.get("as_of"), str)
            or not isinstance(current, dict)
            or not isinstance(current.get("as_of"), str)
        ):
            raise DomainError("SOURCE_STALE", "本人工作事项的观测时刻无法核对，请重新读取。")
        normalized = {**current, "as_of": previous["as_of"]}
        if digest(normalized) != digest(previous):
            raise DomainError("SOURCE_STALE", "本人工作事项当前版本或权限已变化，请重新读取。")
        return normalized

    def handlers(self):
        return {name: partial(self.call, name=name) for name in SCHEMAS}

    def restores(self):
        return {name: partial(self.restore, name=name) for name in SCHEMAS}
