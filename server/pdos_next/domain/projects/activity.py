"""Project activity is a read projection of domain facts and their actual common receipts."""

import base64
import binascii
import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import (
    String,
    Uuid,
    and_,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    text,
    tuple_,
    union_all,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased
from sqlalchemy.types import NullType

from pdos_next.core.agent_records import AgentEvent, AgentRun
from pdos_next.core.database import require_context
from pdos_next.core.models import Outbox, Principal, Receipt
from pdos_next.core.service import EVENTS
from pdos_next.domain.projects.activity_catalog import OPERATION_LABELS, SOURCES
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work.owner import project as readable_project
from pdos_next.errors import DomainError

VERSION = "project-activity/v1"
RUN_EVENTS = {
    "accepted": "开始处理",
    "needs_input": "等你回复",
    "model_unavailable": "暂时无法使用，稍后再试",
    "reconciliation_required": "结果需要确认",
    "run_reconciled": "结果已确认",
    "finished": "完成了工作",
    "run_state": "更新了进度",
}
# Literal, matching partial index ix_agent_run_events_run_states, so the index is used
# under generic (prepared) plans as well; bound values cannot prove the index predicate.
RUN_EVENT_PREDICATE = text(
    "agent_run_events.body->>'type' IN ("
    + ",".join(f"'{key}'" for key in RUN_EVENTS)
    + ")"
)
RUN_STATES = {"queued", "running", "waiting_input", "completed", "partial", "cancelled", "failed"}
LINK_LABELS = {
    "plan": "打开工作与计划",
    "build": "打开配置与准备",
    "start": "打开开工条件",
    "execution": "打开实际产出",
    "supply": "打开物料齐套",
    "cost": "打开成本",
    "verification": "打开验证准备",
    "professional": "打开请求与方法",
    "handoff": "打开交样与接收",
    "launch": "打开开测",
    "results": "打开结果与处置",
    "quality": "打开问题与变更",
    "packages": "打开评审与交付",
}


def _invalid(message="请刷新项目动态后继续分页。", *, forbidden=False):
    raise DomainError(
        "FORBIDDEN_SCOPE" if forbidden else "INVALID_PAYLOAD", message, 403 if forbidden else 422
    )


def _aware(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            _invalid()
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _invalid()
    return value.astimezone(UTC)


def _scope(ctx, product_id, project_id):
    return list(
        map(str, (ctx.tenant_id, ctx.requester_id, ctx.category_id, product_id, project_id))
    )


def _decode(cursor, scope, now):
    if cursor is None:
        return now, None
    if not isinstance(cursor, str) or not 1 <= len(cursor) <= 2048:
        _invalid()
    try:
        value = json.loads(
            base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(value, dict) or set(value) != {"v", "scope", "as_of", "before"}:
            _invalid()
        if value["v"] != VERSION or value["scope"] != scope:
            _invalid(forbidden=True)
        watermark = _aware(value["as_of"])
        before = value["before"]
        if not isinstance(before, list) or len(before) != 2:
            _invalid()
        anchor = (_aware(before[0]), UUID(before[1]))
        if watermark > now or watermark < anchor[0]:
            _invalid()
        return watermark, anchor
    except (ValueError, TypeError, KeyError, UnicodeError, binascii.Error):
        _invalid()


def _cursor(scope, watermark, row):
    value = {
        "v": VERSION,
        "scope": scope,
        "as_of": watermark.isoformat(),
        "before": [row["recorded_at"].isoformat(), str(row["id"])],
    }
    return (
        base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def source_binding(source, tenant_id, category_id, product_id, project_id=None):
    """Only explicit catalog identities; indirect associations are fixed EXISTS reads."""
    model = source.model
    product = source.product_column if source.product_column is not None else model.product_id
    conditions = [
        model.tenant_id == tenant_id,
        model.category_id == category_id,
        product == product_id,
    ]
    if project_id is not None:
        if source.project_predicate is None:
            conditions.append(model.project_id == project_id)
        else:
            conditions.append(source.project_predicate(source, tenant_id, product_id, project_id))
    return conditions


def receipt_binding(source, receipt=Receipt):
    model = source.model
    identity = source.subject_id if source.subject_id is not None else model.id
    revision = source.subject_revision if source.subject_revision is not None else model.revision
    conditions = [
        receipt.tenant_id == model.tenant_id,
        receipt.category_id == model.category_id,
        receipt.subject_type == source.subject_kind,
        receipt.subject_id == identity,
        receipt.operation.in_(source.operations),
    ]
    # G0 has an actual receipt_id and a receipt-owned revision, not a Decision revision.
    if model is Project:
        # The project row advances in place. Earlier receipts retain the version at signing.
        conditions.append(receipt.subject_revision <= revision)
    elif not isinstance(revision.type, NullType):
        conditions.append(receipt.subject_revision == revision)
    if hasattr(model, "receipt_id"):
        conditions.append(receipt.id == model.receipt_id)
    else:
        conditions.append(receipt.product_id == model.product_id)
    if hasattr(model, "actor_id"):
        conditions.append(receipt.actor_id == model.actor_id)
    if hasattr(model, "operation"):
        conditions.append(receipt.operation == model.operation)
    return conditions


KNOWN_OPERATIONS = frozenset(op for source in SOURCES for op in source.operations)


def written_activity_operations(session, ctx, product_id, *, watermark=None):
    """Return the subset of activity catalog operations that actually have receipts here."""
    filters = [
        Receipt.tenant_id == ctx.tenant_id,
        Receipt.category_id == ctx.category_id,
        or_(Receipt.product_id == product_id, Receipt.product_id.is_(None)),
    ]
    if watermark is not None:
        filters.append(Receipt.created_at <= watermark)
    written = set(session.scalars(select(Receipt.operation).where(*filters).distinct()))
    return written & KNOWN_OPERATIONS


def hydrate_activity_people(session, ctx, rows):
    """Batch-load actor/requester metadata for the final page rows after LIMIT."""
    if not rows:
        return []
    person_ids = {
        identity
        for row in rows
        for identity in (row["actor_id"], row["requester_id"], row["on_behalf_of"])
        if identity is not None
    }
    people = (
        {
            person.id: person
            for person in session.scalars(
                select(Principal).where(
                    Principal.tenant_id == ctx.tenant_id, Principal.id.in_(person_ids)
                )
            )
        }
        if person_ids
        else {}
    )
    hydrated = []
    for row in rows:
        actor = people.get(row["actor_id"])
        requester = people.get(row["requester_id"])
        summary = row["summary"]
        if represented_id := row["on_behalf_of"]:
            represented = people.get(represented_id)
            name = represented.name if represented else str(represented_id)
            summary = f"代{name}{summary or OPERATION_LABELS[row['operation']]}"
        hydrated.append(
            {
                **row,
                "summary": summary,
                "actor_name": actor.name if actor else None,
                "actor_kind": actor.kind if actor else None,
                "requester_name": requester.name if requester else None,
            }
        )
    return hydrated


def activity_records(
    ctx,
    product_id,
    project_id,
    *,
    receipt_filter=(),
    operations=None,
    include_runs=True,
    include_people=True,
):
    """Never select whole documents, command bodies, source bodies or Run conversations.

    ``receipt_filter`` narrows the materialized receipts first (for example to 小Pai's
    recent writes), ``operations`` keeps only the sources that record those operations,
    ``include_runs`` drops the requester's own Run events branch, and ``include_people=False``
    defers Principal lookups until after LIMIT so large UNIONs avoid 2*N Principal joins.
    """
    # The same RLS-protected receipt/outbox metadata is used by every domain
    # branch. Materialize it once per read snapshot instead of repeating those
    # expensive authorization scans for every source. Domain/project predicates
    # below still determine which facts may appear; no payload columns are read.
    receipt_columns = (
        "id",
        "tenant_id",
        "category_id",
        "product_id",
        "created_at",
        "operation",
        "subject_type",
        "subject_id",
        "subject_revision",
        "actor_id",
        "requester_id",
        "agent_run_id",
        "run_id",
        "command_id",
    )
    outbox_columns = (
        "id",
        "tenant_id",
        "category_id",
        "receipt_id",
        "subject_id",
        "subject_revision",
        "actor_id",
        "schema_version",
        "type",
        "correlation_id",
    )
    receipt_cte = (
        select(*(getattr(Receipt, key) for key in receipt_columns))
        .where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.category_id == ctx.category_id,
            *receipt_filter,
        )
        .cte("activity_receipts")
        .prefix_with("MATERIALIZED")
    )
    receipt = aliased(Receipt, receipt_cte)
    outbox = aliased(
        Outbox,
        select(*(getattr(Outbox, key) for key in outbox_columns))
        .where(
            Outbox.tenant_id == ctx.tenant_id,
            Outbox.category_id == ctx.category_id,
            Outbox.receipt_id.in_(select(receipt_cte.c.id)),
        )
        .cte("activity_outbox")
        .prefix_with("MATERIALIZED"),
    )
    branches = []
    for source in SOURCES:
        if operations is not None and not set(source.operations) & set(operations):
            continue
        columns = source.columns

        def expression(key, type_, columns=columns):
            return cast(columns[key], type_) if key in columns else cast(literal(None), type_)

        expected_event = case(*[(receipt.operation == op, EVENTS[op]) for op in source.operations])
        if include_people:
            actor, requester = aliased(Principal), aliased(Principal)
            person_cols = (
                actor.name.label("actor_name"),
                actor.kind.label("actor_kind"),
                receipt.requester_id.label("requester_id"),
                requester.name.label("requester_name"),
            )
        else:
            actor = requester = None
            person_cols = (
                cast(literal(None), String).label("actor_name"),
                cast(literal(None), String).label("actor_kind"),
                receipt.requester_id.label("requester_id"),
                cast(literal(None), String).label("requester_name"),
            )
        branch = (
            select(
                outbox.id.label("id"),
                receipt.created_at.label("recorded_at"),
                receipt.id.label("receipt_id"),
                receipt.operation.label("operation"),
                outbox.type.label("event_type"),
                receipt.subject_type.label("subject_kind"),
                receipt.subject_id.label("subject_id"),
                receipt.subject_revision.label("subject_revision"),
                receipt.actor_id.label("actor_id"),
                *person_cols,
                cast(source.on_behalf_of, Uuid).label("on_behalf_of"),
                receipt.agent_run_id.label("run_id"),
                expression("title", String).label("title"),
                expression("summary", String).label("summary"),
                expression("next_steps", String).label("next_steps"),
                expression("occurred_at", String).label("occurred_at"),
                expression("original_timezone", String).label("original_timezone"),
                expression("sources", JSONB).label("sources"),
                expression("task_refs", JSONB).label("task_refs"),
                literal(source.view).label("view"),
                literal(source.label).label("link_label"),
                literal("domain_receipt").label("record_kind"),
                cast(literal(None), String).label("status"),
            )
            .select_from(source.model)
            .join(receipt, and_(*receipt_binding(source, receipt)))
            .join(
                outbox,
                and_(
                    outbox.tenant_id == receipt.tenant_id,
                    outbox.category_id == receipt.category_id,
                    outbox.receipt_id == receipt.id,
                    outbox.subject_id == receipt.subject_id,
                    outbox.subject_revision == receipt.subject_revision,
                    outbox.actor_id == receipt.actor_id,
                    outbox.schema_version == 1,
                    outbox.type == expected_event,
                    outbox.correlation_id
                    == func.coalesce(receipt.agent_run_id, receipt.run_id, receipt.command_id),
                ),
            )
            .where(*source_binding(source, ctx.tenant_id, ctx.category_id, product_id, project_id))
        )
        if include_people:
            branch = branch.outerjoin(
                actor, and_(actor.tenant_id == receipt.tenant_id, actor.id == receipt.actor_id)
            ).outerjoin(
                requester,
                and_(
                    requester.tenant_id == receipt.tenant_id, requester.id == receipt.requester_id
                ),
            )
        branches.append(branch)
    if not include_runs:
        if not branches:
            raise ValueError("activity_records needs at least one source or the Run branch")
        return union_all(*branches).subquery("project_activity")
    # Existing requester-private Run/Event RLS remains in force. An explicit
    # project link grants no new audience and never exposes goal/result/body.
    kind = AgentEvent.body["type"].astext
    actor_id = AgentRun.writer_id  # Bound execution identity, not an invented event author.
    if include_people:
        actor, requester = aliased(Principal), aliased(Principal)
        run_person_cols = (
            actor.name.label("actor_name"),
            actor.kind.label("actor_kind"),
            AgentRun.requester_id,
            requester.name.label("requester_name"),
        )
    else:
        actor = requester = None
        run_person_cols = (
            cast(literal(None), String).label("actor_name"),
            cast(literal(None), String).label("actor_kind"),
            AgentRun.requester_id,
            cast(literal(None), String).label("requester_name"),
        )
    run_branch = (
        select(
            AgentEvent.id,
            AgentEvent.created_at.label("recorded_at"),
            cast(literal(None), receipt.id.type).label("receipt_id"),
            literal("agent.run.record").label("operation"),
            (literal("agent.run.") + kind).label("event_type"),
            literal("agent_run").label("subject_kind"),
            AgentRun.id.label("subject_id"),
            AgentEvent.sequence.label("subject_revision"),
            actor_id.label("actor_id"),
            *run_person_cols,
            cast(literal(None), Uuid).label("on_behalf_of"),
            AgentRun.id.label("run_id"),
            cast(literal(None), String).label("title"),
            case(*[(kind == key, value) for key, value in RUN_EVENTS.items()]).label("summary"),
            cast(literal(None), String).label("next_steps"),
            cast(AgentEvent.created_at, String).label("occurred_at"),
            cast(literal(None), String).label("original_timezone"),
            cast(literal(None), JSONB).label("sources"),
            cast(literal(None), JSONB).label("task_refs"),
            cast(literal(None), String).label("view"),
            cast(literal(None), String).label("link_label"),
            literal("run_event").label("record_kind"),
            case(
                (
                    AgentEvent.body["status"].astext.in_(RUN_STATES),
                    AgentEvent.body["status"].astext,
                ),
                else_=None,
            ).label("status"),
        )
        .select_from(AgentEvent)
        .join(
            AgentRun,
            and_(AgentRun.tenant_id == AgentEvent.tenant_id, AgentRun.id == AgentEvent.run_id),
        )
        .where(
            AgentRun.tenant_id == ctx.tenant_id,
            AgentRun.category_id == ctx.category_id,
            AgentRun.product_id == product_id,
            AgentRun.project_id == project_id,
            AgentRun.requester_id == ctx.requester_id,
            RUN_EVENT_PREDICATE,
        )
    )
    if include_people:
        run_branch = run_branch.outerjoin(
            actor, and_(actor.tenant_id == AgentRun.tenant_id, actor.id == actor_id)
        ).outerjoin(
            requester,
            and_(requester.tenant_id == AgentRun.tenant_id, requester.id == AgentRun.requester_id),
        )
    branches.append(run_branch)
    return union_all(*branches).subquery("project_activity")


def _refs(value, *, tasks=False):
    """Expose only fixed reference metadata, even if a historical JSON contains more."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise DomainError("INTEGRITY_MISMATCH", "项目动态的固定引用无法核对。")
    result = []
    for item in value:
        if not isinstance(item, dict):
            continue
        identity, revision = item.get("id"), item.get("revision")
        try:
            identity = str(UUID(identity))
        except (ValueError, TypeError, AttributeError):
            continue
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            continue
        ref = {"id": identity, "revision": revision}
        if not tasks:
            if not isinstance(item.get("kind"), str):
                continue
            ref["kind"] = item["kind"]
            if isinstance(item.get("position"), str):
                ref["position"] = item["position"]
        if ref not in result:
            result.append(ref)
    return result


def activity_item(row):
    actual = row["occurred_at"]
    return {
        "id": str(row["id"]),
        "record_kind": row["record_kind"],
        "status": row["status"],
        "operation": row["operation"],
        "event_type": row["event_type"],
        "recorded_at": _aware(row["recorded_at"]).isoformat(),
        "occurred_at": _aware(actual).isoformat() if actual else None,
        "original_timezone": row["original_timezone"],
        "subject": {
            "kind": row["subject_kind"],
            "id": str(row["subject_id"]),
            "revision": row["subject_revision"],
            "title": row["title"],
        },
        "actor": {
            "id": str(row["actor_id"]),
            "name": row["actor_name"],
            "kind": {"human": "human", "agent": "ai"}.get(row["actor_kind"]),
        },
        "requester": {"id": str(row["requester_id"]), "name": row["requester_name"]},
        "summary": row["summary"] or OPERATION_LABELS[row["operation"]],
        "next_steps": row["next_steps"],
        "receipt_id": str(row["receipt_id"]) if row["receipt_id"] else None,
        "run_id": str(row["run_id"]) if row["run_id"] else None,
        "sources": _refs(row["sources"]),
        "task_refs": _refs(row["task_refs"], tasks=True),
        "link": {"view": row["view"], "label": LINK_LABELS[row["view"]]} if row["view"] else None,
    }


def project_activity(session, ctx, product_id, project_id, *, page_size=20, cursor=None):
    require_context(session, ctx)
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= 100:
        _invalid("每页请选择 1–100 条实际活动。")
    project = readable_project(session, ctx, product_id, project_id)
    scope = _scope(ctx, product_id, project_id)
    watermark, anchor = _decode(
        cursor, scope, _aware(session.scalar(select(func.transaction_timestamp())))
    )
    ops = written_activity_operations(session, ctx, product_id, watermark=watermark)
    records = activity_records(
        ctx,
        product_id,
        project_id,
        receipt_filter=(
            or_(Receipt.product_id == product_id, Receipt.product_id.is_(None)),
            Receipt.created_at <= watermark,
        ),
        operations=ops,
        include_people=False,
    )
    query = select(records).where(records.c.recorded_at <= watermark)
    if anchor:
        if (
            session.execute(
                query.where(records.c.id == anchor[1], records.c.recorded_at == anchor[0])
            ).first()
            is None
        ):
            _invalid(forbidden=True)
        query = query.where(tuple_(records.c.recorded_at, records.c.id) < anchor)
    rows = (
        session.execute(
            query.order_by(records.c.recorded_at.desc(), records.c.id.desc()).limit(page_size + 1)
        )
        .mappings()
        .all()
    )
    page = hydrate_activity_people(session, ctx, rows[:page_size])
    receipt_ids = [row["receipt_id"] for row in rows if row["receipt_id"] is not None]
    if len(set(receipt_ids)) != len(receipt_ids):
        raise DomainError("INTEGRITY_MISMATCH", "项目动态的业务回执重复，请核对原记录。")
    return {
        "version": VERSION,
        "category_id": str(ctx.category_id),
        "product_id": str(product_id),
        "principal_id": str(ctx.requester_id),
        "project": {"id": str(project.id), "revision": project.revision, "name": project.name},
        "as_of": watermark.isoformat(),
        "items": [activity_item(row) for row in page],
        "next_cursor": _cursor(scope, watermark, page[-1]) if len(rows) > page_size else None,
    }
