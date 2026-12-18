"""Read-only attention derived from current business facts in one personal RR scope."""

import base64
import binascii
import json
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select, union_all
from sqlalchemy.orm import aliased

from pdos_next.core import (
    models as registered_models,  # noqa: F401 -- registry before domain children
)
from pdos_next.core.models import Category, Principal, Product
from pdos_next.domain.my_work.attention_common import QUEUES, VERSION
from pdos_next.domain.my_work.views import _personal
from pdos_next.domain.projects.models import Project
from pdos_next.errors import DomainError


def records(ctx, queue=None):
    from pdos_next.domain.automations import template_attention as automation_template_attention
    from pdos_next.domain.my_work import attention_decisions as personal_attention_decisions
    from pdos_next.domain.my_work import attention_due_prompts as personal_attention_due_prompts
    from pdos_next.domain.my_work import attention_external_wait as personal_attention_external_wait
    from pdos_next.domain.my_work import attention_project_risk as personal_attention_project_risk
    from pdos_next.domain.my_work import (
        attention_supply_commitment as personal_attention_supply_commitment,
    )
    from pdos_next.domain.my_work import attention_test_failure as personal_attention_test_failure
    from pdos_next.domain.my_work import attention_verification as personal_attention_verification
    from pdos_next.domain.my_work import attention_work as personal_attention_work
    from pdos_next.domain.projects.governance import overdue_conditions
    from pdos_next.domain.projects.governance import review_pack as stage_review_pack
    from pdos_next.domain.projects.npi import missing_template as process_template_missing
    from pdos_next.domain.projects.work import due_dates as task_due_dates
    from pdos_next.domain.projects.work import followup as project_owner_followup
    from pdos_next.domain.projects.work import status_auto as project_owner_status_auto
    from pdos_next.domain.projects.work import status_prompt as project_owner_status_prompt

    adapter_queue = queue if isinstance(queue, str) else None
    # Many attention rows share a project. Read its authorized header once, then
    # reuse it for both the G0 risk binding and the final projection.
    projects = (
        select(
            Project.tenant_id,
            Project.category_id,
            Project.product_id,
            Project.id,
            Project.name,
            Project.owner_id,
            Project.visibility,
            Project.g0_decision_id,
        )
        .where(Project.tenant_id == ctx.tenant_id)
        .cte("attention_project_heads")
        .prefix_with("MATERIALIZED")
    )
    sources = union_all(
        *(
            query
            for adapter in (
                personal_attention_work,
                personal_attention_external_wait,
                personal_attention_decisions,
                personal_attention_verification,
                # P265 (D824): a failed formal test without its quality issue, to the run owner.
                personal_attention_test_failure,
                personal_attention_supply_commitment,
                # D71/D190 and D75: deterministic escalations to the project owner.
                project_owner_followup,
                # P252 item 2: weekly status update by default, unless a cadence is set.
                project_owner_status_prompt,
                # P290: today's automatic report, one that could not go out, one to complete.
                project_owner_status_auto,
                # P252 item 4 (D823): the current stage's review pack is ready to submit.
                stage_review_pack,
                overdue_conditions,
                task_due_dates,
                # P254: categories still without a process template, to administrators.
                process_template_missing,
                automation_template_attention,
                # D689/D446: deterministic due prompts to the person holding the fact.
                personal_attention_due_prompts,
            )
            for query in adapter.queries(ctx, adapter_queue)
        ),
        *personal_attention_project_risk.queries(
            ctx, adapter_queue, project=aliased(Project, projects)
        ),
    ).subquery("attention_sources")
    c = sources.c
    where_clauses = [
        c.tenant_id == ctx.tenant_id,
        c.responsible_id == ctx.requester_id,
        or_(c.product_id.is_(None), Product.id.is_not(None)),
        or_(c.project_id.is_(None), projects.c.id.is_not(None)),
    ]
    if isinstance(queue, str):
        where_clauses.append(c.queue == queue)
    elif queue is not None:
        where_clauses.append(c.queue.in_(tuple(queue)))
    return (
        select(
            *c,
            Category.name.label("category_name"),
            Product.name.label("product_name"),
            projects.c.name.label("project_name"),
            Principal.name.label("responsible_name"),
        )
        .select_from(sources)
        .join(
            Category,
            and_(
                Category.tenant_id == c.tenant_id,
                Category.id == c.category_id,
            ),
        )
        .outerjoin(
            Product,
            and_(
                Product.tenant_id == c.tenant_id,
                Product.category_id == c.category_id,
                Product.id == c.product_id,
            ),
        )
        .outerjoin(
            projects,
            and_(
                projects.c.tenant_id == c.tenant_id,
                projects.c.category_id == c.category_id,
                projects.c.product_id == c.product_id,
                projects.c.id == c.project_id,
                or_(c.owner_id.is_(None), projects.c.owner_id == c.owner_id),
                or_(c.visibility.is_(None), projects.c.visibility == c.visibility),
            ),
        )
        .join(
            Principal,
            and_(
                Principal.tenant_id == c.tenant_id,
                Principal.id == c.responsible_id,
            ),
        )
        .where(*where_clauses)
    )


