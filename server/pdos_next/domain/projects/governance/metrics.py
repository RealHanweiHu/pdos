"""Versioned review indicators over explicitly bound fixed test-result coverage."""

from uuid import UUID

from pdos_next.errors import DomainError

RULE_VERSION = "fixed_test_coverage_pass_percent@1"
SOURCE_ERRORS = {"FORBIDDEN_SCOPE", "SOURCE_UNAVAILABLE", "SOURCE_STALE", "VERSION_CONFLICT",
                 "RECHECK_REQUIRED", "INTEGRATION_REQUIRED", "QUALIFICATION_REQUIRED"}


def calculate(metric, projections):
    counts = {"pass": 0, "fail": 0, "indeterminate": 0}
    coverage = set()
    for projection in projections:
        if not projection["final"]:
            return {**metric, "state": "unknown", "rule_version": RULE_VERSION,
                    "reason": "测试结果尚未最终返回"}
        for item in projection["computed_results"]:
            pair = (projection["run_id"], item["coverage"]["sample_id"],
                    item["coverage"]["item_id"])
            if pair in coverage:
                raise DomainError("VALIDATION_FAILED", "指标范围重复引用同一测试覆盖项。", 422)
            coverage.add(pair)
            counts[item["result"]] += 1
    total = sum(counts.values())
    percent = counts["pass"] * 100 / total if total and not counts["indeterminate"] else None
    return {
        **metric, "rule_version": RULE_VERSION, "counts": counts, "total": total,
        "percent": percent,
        "state": "unknown" if percent is None
        else "met" if counts["pass"] * 100 >= metric["minimum_percent"] * total else "unmet",
        "reason": "缺少已绑定的完整测试覆盖结果" if percent is None
        else "按所选固定测试范围的覆盖项计算",
        "projections": [{key: value[key] for key in
                         ("id", "revision", "run_id", "basis_sha256", "rules_version")}
                        for value in projections],
    }


def evaluate(s, ctx, project, stage, bindings, *, strict=False):
    from pdos_next.domain.verification.results.service import stage_projection

    definitions = {item["key"]: item for item in stage.get("metrics", ())}
    if set(bindings) - definitions.keys():
        raise DomainError("VALIDATION_FAILED", "指标须属于当前版本阶段框架。", 422)
    result, reads = [], {}
    for key, metric in definitions.items():
        from . import pilot_metrics

        pilot = metric.get("stage") == "pvt"
        expected = "pilot_result" if pilot else "test_result"
        rule = pilot_metrics.RULE_VERSION if pilot else RULE_VERSION
        refs = bindings.get(key, ())
        if any(ref.get("kind", "test_result") != expected for ref in refs):
            if strict:
                raise DomainError("VALIDATION_FAILED", "PVT 指标须绑定固定试产首测结果。", 422)
            result.append({**metric, "state": "unknown", "rule_version": rule,
                           "reason": "指标绑定与当前框架的统计口径需要重核"})
            continue
        reader = pilot_metrics.read if pilot else stage_projection
        try:
            projections = [reader(s, ctx, project, UUID(ref["id"]), ref["revision"])
                           for ref in refs]
        except DomainError as error:
            if strict:
                raise
            if error.code not in SOURCE_ERRORS:
                raise
            result.append({**metric, "state": "unknown", "rule_version": rule,
                           "reason": "固定结果或其来源需要重新核对"})
            continue
        for projection in projections:
            reads.update({ref["artifact_id"]: ref
                          for ref in projection["required_source_read_set"]})
        result.append((pilot_metrics.calculate if pilot else calculate)(metric, projections))
    return result, list(reads.values())


def choices(s, ctx, project, *, stage):
    from sqlalchemy import select

    from pdos_next.domain.verification.results.models import TestResultProjection
    from pdos_next.domain.verification.results.service import stage_projection

    if stage["key"] == "pvt":
        from pdos_next.domain.manufacturing.trials.native_models import NativePilotCurrent

        from .pilot_metrics import read

        rows = s.scalars(select(NativePilotCurrent).where(
            NativePilotCurrent.tenant_id == ctx.tenant_id,
            NativePilotCurrent.product_id == project.product_id,
            NativePilotCurrent.project_id == project.id,
            NativePilotCurrent.latest_observation_id.is_not(None),
        ).order_by(NativePilotCurrent.id).limit(101)).all()
        found = []
        for row in rows[:100]:
            try:
                value = read(s, ctx, project, row.latest_observation_id, row.revision)
            except DomainError as error:
                if error.code not in SOURCE_ERRORS:
                    raise
                continue
            found.append({key: value[key] for key in
                          ("kind", "id", "revision", "run_id", "run_revision", "result", "final",
                           "basis_sha256", "required_source_read_set")})
        return {"items": found, "has_more": len(rows) > 100}
    rows = s.scalars(select(TestResultProjection).where(
        TestResultProjection.tenant_id == ctx.tenant_id,
        TestResultProjection.product_id == project.product_id,
        TestResultProjection.project_id == project.id,
    ).order_by(TestResultProjection.created_at.desc(), TestResultProjection.id).limit(101)).all()
    found = []
    for row in rows[:100]:
        try:
            value = stage_projection(s, ctx, project, row.id, row.revision)
        except DomainError as error:
            if error.code not in SOURCE_ERRORS:
                raise
            continue
        found.append({key: value[key] for key in
                      ("id", "revision", "run_id", "run_revision", "result", "final",
                       "basis_sha256", "required_source_read_set")})
    return {"items": found, "has_more": len(rows) > 100}
