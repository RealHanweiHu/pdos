"""Run-bound personal cross-project work & attention reads (D675) under requester RR/RLS.

Answers personal queries such as "我有什么任务没完成 / 我有哪些承诺与待处理注意项"
across all currently readable categories and projects without allowing model arguments
to widen tenant, requester, category, product, project, or private-context boundaries.
"""

# The common model registry initializes before its domain children.
# ruff: noqa: I001
from collections import Counter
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
from pdos_next.domain.projects.work.models import WorkTaskVersion
from pdos_next.errors import DomainError

from .execution import check_run_binding

PROJECTION = "personal-work-read/v1"
# P253 step 3: internal commitments are retired, so only the task list is read here.
PROJECT_WORK_QUEUES = ("tasks",)
ATTENTION_QUEUES = ("decide", "receive", "verify", "external")
ALL_QUEUES = (*PROJECT_WORK_QUEUES, *ATTENTION_QUEUES)
PersonalWorkQueue = Literal[
    "all",
    "projects",
    "weekly",
    "readiness",
    "tasks",
    "receive",
    "verify",
    "decide",
    "external",
]
OVERVIEW_BUCKET_LIMIT = 20
BOARD_ROW_LIMIT = 10
# P222: a completed read that returned the requester's private work to a run that is
# not a private-context run. The write and public-egress guard looks for this mark.
PRIVATE_MARK = "private_items_included"