def _invalid():
    raise DomainError("VERSION_CONFLICT", "注意项的来源或当前责任无法核对，请刷新。")


def _time(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _invalid()
    return value.astimezone(UTC).isoformat()


def entry(row, ctx, queue):
    if (
        row["tenant_id"] != ctx.tenant_id
        or row["responsible_id"] != ctx.requester_id
        or row["queue"] != queue
        or row["target"] not in {"proposal", "project", "category"}
    ):
        _invalid()
    for field in ("key", "kind", "title", "reason", "state", "responsibility"):
        if not isinstance(row[field], str) or not row[field].strip():
            _invalid()
    if row["target"] == "project" and row["project_id"] is None:
        _invalid()
    for field in ("revision", "epoch"):
        if row[field] is not None and (type(row[field]) is not int or row[field] < 1):
            _invalid()
    if bool(row["blocked_code"]) != bool(row["blocked_message"]):
        _invalid()
    result = {
        "id": row["key"],
        "kind": row["kind"],
        "queue": queue,
        "source": {
            "id": str(row["source_id"]),
            "version_id": str(row["version_id"]) if row["version_id"] else None,
            "revision": row["revision"],
            "epoch": row["epoch"],
        },
        "responsible": {"id": str(row["responsible_id"]), "name": row["responsible_name"]},
        **{
            key: row[key]
            for key in ("title", "reason", "state", "responsibility", "target", "details")
        },
        **{key: _time(row[key]) if row[key] else None for key in ("due_at", "valid_until")},
        "recorded_at": _time(row["recorded_at"]),
        "blocked": {"code": row["blocked_code"], "message": row["blocked_message"]}
        if row["blocked_code"]
        else None,
    }
    for kind in ("category", "product", "project"):
        result[kind] = (
            {"id": str(row[kind + "_id"]), "name": row[kind + "_name"]}
            if row[kind + "_id"]
            else None
        )
    return result


def _watermark(row):
    return [
        str(row["version_id"]) if row["version_id"] else None,
        row["revision"],
        row["epoch"],
        _time(row["recorded_at"]),
    ]


def _cursor(ctx, queue, row):
    data = [VERSION, str(ctx.tenant_id), str(ctx.requester_id), queue, row["key"], _watermark(row)]
    return (
        base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def cursor_for_item(ctx, queue, item):
    """Build the exact same pagination cursor from a projected attention entry."""
    source = item["source"]
    watermark = [
        source["version_id"],
        source["revision"],
        source["epoch"],
        item["recorded_at"],
    ]
    data = [VERSION, str(ctx.tenant_id), str(ctx.requester_id), queue, item["id"], watermark]
    return (
        base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def _decode(cursor, ctx, queue):
    try:
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= 2048:
            raise ValueError()
        data = json.loads(
            base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        )
        if (
            not isinstance(data, list)
            or len(data) != 6
            or data[:4] != [VERSION, str(ctx.tenant_id), str(ctx.requester_id), queue]
            or not isinstance(data[4], str)
            or not isinstance(data[5], list)
            or len(data[5]) != 4
        ):
            raise ValueError()
        return data[4], data[5]
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError, RecursionError):
        raise DomainError(
            "VALIDATION_FAILED", "分页位置不属于当前本人队列，请刷新。", 422
        ) from None


def read(s, ctx, queue, cursor=None, page_size=20):
    _personal(s, ctx)
    if (
        s.info.get("read_snapshot") is not True
        or s.info.get("scope") != (ctx.tenant_id, ctx.actor_id, ctx.requester_id, None)
        or ctx.agent_run_id is not None
        or ctx.run_id is not None
    ):
        raise DomainError("FORBIDDEN_SCOPE", "注意项须使用本人只读快照事务。", 403)
    if queue not in QUEUES or type(page_size) is not int or not 1 <= page_size <= 100:
        raise DomainError("VALIDATION_FAILED", "注意项分组或每页数量无效。", 422)
    header = {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "queue": queue,
        "as_of": _time(s.scalar(select(func.transaction_timestamp()))),
    }
    # Every attention row inner-joins a visible category in this same RLS snapshot.
    # A cursor still needs its original anchor checked after a grant is revoked.
    if cursor is None and s.scalar(
        select(Category.id).where(Category.tenant_id == ctx.tenant_id).limit(1)
    ) is None:
        return {**header, "items": [], "total_records": 0, "next_cursor": None}
    page = records(ctx, queue).subquery("current_attention")
    query = select(page)
    if cursor is not None:
        key, watermark = _decode(cursor, ctx, queue)
        anchor = s.execute(query.where(page.c.key == key)).mappings().one_or_none()
        if anchor is None or _watermark(anchor) != watermark:
            raise DomainError("FORBIDDEN_SCOPE", "分页来源已变化或不可读，请刷新队列。", 403)
        total = s.scalar(select(func.count()).select_from(page))
        query = query.where(
            or_(
                page.c.recorded_at < anchor["recorded_at"],
                and_(page.c.recorded_at == anchor["recorded_at"], page.c.key < key),
            )
        )
    if cursor is None:
        query = query.add_columns(func.count().over().label("total_records"))
    rows = list(
        s.execute(
            query.order_by(page.c.recorded_at.desc(), page.c.key.desc()).limit(page_size + 1)
        ).mappings()
    )
    if cursor is None:
        total = rows[0]["total_records"] if rows else 0
    selected = rows[:page_size]
    return {
        **header,
        "items": [entry(row, ctx, queue) for row in selected],
        "total_records": total,
        "next_cursor": _cursor(ctx, queue, selected[-1]) if len(rows) > page_size else None,
    }


def read_queues(s, ctx, queues, *, page_size=20):
    """Read first page of multiple attention queues in one CTE + UNION ALL query."""
    _personal(s, ctx)
    if (
        s.info.get("read_snapshot") is not True
        or s.info.get("scope") != (ctx.tenant_id, ctx.actor_id, ctx.requester_id, None)
        or ctx.agent_run_id is not None
        or ctx.run_id is not None
    ):
        raise DomainError("FORBIDDEN_SCOPE", "注意项须使用本人只读快照事务。", 403)
    requested = tuple(queues)
    if (
        not requested
        or any(q not in QUEUES for q in requested)
        or type(page_size) is not int
        or not 1 <= page_size <= 100
    ):
        raise DomainError("VALIDATION_FAILED", "注意项分组或每页数量无效。", 422)
    as_of = _time(s.scalar(select(func.transaction_timestamp())))
    base_header = {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "as_of": as_of,
    }
    if (
        s.scalar(select(Category.id).where(Category.tenant_id == ctx.tenant_id).limit(1))
        is None
    ):
        return {
            q: {**base_header, "queue": q, "items": [], "total_records": 0, "next_cursor": None}
            for q in requested
        }
    page = records(ctx, None if set(requested) == QUEUES else requested).subquery(
        "current_attention"
    )
    ranked = select(
        page,
        func.row_number()
        .over(
            partition_by=page.c.queue,
            order_by=(page.c.recorded_at.desc(), page.c.key.desc()),
        )
        .label("_rn"),
        func.count().over(partition_by=page.c.queue).label("total_records"),
    ).subquery("ranked_attention")
    rows = list(
        s.execute(
            select(ranked)
            .where(ranked.c._rn <= page_size + 1)
            .order_by(ranked.c.queue, ranked.c._rn)
            # D902: a 21-part union over many row-security policies; planning it cost
            # several times running it, so it is planned once per connection.
            .execution_options(pdos_cached_generic_plan=True)
        ).mappings()
    )
    by_queue: dict[str, list] = {q: [] for q in requested}
    for row in rows:
        bucket = by_queue.get(row["queue"])
        if bucket is not None:
            bucket.append(row)
    result = {}
    for q in requested:
        q_rows = by_queue[q]
        total = q_rows[0]["total_records"] if q_rows else 0
        selected = q_rows[:page_size]
        result[q] = {
            **base_header,
            "queue": q,
            "items": [entry(row, ctx, q) for row in selected],
            "total_records": total,
            "next_cursor": _cursor(ctx, q, selected[-1]) if len(q_rows) > page_size else None,
        }
    return result
