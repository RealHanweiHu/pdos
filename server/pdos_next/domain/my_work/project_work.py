"""Personal current work heads under the caller's ordinary read-only RR/RLS scope."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select

from pdos_next.core import models
from pdos_next.domain.my_work.views import _personal
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work import effective_due
from pdos_next.domain.projects.work.models import (
    WorkTaskCurrent,
    WorkTaskVersion,
)
from pdos_next.errors import DomainError

VERSION = "personal-project-work/v1"
# D853: the promise queues ("commitments", "received") are gone with internal commitments.
QUEUES = frozenset({"receive", "verify", "tasks"})
SCOPE = ("tenant_id", "category_id", "product_id", "project_id")
BINDING = (*SCOPE, "owner_id", "visibility")
TASK_STATES = {
    "receive": ("assigned",),
    "verify": ("submitted",),
    "tasks": ("accepted", "in_progress", "submitted"),
}


def _same(left, right, fields):
    return and_(*(getattr(left, key) == getattr(right, key) for key in fields))


def _records(ctx, queue):
    """Select current identity/configuration heads, never full frozen documents."""
    Category, Product = models.Category, models.Product
    task, pointer = WorkTaskVersion, WorkTaskCurrent
    body_assignee = task.body["assignee_id"].astext
    recipient_id = task.body["recipient_id"].astext
    heads = [
        ("task", task, ("id", *BINDING, "task_id", "revision", "state", "created_at")),
        ("pointer", pointer, ("id", *BINDING, "task_id", "version_id", "revision", "state")),
        ("category", Category, ("id", "tenant_id", "name")),
        ("product", Product, ("id", "tenant_id", "category_id", "name")),
        (
            "project",
            Project,
            ("id", "tenant_id", "category_id", "product_id", "owner_id", "visibility", "name"),
        ),
    ]
    query = (
        select(
            *(
                getattr(model, key).label(f"{prefix}_{key}")
                for prefix, model, keys in heads
                for key in keys
            ),
            task.body["task_id"].astext.label("snapshot_task_id"),
            task.body["revision"].astext.label("snapshot_revision"),
            task.body["state"].astext.label("snapshot_state"),
            task.body["title"].astext.label("task_title"),
            # P253 step 3: the task's effective due date (own, else its once-promised date).
            effective_due.due_at(task).label("task_due_at"),
            body_assignee.label("assignee_id"),
            recipient_id.label("recipient_id"),
        )
        .select_from(pointer)
        .join(
            task,
            and_(
                _same(task, pointer, (*BINDING, "task_id", "revision", "state")),
                task.id == pointer.version_id,
            ),
        )
        .join(
            Product,
            and_(
                Product.tenant_id == task.tenant_id,
                Product.category_id == task.category_id,
                Product.id == task.product_id,
            ),
        )
        .join(Category, and_(Category.tenant_id == task.tenant_id, Category.id == task.category_id))
        .join(
            Project,
            and_(
                _same(
                    Project,
                    task,
                    ("tenant_id", "category_id", "product_id", "owner_id", "visibility"),
                ),
                Project.id == task.project_id,
            ),
        )
    )
    query = query.where(
        pointer.tenant_id == ctx.tenant_id,
        pointer.state.in_(TASK_STATES[queue]),
        task.state.in_(TASK_STATES[queue]),
        (task.body["recipient_id"].astext if queue == "verify" else body_assignee)
        == str(ctx.requester_id),
    )
    return query.where(task.tenant_id == ctx.tenant_id)


def _invalid():
    raise DomainError("INTEGRITY_MISMATCH", "本人工作事项的当前版本或范围无法核对，请刷新。")


def _aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _invalid()
    return value.astimezone(UTC)


def _uuid(value):
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (TypeError, ValueError, AttributeError):
        _invalid()


def _matches(row, prefix, values):
    if any(row[f"{prefix}_{key}"] != value for key, value in values.items()):
        _invalid()


def _person(identity, name):
    if identity is None:
        return None
    if name is not None and not isinstance(name, str):
        _invalid()
    return {"id": str(_uuid(identity)), "name": name}


def _principal_names(s, ctx, rows, queue):
    """Batch-load principal names by UUID after LIMIT, avoiding CAST(id AS TEXT) joins."""
    Principal = models.Principal
    person_ids: set[UUID] = set()
    for row in rows:
        for key in ("assignee_id", "recipient_id"):
            raw = row.get(key)
            if raw is not None:
                person_ids.add(_uuid(raw))
    if not person_ids:
        return {}
    return dict(
        s.execute(
            select(Principal.id, Principal.name).where(
                Principal.tenant_id == ctx.tenant_id, Principal.id.in_(person_ids)
            )
        ).all()
    )


def _entry(row, ctx, queue, as_of, names=None):
    binding = {key: row[f"task_{key}"] for key in BINDING}
    if binding["tenant_id"] != ctx.tenant_id or row["task_revision"] < 1:
        _invalid()
    _matches(
        row,
        "pointer",
        {
            **binding,
            "task_id": row["task_task_id"],
            "version_id": row["task_id"],
            "revision": row["task_revision"],
            "state": row["task_state"],
        },
    )
    _matches(row, "category", {"id": binding["category_id"], "tenant_id": ctx.tenant_id})
    _matches(
        row,
        "product",
        {
            "id": binding["product_id"],
            "tenant_id": ctx.tenant_id,
            "category_id": binding["category_id"],
        },
    )
    _matches(
        row,
        "project",
        {
            "id": binding["project_id"],
            **{
                key: binding[key]
                for key in ("tenant_id", "category_id", "product_id", "owner_id", "visibility")
            },
        },
    )
    if (
        _uuid(row["snapshot_task_id"]) != row["task_task_id"]
        or row["snapshot_revision"] != str(row["task_revision"])
        or row["snapshot_state"] != row["task_state"]
        or not isinstance(row["task_title"], str)
        or not row["task_title"].strip()
    ):
        _invalid()
    def _name_for(identity, fallback_key):
        if identity is None:
            return None
        if names is not None:
            return names.get(_uuid(identity))
        return row.get(fallback_key)

    assignee, recipient = (
        _person(row["assignee_id"], _name_for(row["assignee_id"], "assignee_name")),
        _person(row["recipient_id"], _name_for(row["recipient_id"], "recipient_name")),
    )
    recorded = row["task_created_at"]
    identity = row["task_task_id"]
    if (
        row["task_state"] not in TASK_STATES[queue]
        or (recipient if queue == "verify" else assignee) is None
        or (recipient if queue == "verify" else assignee)["id"] != str(ctx.requester_id)
    ):
        _invalid()
    return {
        "id": str(identity),
        **{
            prefix: {"id": str(binding[f"{prefix}_id"]), "name": row[f"{prefix}_name"]}
            for prefix in ("category", "product", "project")
        },
        "task": {
            "id": str(row["task_task_id"]),
            "version_id": str(row["task_id"]),
            "revision": row["task_revision"],
            "state": row["task_state"],
            "title": row["task_title"],
            "due_at": _aware(row["task_due_at"]).isoformat() if row.get("task_due_at") else None,
        },
        "assignee": assignee,
        "recipient": recipient,
        "recorded_at": _aware(recorded).isoformat(),
    }


def read(s, ctx, queue, cursor=None, page_size=20):
    """Use one existing personal RR/RLS transaction; never open or mutate it."""
    _personal(s, ctx)
    if s.info.get("read_snapshot") is not True or s.info.get("scope") != (
        ctx.tenant_id,
        ctx.actor_id,
        ctx.requester_id,
        None,
    ):
        raise DomainError("FORBIDDEN_SCOPE", "本人工作队列须使用个人只读快照事务。", 403)
    if not isinstance(queue, str) or queue not in QUEUES:
        raise DomainError("VALIDATION_FAILED", "本人工作队列类型无效。", 422)
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise DomainError("VALIDATION_FAILED", "每页数量须为 1–100 的整数。", 422)
    if cursor is not None:
        try:
            cursor = cursor if isinstance(cursor, UUID) else UUID(cursor)
        except (TypeError, ValueError, AttributeError):
            raise DomainError("VALIDATION_FAILED", "分页位置须为此队列事项 UUID。", 422) from None
    as_of = _aware(s.scalar(select(func.transaction_timestamp())))
    records = _records(ctx, queue)
    identity, created = WorkTaskVersion.task_id, WorkTaskVersion.created_at
    page = records
    if cursor is not None:
        anchor = s.execute(records.where(identity == cursor)).mappings().first()
        if anchor is None:
            raise DomainError("FORBIDDEN_SCOPE", "分页位置已不属于当前可读队列，请刷新。", 403)
        _entry(anchor, ctx, queue, as_of, names=_principal_names(s, ctx, [anchor], queue))
        total = s.scalar(select(func.count()).select_from(records.subquery()))
        anchor_created = anchor["task_created_at"]
        page = page.where(
            or_(created < anchor_created, and_(created == anchor_created, identity < cursor))
        )
    if cursor is None:
        page = page.add_columns(func.count().over().label("total_records"))
    rows = (
        s.execute(page.order_by(created.desc(), identity.desc()).limit(page_size + 1))
        .mappings()
        .all()
    )
    if cursor is None:
        total = rows[0]["total_records"] if rows else 0
    names = _principal_names(s, ctx, rows, queue)
    entries = [_entry(row, ctx, queue, as_of, names=names) for row in rows]
    visible = entries[:page_size]
    return {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "as_of": as_of.isoformat(),
        "queue": queue,
        "total_records": total,
        "items": visible,
        "next_cursor": visible[-1]["id"] if len(entries) > page_size else None,
    }
