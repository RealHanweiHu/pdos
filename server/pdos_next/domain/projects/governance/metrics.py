"""Versioned review indicators over explicitly bound fixed test-result coverage."""

from uuid import UUID

from pdos_next.errors import DomainError

RULE_VERSION = "fixed_test_coverage_pass_percent@1"
SOURCE_ERRORS = {"FORBIDDEN_SCOPE", "SOURCE_UNAVAILABLE", "SOURCE_STALE", "VERSION_CONFLICT",
                 "CONFIGURATION_MISMATCH",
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


BUILD_TYPES = {
    "evt": ("prototype",),
    "dvt": ("tool_trial",),
    "pvt": ("pilot",),
    "prototype_validation": ("prototype", "tool_trial"),
}


def _target(s, ctx, project, stage, release, *, pinned=None):
    from sqlalchemy import select

    from pdos_next.domain.builds.configurations.evidence import configuration, require_current
    from pdos_next.domain.builds.configurations.models import (
        BomCurrent,
        EngineeringConfiguration,
        EngineeringCurrent,
        ProcessCurrent,
    )
    from pdos_next.domain.builds.models import Build

    if release is not None:
        if not release.get("current_for_stage"):
            raise DomainError("RECHECK_REQUIRED", "指标所据的发布包需要复核。")
        subject = release["package"]["declaration"]["subject_config"]
        fixed = configuration(
            s,
            ctx,
            project.product_id,
            subject["engineering_configuration"]["id"],
            subject["manufacturing_configuration"]["id"],
        )
    elif pinned is not None:
        # A second, independent series does not supersede an already submitted review.
        fixed = pinned
    else:
        # With multiple applicable configurations the reviewer must select a package.
        query = (
            select(Build.engineering_configuration_id, Build.manufacturing_configuration_id)
            .join(
                EngineeringCurrent,
                EngineeringCurrent.version_id == Build.engineering_configuration_id,
            )
            .join(ProcessCurrent, ProcessCurrent.version_id == Build.manufacturing_configuration_id)
            .join(
                EngineeringConfiguration,
                EngineeringConfiguration.id == Build.engineering_configuration_id,
            )
            .join(BomCurrent, BomCurrent.version_id == EngineeringConfiguration.bom_id)
            .where(
                Build.tenant_id == ctx.tenant_id,
                Build.product_id == project.product_id,
                Build.project_id == project.id,
            )
        )
        if project.visibility != "private":
            query = query.where(Build.visibility == "category")
        if stage["key"] in BUILD_TYPES:
            query = query.where(Build.type.in_(BUILD_TYPES[stage["key"]]))
        pairs = s.execute(query.distinct().limit(2)).all()
        if len(pairs) != 1:
            raise DomainError(
                "RECHECK_REQUIRED", "当前阶段没有唯一适用的试制配置，请绑定当前发布包。"
            )
        fixed = configuration(s, ctx, project.product_id, *pairs[0])
    require_current(s, ctx, project.product_id, fixed)
    return fixed


def _check(s, ctx, project, stage, projection, ref, target, release):
    from pdos_next.domain.builds.models import Build

    if ref.get("configuration", target) != target:
        raise DomainError("RECHECK_REQUIRED", "评审时固定的配置已变化，请重新绑定指标。")
    build = s.get(Build, UUID(projection["build_id"]))
    if not build or (build.tenant_id, build.product_id, build.project_id, build.revision) != (
        ctx.tenant_id,
        project.product_id,
        project.id,
        projection["build_revision"],
    ):
        raise DomainError("RECHECK_REQUIRED", "指标的固定试制轮次不可读。")
    types = BUILD_TYPES.get(stage["key"])
    if types and build.type not in types:
        raise DomainError("CONFIGURATION_MISMATCH", "测试轮次不属于本阶段的试制类型。")
    if any(fixed != target for fixed in projection["tested_configurations"]):
        receipt = next(
            (
                item
                for item in (release or {}).get("verification_carryovers", ())
                if projection.get("kind") != "pilot_result"
                and (item["id"], item["revision"])
                == (projection["run_id"], projection["run_revision"])
                and item["tested"] == projection["tested_configurations"]
                and item["target"] == target
            ),
            None,
        )
        if receipt is None:
            raise DomainError(
                "CONFIGURATION_MISMATCH", "测试实装配置与阶段配置不符，缺具名沿用回执。"
            )
        projection["carryover"] = receipt
    projection["configuration"] = target


def evaluate(s, ctx, project, stage, bindings, *, strict=False, release=None):
    from pdos_next.domain.verification.results.service import stage_projection

    definitions = {item["key"]: item for item in stage.get("metrics", ())}
    if set(bindings) - definitions.keys():
        raise DomainError("VALIDATION_FAILED", "指标须属于当前版本阶段框架。", 422)
    result, reads, target = [], {}, None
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
            projections = [
                reader(s, ctx, project, UUID(ref["id"]), ref["revision"]) for ref in refs
            ]
            if projections and target is None:
                target = _target(
                    s, ctx, project, stage, release, pinned=refs[0].get("configuration")
                )
            for projection, ref in zip(projections, refs, strict=True):
                _check(s, ctx, project, stage, projection, ref, target, release)
        except DomainError as error:
            if strict:
                raise
            if error.code not in SOURCE_ERRORS and error.reason not in SOURCE_ERRORS:
                raise
            unavailable = {**metric, "state": "unknown", "rule_version": rule,
                           "reason": "固定结果或其来源需要重新核对"}
            if error.reason in {"CONFIGURATION_MISMATCH", "RECHECK_REQUIRED"}:
                unavailable.update(applicability="needs_recheck", reason=error.message)
            result.append(unavailable)
            continue
        for projection in projections:
            reads.update({ref["artifact_id"]: ref
                          for ref in projection["required_source_read_set"]})
        assessed = (pilot_metrics.calculate if pilot else calculate)(metric, projections)
        if projections:
            assessed["configuration"] = target
            assessed["evidence"] = [
                {
                    k: value[k]
                    for k in (
                        "id",
                        "revision",
                        "build_id",
                        "build_revision",
                        "tested_configurations",
                        "carryover",
                    )
                    if k in value
                }
                for value in projections
            ]
        result.append(assessed)
    return result, list(reads.values())


def choices(s, ctx, project, *, stage, release=None):
    from sqlalchemy import select

    from pdos_next.domain.verification.results.models import TestResultProjection
    from pdos_next.domain.verification.results.service import stage_projection

    try:
        target = _target(s, ctx, project, stage, release)
    except DomainError as error:
        if error.code not in SOURCE_ERRORS and error.reason not in SOURCE_ERRORS:
            raise
        return {"items": [], "has_more": False}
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
                _check(s, ctx, project, stage, value, {}, target, release)
            except DomainError as error:
                if error.code not in SOURCE_ERRORS and error.reason not in SOURCE_ERRORS:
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
            _check(s, ctx, project, stage, value, {}, target, release)
        except DomainError as error:
            if error.code not in SOURCE_ERRORS and error.reason not in SOURCE_ERRORS:
                raise
            continue
        found.append({key: value[key] for key in
                      ("id", "revision", "run_id", "run_revision", "result", "final",
                       "basis_sha256", "required_source_read_set")})
    return {"items": found, "has_more": len(rows) > 100}