class PersonalWorkReadInput(StrictModel):
    queue: PersonalWorkQueue = Field(
        default="all",
        description=(
            "读取分组：all（默认，跨项目汇总本人全部进行中任务、待开始/待验收与注意项；"
            "个人对话中同时返回与“我的工作”页一致的三块看板数字和本人可读项目的阶段与健康度）、"
            "projects（仅个人对话：本人可读项目的阶段、健康度、下一门禁与计划状态）、"
            "weekly（仅个人对话：与经理驾驶舱和项目周报页同一份数字——延期、超成本、"
            "本周新开与关闭问题、通过节点、未发周报、资源冲突）、"
            "readiness（仅个人对话：诊断工作区与首次立项/NPI 缺口——"
            "NPI 框架发布、同事与 G0 评审人、品类及小Pai 授权、资料库计数、技能开关与起步项）、"
            "tasks（待开始/进行中/待验收任务）、receive（待开始任务与接收注意项）、"
            "verify（待本人验收）、decide（待本人评审/决策/到期提醒）、"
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
    project_query: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="可选，仅个人对话：按项目名称或代号关键词收窄到本人当前可读的匹配项目。",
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


# P7 (W12): the reply used to carry `active`, `tasks`, `received` and `in_progress` as read.
# The names the pages use go with the result; they are fixed text, appended with the result
# and never part of the prompt prefix.
WORDING = {
    "note": (
        "对用户说明时使用这里的中文叫法，不要写出 tasks、verify、in_progress 这类内部名称；"
        "时间写成“11月29日 10:00”这样的形式。"
    ),
    "queues": {
        "decide": "要我决定", "receive": "要我接收", "verify": "要我验证", "tasks": "我的任务",
        "external": "等外部回复",
        "projects": "我的项目", "weekly": "项目周报", "readiness": "工作区与立项就绪度",
    },
    "boards": {"decide": "要我决定", "do": "要我干活", "wait": "等别人"},
    "kinds": {
        "decide": "待决定", "receive": "待接收", "pai": "小Pai 的候选或提问", "task": "任务",
        "submitted": "已提交、等对方验收的任务", "verify": "待验证", "risk": "风险",
        "external": "等外部回复",
    },
    "states": {
        "proposed": "待开始", "assigned": "待开始", "accepted": "待开始", "in_progress": "进行中",
        "submitted": "待验收", "completed": "已完成", "cancelled": "已取消",
        "waiting_decision": "等你决定", "waiting_reply": "等你回复", "open": "未办",
        "overdue": "已逾期", "pending": "未到期",
    },
}


def _is_personal(run):
    """A personal conversation: bound to no category, model, proposal or project."""
    return all(
        getattr(run, key, None) is None
        for key in ("category_id", "product_id", "proposal_id", "project_id")
    )


def _overview(engine, ctx, *, projects_only, category_id, project_id):
    """Use the same project projection as the page, applying requested scope before paging."""
    from pdos_next.domain.my_work import boards
    from pdos_next.domain.my_work.views import projects

    if projects_only or category_id or project_id:
        with tenant_session(engine, ctx.tenant_id, actor_id=ctx.actor_id,
                            requester_id=ctx.requester_id, read_snapshot=True) as session:
            page = projects(session, ctx, category_id=category_id, project_id=project_id,
                            page_size=boards.QUEUE_PAGE)
        return None, _project_counts([boards.project_view(row) for row in page["items"]],
                                     page["unavailable_count"], bool(page["next_cursor"]))
    page = boards.read(engine, ctx, with_projects=True)
    return _format_overview(page)


def _format_overview(page):
    return {
        # `reminder` is the sidebar badge (a sum over these same rows). Given to the model
        # it was reported as 31 further items on top of the 30 it had already listed.
        "counts": {key: value for key, value in page["counts"].items() if key != "reminder"},
        "kinds": page["kinds"],
        "boards": {
            name: [
                {key: row[key] for key in ("kind", "title", "project", "due", "late", "state")}
                for row in rows[:BOARD_ROW_LIMIT]
            ]
            for name, rows in page["boards"].items()
        },
        "truncated": page["truncated"],
        "unavailable_runs": page["unavailable_runs"],
    }, _project_counts(
        page["projects"], page["unavailable_projects"], "projects" in page["truncated"]
    )


def _bucket_from_board_page(page, limit):
    items = list((page or {}).get("items") or ())
    visible = items[:limit]
    has_more = len(items) > limit or bool((page or {}).get("next_cursor"))
    # D877: the board page is cut to the browser's window, but it still carries the
    # queue's full count; the page shows that count, so 小Pai reports the same one.
    total = (page or {}).get("total_records")
    if not isinstance(total, int) or isinstance(total, bool):
        total = len(items) if not has_more else max(len(items), limit)
    return {
        "total_records": total,
        "has_more": has_more,
        "next_cursor": (page or {}).get("next_cursor") if has_more else None,
        "items": visible,
    }


def _any_private_in_board_sources(session, ctx, page):
    """Lightweight single-query privacy check for items already loaded by boards.read()."""
    if any(item.get("private") for item in page.get("projects") or ()):
        return True
    project_ids, proposal_ids = set(), set()
    for queue_page in (page.get("project_work") or {}).values():
        for item in queue_page.get("items") or ():
            pid = (item.get("project") or {}).get("id")
            if pid:
                project_ids.add(UUID(str(pid)))
    for queue_page in (page.get("attention") or {}).values():
        for item in queue_page.get("items") or ():
            pid = (item.get("project") or {}).get("id")
            if pid:
                project_ids.add(UUID(str(pid)))
            if item.get("target") == "proposal":
                sid = (item.get("source") or {}).get("id")
                if sid:
                    proposal_ids.add(UUID(str(sid)))
    if project_ids and session.scalar(
        select(
            exists().where(
                Project.tenant_id == ctx.tenant_id,
                Project.id.in_(project_ids),
                Project.visibility != "category",
            )
        )
    ):
        return True
    if proposal_ids and session.scalar(
        select(
            exists().where(
                Proposal.tenant_id == ctx.tenant_id,
                Proposal.id.in_(proposal_ids),
                Proposal.effective_visibility != "category",
            )
        )
    ):
        return True
    return False


def _project_counts(items, unavailable_count, has_more):
    # D880: counted as the manager cockpit counts (`rules.slip`), not by delay_days > 0.
    states = Counter(item.get("delay_state") for item in items)
    complete = not has_more and not unavailable_count
    return {
        "items": items, "returned": len(items), "total_records": len(items) if complete else None,
        "unavailable_count": unavailable_count,
        "has_more": has_more,
        "summary": {
            "health_counts": dict(Counter(item["health"] or "待核对" for item in items)),
            "delayed": states["late"],
            "delay_unknown": states["unknown"],
            "complete": complete,
        },
    }


def _weekly(session, ctx):
    """The weekly page's own figures and the cockpit's own counts (D981); nothing recounted.

    The page's plain text and dates are left out: they move with the clock, and a resumed run
    compares this result with the one it already used.
    """
    from pdos_next.domain.projects.cockpit import weekly

    page = weekly.brief(session, ctx)

    def named(lines, *fields):
        return [
            {key: line[key] for key in ("id", "name", "owner", *fields)}
            for line in lines[:OVERVIEW_BUCKET_LIMIT]
        ]

    identities = [UUID(line["id"]) for line in page["projects"]]
    private = bool(identities) and session.scalar(
        select(
            exists().where(
                Project.tenant_id == ctx.tenant_id,
                Project.id.in_(identities),
                Project.visibility != "category",
            )
        )
    )
    return {
        "period": "最近七天",
        "headline": page["headline"],
        "cockpit": page["cockpit"],
        "delayed": named(page["delayed"], "next_node", "delay_days"),
        "over_cost": named(page["over_cost"], "cost_delta", "currency", "cost_note"),
        "issue_changes": named(page["issue_changes"], "opened", "closed", "open_issues"),
        "basis": page["basis"],
    }, bool(private)


def _getting_started(session, ctx):
    """Same cold-start steps as the page card (D90, OB-8); omitted once done or dismissed."""
    from pdos_next.domain.my_work import getting_started

    return getting_started.assistant_summary(session, ctx)


def _readiness(session, ctx):
    """Deterministic workspace & NPI readiness diagnostics under requester RLS (S5)."""
    from pdos_next.domain.my_work import getting_started

    return getting_started.readiness_diagnostics(session, ctx)


def private_read(session, run):
    """Whether this conversation's ledger holds a personal read that returned private work.

    The reply of that run stays in the conversation's history, so every later run of the
    same conversation carries it too (P222).
    """
    from pdos_next.agent.session.models import AgentToolCall

    return session.scalar(
        select(
            exists().where(
                AgentRun.tenant_id == run.tenant_id,
                AgentRun.session_id == run.session_id,
                AgentToolCall.tenant_id == AgentRun.tenant_id,
                AgentToolCall.run_id == AgentRun.id,
                AgentToolCall.state == "completed",
                AgentToolCall.result["projection"].astext == PROJECTION,
                AgentToolCall.result[PRIVATE_MARK].astext == "true",
            )
        )
    )


def guard_private_read(store, scope, tool):
    """P222: private work read into a non-private personal conversation stays in its replies.

    The conversation may answer with it, but may not prepare or perform a write or send a
    public search afterwards: nothing downstream of a non-private run is checked for
    private content. That work is done in the project, whose runs are private, or in a
    new conversation.
    """
    if scope.private_context:
        return
    with store.transaction(scope) as (session, run):
        tainted = private_read(session, run)
    if tainted:
        raise DomainError(
            "FORBIDDEN_SCOPE",
            "这段对话读取过你的私有项目事项，不能在这里写入或联网检索；"
            "请进入对应项目办理，或新开一段对话。",
            403,
            detail={"reason_key": "personal_private_work_read", "tool": tool},
        )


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
    mark_private=False,
):
    base = personal_project_work._records(ctx, queue)
    if category_id is not None:
        base = base.where(WorkTaskVersion.category_id == category_id)
    if product_id is not None:
        base = base.where(WorkTaskVersion.product_id == product_id)
    if project_id is not None:
        base = base.where(WorkTaskVersion.project_id == project_id)

    # Whether private rows exist in this queue: left out of a filtered read (D675), or
    # returned and marked in a personal one (P222).
    private_excluded = False
    if not allow_private or mark_private:
        public_filter = and_(
            WorkTaskVersion.visibility == "category",
            Product.visibility == "category",
        )
        private_excluded = bool(
            session.scalar(select(exists(base.where(~public_filter).subquery())))
        )
        if not allow_private:
            base = base.where(public_filter)

    identity, created = WorkTaskVersion.task_id, WorkTaskVersion.created_at
    query = base
    if cursor is not None:
        try:
            anchor_id = UUID(cursor)
        except (TypeError, ValueError, AttributeError):
            raise DomainError("VALIDATION_FAILED", "分页位置须为此队列事项 UUID。", 422) from None
        anchor = session.execute(base.where(identity == anchor_id)).mappings().first()
        if anchor is None:
            raise DomainError("FORBIDDEN_SCOPE", "分页位置已不属于当前可读队列，请刷新。", 403)
        personal_project_work._entry(
            anchor, ctx, queue, as_of,
            names=personal_project_work._principal_names(session, ctx, [anchor], queue),
        )
        total = session.scalar(select(func.count()).select_from(base.subquery()))
        anchor_created = anchor["task_created_at"]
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
    # D891: the page's names (assignee, recipient), so 小Pai does not report them empty.
    names = personal_project_work._principal_names(session, ctx, rows, queue)
    entries = [personal_project_work._entry(row, ctx, queue, as_of, names=names) for row in rows]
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
    mark_private=False,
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
    if not allow_private or mark_private:
        public_filter = _public_attention_filter(ctx, page)
        private_excluded = bool(
            session.scalar(select(exists(base.where(~public_filter).subquery())))
        )
        if not allow_private:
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
        if payload.cursor is not None and payload.queue in {
            "all", "projects", "weekly", "readiness",
        }:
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
            # P222: a personal conversation is read by its requester only, so it shows
            # the requester's own work in private projects too, exactly as the page does.
            # A category or project conversation keeps the filter (D675).
            personal = _is_personal(run)
            if payload.queue in {"projects", "weekly"} and not personal:
                raise DomainError(
                    "FORBIDDEN_SCOPE",
                    "项目列表与跨项目周报只在个人对话中可读；项目对话请读取当前项目。",
                    403,
                )
            if payload.queue == "readiness" and not personal:
                raise DomainError(
                    "FORBIDDEN_SCOPE", "工作区与立项就绪度诊断只在个人对话中可读。", 403
                )
            # D900: in a bound conversation the name filter is set aside, not refused. The
            # result is what the same call without it returns, so nothing is widened; refusing
            # left a named-task question with no read at all.
            query_set_aside = payload.project_query is not None and not personal
            matched_projects = None
            query_not_found = False
            if personal and payload.project_query and project_id is None:
                from pdos_next.domain.my_work import boards
                from pdos_next.domain.my_work.views import projects as read_projects

                needle = payload.project_query.strip().lower()
                page = read_projects(
                    session, ctx, category_id=category_id, page_size=boards.QUEUE_PAGE
                )
                hits = [
                    row for row in page["items"]
                    if needle in str(row.get("name", "")).lower()
                    or needle in str(row.get("code", "")).lower()
                    or needle in str(row.get("category_name", "")).lower()
                ]
                matched_projects = [
                    {"project_id": str(row["project_id"]), "name": row.get("name")}
                    for row in hits[:10]
                ]
                if len(hits) == 1:
                    project_id = UUID(str(hits[0]["project_id"]))
                elif not hits:
                    query_not_found = True
            allow_private = bool(run.private_context) or personal
            mark_private = personal and not run.private_context
            as_of = personal_project_work._aware(
                session.scalar(select(func.transaction_timestamp()))
            )
            scope_view = {
                "category_id": str(category_id) if category_id is not None else None,
                "product_id": str(product_id) if product_id is not None else None,
                "project_id": str(project_id) if project_id is not None else None,
            }
            if payload.queue == "readiness":
                result = {
                    "projection": PROJECTION,
                    "principal_id": str(ctx.requester_id),
                    "as_of": as_of.isoformat(),
                    "queue": "readiness",
                    "scope": scope_view,
                    "readiness": _readiness(session, ctx),
                    "private_items_excluded": False,
                }
            elif payload.queue == "weekly":
                figures, private_seen = _weekly(session, ctx)
                result = {
                    "projection": PROJECTION,
                    "principal_id": str(ctx.requester_id),
                    "as_of": as_of.isoformat(),
                    "queue": "weekly",
                    "weekly": figures,
                    "private_items_excluded": False,
                    "_private_seen": private_seen,
                }
                if any(value is not None for value in scope_view.values()):
                    result["scope_note"] = "周报按本人可读的全部项目汇总，不按品类或项目收窄。"
            elif payload.queue == "projects":
                result = {
                    "projection": PROJECTION,
                    "principal_id": str(ctx.requester_id),
                    "as_of": as_of.isoformat(),
                    "queue": "projects",
                    "scope": scope_view,
                    "private_items_excluded": False,
                }
            elif payload.queue == "all":
                limit = min(payload.page_size, OVERVIEW_BUCKET_LIMIT)
                use_board_fast_path = (
                    personal
                    and all(value is None for value in scope_view.values())
                    and _overview is _DEFAULT_OVERVIEW
                    and _read_project_work is _DEFAULT_READ_PROJECT_WORK
                    and _read_attention is _DEFAULT_READ_ATTENTION
                )
                if use_board_fast_path:
                    from pdos_next.domain.my_work import boards

                    board_page = boards.read(
                        self.store.engine, ctx, with_projects=True, include_sources=True
                    )
                    buckets, summary = {}, {}
                    for queue in PROJECT_WORK_QUEUES:
                        bucket = _bucket_from_board_page(
                            (board_page.get("project_work") or {}).get(queue), limit
                        )
                        buckets[queue] = bucket
                        summary[queue] = bucket["total_records"]
                    for queue in ATTENTION_QUEUES:
                        bucket = _bucket_from_board_page(
                            (board_page.get("attention") or {}).get(queue), limit
                        )
                        buckets[queue] = bucket
                        summary[queue] = bucket["total_records"]
                    private_seen = (
                        _any_private_in_board_sources(session, ctx, board_page)
                        if mark_private
                        else False
                    )
                    result = {
                        "projection": PROJECTION,
                        "principal_id": str(ctx.requester_id),
                        "as_of": as_of.isoformat(),
                        "queue": "all",
                        "scope": scope_view,
                        "summary": summary,
                        "buckets": buckets,
                        "private_items_excluded": False,
                        "_private_seen": private_seen,
                        "_board_page": board_page,
                    }
                else:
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
                            mark_private=mark_private,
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
                            mark_private=mark_private,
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
                        "private_items_excluded": private_excluded and not allow_private,
                        "_private_seen": private_excluded and allow_private,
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
                    mark_private=mark_private,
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
                    "private_items_excluded": private_excluded and not allow_private,
                    "_private_seen": private_excluded and allow_private,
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
                    mark_private=mark_private,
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
                    "private_items_excluded": private_excluded and not allow_private,
                    "_private_seen": private_excluded and allow_private,
                }

            included = bool(result.pop("_private_seen", False)) and mark_private
            board_page = result.pop("_board_page", None)
            if query_set_aside:
                result["project_query_note"] = (
                    "按项目名称筛选只在个人对话中可用；当前对话已绑定具体范围，"
                    "以下是该范围内的整体结果，按事项名称查看即可。"
                )
            if (
                personal
                and payload.queue == "all"
                and all(value is None for value in scope_view.values())
            ):
                guide = _getting_started(session, ctx)
                if guide is not None:
                    result["getting_started"] = guide
                    # P242/P249: include live readiness gaps in default personal reads during
                    # cold-start onboarding; once setup is complete, use queue="readiness".
                    result["readiness"] = _readiness(session, ctx)
        if personal and payload.queue in {"all", "projects"}:
            if board_page is not None:
                overview, project_list = _format_overview(
                    {**board_page, "projects": [dict(item) for item in board_page["projects"]]}
                )
            else:
                overview, project_list = _overview(
                    self.store.engine, ctx, projects_only=payload.queue == "projects",
                    category_id=category_id, project_id=project_id,
                )
            if overview is not None:
                result["overview"] = overview
            if matched_projects is not None:
                result["matched_projects"] = matched_projects
                if query_not_found:
                    project_list = _project_counts([], project_list["unavailable_count"], False)
                    result["project_query_note"] = (
                        f"在本人当前可读项目中未找到名称包含「{payload.project_query}」的项目。"
                    )
                elif len(matched_projects) > 1:
                    hit_ids = {item["project_id"] for item in matched_projects}
                    filtered = [
                        item for item in project_list["items"]
                        if str(item.get("project_id")) in hit_ids
                    ]
                    project_list = _project_counts(
                        filtered, project_list["unavailable_count"], False
                    )
            result["projects"] = project_list
            included = included or (
                mark_private and any(item.pop("private") for item in project_list["items"])
            )
            for item in project_list["items"]:
                item.pop("private", None)
                # Every listed project is in progress; the stored value is always "active".
                item.pop("status", None)
        result["wording"] = WORDING
        result[PRIVATE_MARK] = bool(included)
        if included:
            # Said in the result so the reply does not offer what this conversation's
            # guard will refuse (guard_private_read).
            result["handling_note"] = (
                "结果含本人私有项目的事项：本对话可以据此回答和给出建议；"
                "登记、确认等办理动作须由本人进入对应项目进行，本对话不能代为准备或联网检索。"
            )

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


_DEFAULT_OVERVIEW = _overview
_DEFAULT_READ_PROJECT_WORK = _read_project_work
_DEFAULT_READ_ATTENTION = _read_attention
