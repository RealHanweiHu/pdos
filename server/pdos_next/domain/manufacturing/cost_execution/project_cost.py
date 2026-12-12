"""D814 ④: a project's formal Build cost, compact, as the cost page computes each estimate.

For every Build of the project this reads its newest cost estimate through the page's own
``service.get_estimate``: the same access check, integrity check and freshness (current,
requires recalculation, historical). It keeps the engine's figures and its own caveats
(scope completeness, open issues, the "not ERP actual cost" notice) and drops the line
detail. No arithmetic happens here: the figures are the engine's.

``include_private`` is for a model egress: without private project material bound to the
run, only category-visible Builds and estimates leave.
"""

from sqlalchemy import select, true

from pdos_next.core.models import now
from pdos_next.domain.builds.models import Build
from pdos_next.errors import DomainError

from . import service
from .models import CostEstimate

MAX_BUILDS = 20
MAX_ISSUES = 10
VERSION = "project-cost/v1"
FIGURES = (
    "currency",
    "complete_in_selected_scope",
    "per_product_candidate",
    "build_candidate",
    "nre_candidate",
    "including_amortized_nre",
    "known_build_subtotal",
    "known_nre_subtotal",
)


def _shown(model, include_private):
    return true() if include_private else model.visibility == "category"


def _issues(rows):
    return [
        {"code": row.get("code"), "kind": row.get("kind"), "message": row.get("message")}
        for row in rows[:MAX_ISSUES]
    ]


def _estimate(view):
    result = view["result"]
    lines = result.get("lines") or []
    issues = result.get("issues") or []
    return {
        "id": view["id"],
        "created_at": view["created_at"],
        "freshness": view["freshness"],
        "freshness_reasons": view["freshness_reasons"],
        "source_status": view.get("source_status"),
        **{key: result.get(key) for key in FIGURES},
        "lines": {
            category: sum(1 for line in lines if line.get("category") == category)
            for category in ("material", "process", "nre")
        },
        "issue_count": len(issues),
        "issues": _issues(issues),
        "sensitive_count": len(result.get("sensitive_items") or []),
        "notice": result.get("notice"),
    }


def read(s, ctx, product_id, project_id, *, include_private=True):
    builds = list(
        s.scalars(
            select(Build)
            .where(
                Build.tenant_id == ctx.tenant_id,
                Build.product_id == product_id,
                Build.project_id == project_id,
                _shown(Build, include_private),
            )
            .order_by(Build.created_at, Build.id)
            .limit(MAX_BUILDS + 1)
        )
    )
    items, unavailable = [], 0
    for build in builds[:MAX_BUILDS]:
        rows = list(
            s.scalars(
                select(CostEstimate)
                .where(
                    CostEstimate.tenant_id == ctx.tenant_id,
                    CostEstimate.product_id == product_id,
                    CostEstimate.project_id == project_id,
                    CostEstimate.build_id == build.id,
                    _shown(CostEstimate, include_private),
                )
                .order_by(CostEstimate.created_at.desc(), CostEstimate.id)
            )
        )
        estimate = None
        for row in rows:  # The newest estimate this reader may open, as on the page.
            try:
                estimate = _estimate(service.get_estimate(s, ctx, product_id, row.id)[1])
                break
            except DomainError as error:
                if error.status != 403:
                    raise
                unavailable += 1
        items.append(
            {
                "build_id": str(build.id),
                "name": build.name,
                "status": build.status,
                "estimate_count": len(rows),
                "estimate": estimate,
            }
        )
    return {
        "version": VERSION,
        "as_of": now().isoformat(),
        "builds": items,
        "builds_truncated": len(builds) > MAX_BUILDS,
        "with_current_estimate": sum(
            1 for item in items if (item["estimate"] or {}).get("freshness") == "current"
        ),
        "unavailable_count": unavailable,
        "scope_note": "正式 Build 成本估算；概念阶段成本差额见项目状态（project_status）。",
    }
