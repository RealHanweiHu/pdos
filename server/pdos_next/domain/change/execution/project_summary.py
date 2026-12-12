"""D814 ③: one project's change records, compact, from the rows the change page reads.

The change page (``service.list_changes``) reads each change's current version through
``ChangeCurrent`` under row security, and shows a private change only to its owner. This
read keeps both rules and the same fixed snapshot, but drops what only a writer needs
(creation options, capability checks, graph captures). Everything counted here is counted
in code, so the model never adds up dates or results.

``include_private`` is for a model egress: without private project material bound to the
run, only category-visible changes leave, as with every other run-bound project read.
"""

from collections import Counter

from sqlalchemy import func, select, true

from pdos_next.core.models import now

from .models import ChangeCurrent, ChangeRequestVersion

LIMIT = 50
OPEN_STATES = ("draft", "analysis", "review", "approved", "implementing", "verifying")
# P277/D961a: a withdrawn request or a voided order has ended, like a closed change.
STATES = (*OPEN_STATES, "closed", "withdrawn", "voided")
VERSION = "project-changes/v1"


def _scope(ctx, product_id, project_id, include_private):
    version = ChangeRequestVersion
    joined = (
        (ChangeCurrent.tenant_id == version.tenant_id)
        & (ChangeCurrent.product_id == version.product_id)
        & (ChangeCurrent.change_id == version.change_id)
        & (ChangeCurrent.version_id == version.id)
        & (ChangeCurrent.revision == version.revision)
    )
    return joined, (
        version.tenant_id == ctx.tenant_id,
        version.product_id == product_id,
        version.project_id == project_id,
        # The page's rule: a private change is shown to its owner only.
        (version.visibility != "private") | (version.owner_id == ctx.requester_id),
        true() if include_private else version.visibility == "category",
    )


def _latest(rows, key):
    """The newest fact per key, by when it happened."""
    latest = {}
    for row in rows:
        at = row.get("occurred_at") or row.get("at") or ""
        if row.get(key) is not None and at >= latest.get(row[key], {}).get("_at", ""):
            latest[row[key]] = {**row, "_at": at}
    return list(latest.values())


def _order(order):
    """Where one change order stands: approvals, implementation, effectivity, verification."""
    items = (order.get("plan") or {}).get("items") or []
    required = list(order.get("required_disciplines") or [])
    approvals = order.get("approvals") or []
    approved = {row.get("discipline") for row in approvals}
    implemented = Counter(
        row.get("outcome") for row in _latest(order.get("implementations") or [], "item_id")
    )
    effective = _latest(order.get("effectivity") or [], "item_id")
    verifications = order.get("verifications") or []
    last_check = max(verifications, key=lambda row: row.get("at") or "", default=None)
    closure = order.get("closure")
    return {
        "plan_items": len(items),
        "disciplines": sorted({item.get("discipline") for item in items if item.get("discipline")}),
        "approvals": {
            "required": required,
            "approved": sorted(d for d in approved if d),
            "missing": [d for d in required if d not in approved],
            "last_at": max((row.get("at") for row in approvals if row.get("at")), default=None),
        },
        "implementation": {
            "succeeded": implemented.get("succeeded", 0),
            "failed": implemented.get("failed", 0),
            "unknown": implemented.get("unknown", 0),
            "not_recorded": max(len(items) - sum(implemented.values()), 0),
        },
        "effectivity": dict(
            Counter(f"{row.get('stage')}:{row.get('outcome')}" for row in effective)
        ),
        "verification": None
        if last_check is None
        else {
            "result": (last_check.get("fact") or {}).get("result"),
            "applicable": (last_check.get("fact") or {}).get("applicable"),
            "at": last_check.get("at"),
        },
        "closed_at": (closure or {}).get("at"),
    }


def _item(row):
    value = row.request_snapshot or {}
    history = value.get("history") or []
    orders = value.get("orders") or []
    return {
        "change_id": str(row.change_id),
        "revision": row.revision,
        "title": value.get("title"),
        "reason": value.get("reason"),
        "status": row.status,
        "owner_id": str(row.owner_id),
        "visibility": row.visibility,
        "opened_at": min((h.get("at") for h in history if h.get("at")), default=None),
        "updated_at": row.created_at.isoformat(),
        "needs_recheck": bool(value.get("needs_recheck")),
        "recheck_reasons": list(value.get("recheck_reasons") or []),
        "roots": [
            {"kind": ref.get("kind"), "id": ref.get("id")} for ref in value.get("roots") or []
        ],
        "assessments": len(value.get("assessments") or []),
        "order": _order(orders[-1]) if orders else None,
        "order_count": len(orders),
    }


def read(s, ctx, product_id, project_id, *, status=None, include_private=True):
    """The project's current changes, newest first; ``status`` is a state or ``open``."""
    joined, where = _scope(ctx, product_id, project_id, include_private)
    version = ChangeRequestVersion
    counts = dict(
        s.execute(
            select(version.status, func.count())
            .join(ChangeCurrent, joined)
            .where(*where)
            .group_by(version.status)
        ).all()
    )
    query = select(version).join(ChangeCurrent, joined).where(*where)
    if status == "open":
        query = query.where(version.status.in_(OPEN_STATES))
    elif status is not None:
        query = query.where(version.status == status)
    rows = list(s.scalars(query.order_by(version.created_at.desc(), version.id).limit(LIMIT + 1)))
    selected = (
        sum(counts.get(state, 0) for state in OPEN_STATES)
        if status == "open"
        else counts.get(status, 0)
        if status is not None
        else sum(counts.values())
    )
    return {
        "version": VERSION,
        "as_of": now().isoformat(),
        "filter": {"status": status},
        "counts": {state: counts.get(state, 0) for state in STATES},
        "open_count": sum(counts.get(state, 0) for state in OPEN_STATES),
        "total": selected,
        "truncated": len(rows) > LIMIT,
        "items": [_item(row) for row in rows[:LIMIT]],
    }
