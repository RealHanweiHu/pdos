"""Read PVT first-pass yield from the existing fixed-cohort pilot owner."""

from decimal import Decimal

from sqlalchemy import select

from pdos_next.core.models import ObjectAudience, now
from pdos_next.core.service import digest
from pdos_next.domain.manufacturing.trials import native_service, pilot_result_rules
from pdos_next.domain.manufacturing.trials.native_models import NativePilotObservation
from pdos_next.errors import DomainError
from pdos_next.schemas.manufacturing_trials.pilot_results import RecordedBatch

RULE_VERSION = "pilot_first_pass_yield@1"


def read(s, ctx, project, identity, revision):
    row = s.scalar(select(NativePilotObservation).where(
        NativePilotObservation.tenant_id == ctx.tenant_id,
        NativePilotObservation.product_id == project.product_id,
        NativePilotObservation.project_id == project.id,
        NativePilotObservation.id == identity, NativePilotObservation.revision == revision,
    ))
    if row is None:
        raise DomainError("SOURCE_UNAVAILABLE", "固定试产结果不在本项目可读范围。", 403)
    safe = project.visibility == "private" or row.visibility == "category"
    if not safe and project.visibility == row.visibility == "audience":
        def audience(table, identity, owner):
            return {owner, *s.scalars(select(ObjectAudience.principal_id).where(
                ObjectAudience.tenant_id == ctx.tenant_id,
                ObjectAudience.category_id == ctx.category_id,
                ObjectAudience.object_type == table, ObjectAudience.subject_id == identity,
            ))}

        safe = audience("projects", project.id, project.owner_id) <= audience(
            "native_pilot_observations", row.id, row.owner_id,
        )
    if not safe:
        raise DomainError("FORBIDDEN_SCOPE", "试产指标的固定依据须覆盖项目受众。", 403)
    from pdos_next.domain.builds.configurations.evidence import configuration

    root, view = native_service.get_pilot(s, ctx, project.product_id, row.pilot_id)
    current = view["current"]
    selected = next((value for value in view["observations"] if value["id"] == str(row.id)), None)
    if (
        current["latest_observation_id"] != str(row.id) or current["revision"] != revision
        or selected is None or selected["source_status"] != "current"
        or view["pilot"]["source_status"] != "current"
        or selected["fixed_scope"] is None or selected["projection"] is None
    ):
        raise DomainError("SOURCE_STALE", "试产结果或固定统计口径需要重核。")
    batch = RecordedBatch.model_validate({"fixed": selected["fixed_scope"],
                                         "record": selected["record"]})
    projection = pilot_result_rules.project(batch, checked_at=now())
    return {
        "kind": "pilot_result",
        "id": str(row.id),
        "revision": revision,
        "build_id": str(root.build_id),
        "build_revision": root.build_revision,
        "tested_configurations": [
            configuration(
                s, ctx, project.product_id, root.engineering_configuration_id, root.process_id
            )
        ],
        "run_id": str(row.pilot_id),
        "run_revision": revision,
        "basis_sha256": digest(selected["fixed_scope"]),
        "rules_version": RULE_VERSION,
        "final": projection.metrics.first_pass_yield.partition_complete,
        "result": projection.metrics.first_pass_yield.state,
        "batch": batch.model_dump(mode="json"),
        "required_source_read_set": list(
            {
                ref["artifact_id"]: ref
                for ref in [
                    *view["pilot"]["required_source_read_set"],
                    *selected["required_source_read_set"],
                ]
            }.values()
        ),
    }


def calculate(metric, values):
    if not values:
        return {**metric, "state": "unknown", "rule_version": RULE_VERSION,
                "reason": "尚未绑定固定投入与首测分区齐全的试产结果"}
    batches = tuple(RecordedBatch.model_validate(value["batch"]) for value in values)
    projection = (
        pilot_result_rules.project(batches[0], checked_at=now()) if len(batches) == 1 else
        pilot_result_rules.aggregate(batches, checked_at=now())
    )
    rate = projection.metrics.first_pass_yield
    percent = rate.value * Decimal(100) if rate.state == "known" else None
    return {
        **metric, "rule_version": RULE_VERSION,
        "state": "unknown" if percent is None
        else "met" if percent >= metric["minimum_percent"] else "unmet",
        "percent": float(percent) if percent is not None else None, "total": rate.denominator,
        "warnings": list(projection.metrics.warnings),
        "counts": {key: value for key, value in {
            "pass": rate.numerator, "fail": projection.counts.first_failed,
            "indeterminate": projection.counts.first_unknown,
        }.items() if value is not None},
        "reason": "按固定投入的首测结果计算" if percent is not None
        else "固定投入、首测分区或最小样本仍待核对",
        "projections": [{key: value[key] for key in
                         ("kind", "id", "revision", "run_id", "basis_sha256", "rules_version")}
                        for value in values],
    }
