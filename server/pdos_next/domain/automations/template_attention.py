"""Deterministic rule templates as the project owner's attention (D75, P77, P57).

Two of the three minimal templates need no model and no stored run:
- 任务到期提醒 (`task_due`, P253 step 3 in place of the retired 承诺到期提醒): the owner's
  item is `task_overdue` and the assignee's `my_task_due` (`projects.work.due_dates`); this
  module only counts open tasks due within a working day or past due for the cockpit.
- 外部等待升级 (`external_wait_overdue`): an open external wait passed its internal check
  one working day ago and no reply has been recorded since that check. This sits on
  the existing wait clock (check point, recorded reply); the responsible person's own
  item in “等外部回复” is unchanged, and this is the escalation to the owner.

The rule owner is the project owner (P57 item 2 pattern), and each read is under the
owner's own access, so the scope is always “owner's current scope ∩ that project”
(P57 item 1). Escalating to oneself is skipped. Nothing is written; an item goes away
when the task is submitted, the wait gets a reply or a new check, or it closes.
Working days are the Monday-to-Friday estimate (P41-10).
"""

from uuid import UUID

from sqlalchemy import DateTime, String, and_, cast, func, literal, select

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.domain.delivery.certificates import attention as certificates
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.external_wait.models import ExternalWaitCurrent, ExternalWaitVersion
from pdos_next.domain.projects.work import business_days, due_dates
from pdos_next.domain.projects.work.followup import QUEUE, blocked, grant_join, weekday_add
from pdos_next.domain.projects.work.models import (
    BINDING,
)

WORKDAYS = 1
COMMITMENT_REASON = (
    "承诺已到期，成果尚未提交；承诺人已提前 1 个工作日收到提醒（按周一至周五估算，"
    "未扣节假日与停线）。承诺到期提醒规则，未经模型；可询问进展、协助或与接收人商定新日期。"
)
WAIT_REASON = (
    "外部等待过内部检查点 1 个工作日仍未登记回复（按周一至周五估算，未扣节假日与停线）。"
    "外部等待升级规则，未经模型；这不是对方违约判定，可跟进或调整检查点。"
)


def _same(left, right, keys):
    return and_(*(getattr(left, key) == getattr(right, key) for key in keys))


def _waits(ctx, *, owner_only=True, project_ids=None):
    from pdos_next.domain.projects.models import Project

    current, row = ExternalWaitCurrent, ExternalWaitVersion
    check = cast(row.body["next_check_at"].astext, DateTime(timezone=True))
    replied = cast(row.body["reply"]["recorded_at"].astext, DateTime(timezone=True))
    zone = row.body["original_timezone"].astext
    escalated = weekday_add(check, WORKDAYS, zone)
    query = (
        select(
            *columns(
                key=literal("external_wait_overdue:") + cast(row.wait_id, String),
                kind="external_wait_overdue",
                queue=QUEUE,
                tenant_id=row.tenant_id,
                source_id=row.wait_id,
                version_id=row.id,
                revision=row.revision,
                category_id=row.category_id,
                product_id=row.product_id,
                project_id=row.project_id,
                owner_id=row.owner_id,
                visibility=row.visibility,
                recorded_at=escalated,
                title=row.body["title"].astext,
                reason=WAIT_REASON,
                state=row.state,
                responsible_id=ctx.requester_id,
                responsibility="project_owner_followup",
                target="project",
                details=func.jsonb_build_object(
                    "view",
                    "work",
                    "rule",
                    "external_wait_overdue",
                    "rule_label",
                    "外部等待升级",
                    "wait_responsible_id",
                    row.body["responsible_id"].astext,
                    "next_check_at",
                    row.body["next_check_at"].astext,
                    "next_check_is_internal",
                    True,
                    "escalated_at",
                    escalated,
                    "blocking",
                    row.body["blocking"].as_boolean(),
                    "workdays",
                    WORKDAYS,
                    "basis",
                    business_days.BASIS,
                    "basis_label",
                    business_days.BASIS_LABEL,
                    "timezone",
                    zone,
                    "model_calls",
                    False,
                ),
                **blocked(),
            )
        )
        .select_from(current)
        .join(
            row,
            and_(
                _same(current, row, (*BINDING, "wait_id", "revision", "state")),
                current.version_id == row.id,
            ),
        )
        .where(
            row.tenant_id == ctx.tenant_id,
            row.project_id.in_(select(Project.id).where(Project.status == "active")),
            row.state == "open",
            row.body["responsible_id"].astext != cast(row.owner_id, String),
            row.body["next_check_at"].astext.is_not(None),
            escalated <= func.transaction_timestamp(),
            func.coalesce(replied, literal("-infinity").cast(DateTime(timezone=True))) < check,
        )
    )
    if owner_only:
        query = query.where(row.owner_id == ctx.requester_id)
    if project_ids is not None:
        query = query.where(row.project_id.in_(list(project_ids)))
    return grant_join(query, row, ctx)


