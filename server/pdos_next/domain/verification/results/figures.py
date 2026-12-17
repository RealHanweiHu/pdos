"""每个 Build 的测试运行数与覆盖 (D981): one count for the Build page and 小Pai's `build.read`.

A run counts once, at its current version. Its coverage is read from that version's fixed run
snapshot: distinct samples, distinct test items, sample×item pairs, pairs with a measurement,
and pairs still unmeasured. Nothing here decides a result or reads a measurement's value.
"""

from sqlalchemy import select

from pdos_next.domain.verification.launch.models import (
    VerificationRunCurrent,
    VerificationRunVersion,
)


def coverage(snapshot):
    pairs = snapshot.get("coverage") or []
    measured = len(snapshot.get("measurements") or [])
    return {
        "samples": len({pair["sample_id"] for pair in pairs}),
        "items": len({pair["item_id"] for pair in pairs}),
        "pairs": len(pairs),
        "measured": measured,
        "unmeasured": len(pairs) - measured,
    }


def build_test_figures(s, ctx, product_id, build_id, *, include_private=True):
    query = (
        select(VerificationRunVersion.run_id, VerificationRunVersion.run_snapshot)
        .join(
            VerificationRunCurrent,
            (VerificationRunCurrent.tenant_id == VerificationRunVersion.tenant_id)
            & (VerificationRunCurrent.product_id == VerificationRunVersion.product_id)
            & (VerificationRunCurrent.run_version_id == VerificationRunVersion.id),
        )
        .where(
            VerificationRunVersion.tenant_id == ctx.tenant_id,
            VerificationRunVersion.product_id == product_id,
            VerificationRunVersion.build_id == build_id,
        )
        .order_by(VerificationRunVersion.run_id)
    )
    if not include_private:
        query = query.where(VerificationRunVersion.visibility != "private")
    by_run = {str(run_id): coverage(snapshot or {}) for run_id, snapshot in s.execute(query)}
    return {
        "runs": len(by_run),
        "pairs": sum(value["pairs"] for value in by_run.values()),
        "measured": sum(value["measured"] for value in by_run.values()),
        "unmeasured": sum(value["unmeasured"] for value in by_run.values()),
        "by_run": by_run,
    }
