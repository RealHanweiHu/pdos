"""Effective coverage for a handoff and exclusive active test plans for each pair."""

from pdos_next.domain.verification.rules import coverage_gaps as planned_gaps
from pdos_next.domain.verification.rules import pairs
from pdos_next.errors import DomainError
from pdos_next.schemas.verification.contracts import Gap


def coverage_gaps(request, coverage):
    if not request.reduced_scope:
        return planned_gaps(request, coverage)
    return tuple(
        Gap(
            code="PARTIAL_SAMPLE_COUNT",
            item_id=item,
            sample_id=sample,
            detail="调整后交接范围尚未接收",
        )
        for sample, item in sorted(pairs(request.offered_coverage) - pairs(coverage))
    )


def require_idle_pairs(runs, coverage):
    requested = pairs(coverage)
    if any(
        run.status in {"planned", "running"} and requested & pairs(run.coverage) for run in runs
    ):
        raise DomainError(
            "TEST_PAIR_ACTIVE",
            "此样件与测试项已有待测或进行中的运行，请先作废或返回最终结果。",
        )