def queries(ctx, queue=None):
    """Deterministic template attention for the project owner, in “要我决定”."""
    if queue is not None and queue != QUEUE:
        return ()
    return (_waits(ctx),)


EXCEPTION_KINDS = ("task_due", "external_wait_overdue")
EXCEPTION_SOURCE = (
    "小Pai 自动化规则例外：任务和证书到期提醒及外部等待升级规则当前触发的事项，"
    "按读者本人当前可见范围逐项目计数，未经模型、不写入（D401）。"
)


def _exception_queries(ctx, project_ids):
    return (
        certificates.due(ctx, project_ids=project_ids).subquery(),
        due_dates.exceptions(ctx, project_ids).subquery(),
        _waits(ctx, owner_only=False, project_ids=project_ids).subquery(),
    )


def project_exception_counts(s, ctx, project_ids):
    """Per-project count of open rule exceptions the reader can see (D401).

    The same two always-on deterministic templates the project owner sees in
    “要我决定”, read under the reader's own RLS instead of only as owner, so a manager
    sees the count of every visible project and nobody sees a project they cannot read.
    """
    ids = sorted({UUID(str(value)) for value in project_ids})
    if not ids:
        return {}
    found: dict[str, dict[str, int]] = {}
    for sub in _exception_queries(ctx, ids):
        rows = s.execute(
            select(sub.c.project_id, sub.c.kind, func.count())
            .group_by(sub.c.project_id, sub.c.kind)
        ).all()
        for project_id, kind, count in rows:
            entry = found.setdefault(
                str(project_id), {"count": 0, **{name: 0 for name in EXCEPTION_KINDS}}
            )
            entry[kind] = entry.get(kind, 0) + int(count)
            entry["count"] += int(count)
    return found


def project_exceptions_with_count(s, ctx, project_id, *, limit=20):
    """Reader-visible rule exceptions and exact total count for one project in a single pass."""
    items = []
    total = 0
    for sub in _exception_queries(ctx, [UUID(str(project_id))]):
        rows = list(
            s.execute(
                select(
                    sub.c.key,
                    sub.c.kind,
                    sub.c.source_id,
                    sub.c.title,
                    sub.c.recorded_at,
                    sub.c.owner_id,
                    sub.c.details,
                    func.count().over().label("_total"),
                )
                .order_by(sub.c.recorded_at, sub.c.key)
                .limit(limit)
            ).mappings()
        )
        if rows:
            total += int(rows[0]["_total"])
            items.extend(rows)
    items.sort(key=lambda row: (row["recorded_at"] is None, row["recorded_at"], row["key"]))
    return total, [
        {
            "key": row["key"],
            "rule": row["kind"],
            "rule_label": (row["details"] or {}).get("rule_label"),
            "phase": (row["details"] or {}).get("phase"),
            "source_id": str(row["source_id"]),
            "title": row["title"],
            "at": row["recorded_at"].isoformat() if row["recorded_at"] else None,
            "rule_owner_id": str(row["owner_id"]) if row["owner_id"] else None,
        }
        for row in items[:limit]
    ]


def project_exception_items(s, ctx, project_id, *, limit=20):
    """The reader-visible rule exceptions of one project, earliest first (D401 overview)."""
    _, items = project_exceptions_with_count(s, ctx, project_id, limit=limit)
    return items
