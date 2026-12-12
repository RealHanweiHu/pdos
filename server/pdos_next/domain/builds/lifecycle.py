"""Named decisions about a fixed trial, independent of its original plan."""

from sqlalchemy import select

from pdos_next.core.models import now
from pdos_next.domain.builds.execution.models import ActualConfiguration
from pdos_next.domain.builds.models import BuildLifecycleDecision
from pdos_next.domain.builds.schemas import BuildEndPayload
from pdos_next.domain.builds.start import service as starts
from pdos_next.domain.manufacturing.supply_execution.service import _build, _human, _sources
from pdos_next.errors import DomainError

category_lifecycle_fence = True


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def require_open(build):
    if build.status in {"cancelled", "completed"}:
        raise DomainError("BUILD_ENDED", "本轮试制已结束，不能再变更执行事实。", 409)


def validate(s, ctx, command, product, payload):
    _human(s, ctx, product.id, write=True)
    end = isinstance(payload, BuildEndPayload)
    build = _build(s, ctx, product.id, payload.build_id, write=end)
    require_open(build)
    if command.expected_revision != product.revision:
        raise DomainError("VERSION_CONFLICT", "型号版本已变化。")
    if end:
        if payload.expected_build_revision != build.revision:
            raise DomainError("VERSION_CONFLICT", "试制计划版本已变化。")
        if payload.status == "completed" and starts._start(s, ctx, product.id, build.id) is None:
            raise DomainError("BUILD_NOT_STARTED", "完成试制需要已登记开工。")
    else:
        row = s.get(ActualConfiguration, payload.actual_configuration_id)
        if row is None or (row.tenant_id, row.product_id, row.build_id) != (
            ctx.tenant_id,
            product.id,
            build.id,
        ):
            raise DomainError("FORBIDDEN_SCOPE", "实际配置不在本轮可读范围。", 403)
        if row.revision != payload.expected_actual_revision:
            raise DomainError("VERSION_CONFLICT", "实际配置版本已变化。")
        if not starts.actual_differs_from_plan(row, build):
            raise DomainError("NO_CONFIGURATION_DEVIATION", "本项配置与计划一致。")
        given = {str(ref.artifact_id): ref.expected_revision for ref in command.source_read_set}
        if any(
            given.get(ref["artifact_id"]) != ref["expected_revision"]
            for ref in row.required_source_read_set
        ):
            raise DomainError("MISSING_REQUIRED_EVIDENCE", "接受偏差须固定该项实际配置的来源版本。")
        _sources(s, ctx, product.id, row.required_source_read_set, row.sources)
        _, assessment = starts._current_assessment(s, ctx, product.id, build.id, lock=True)
        purpose = starts._scope_of(assessment).purpose if assessment is not None else build.purpose
        authority = starts._authority(
            s, ctx, product.id, build, "build.engineering.authorize", purpose, now(), write=True
        )
        starts._require_authority(authority, "engineering")
        if s.scalar(
            select(BuildLifecycleDecision.id).where(
                BuildLifecycleDecision.actual_configuration_id == row.id
            )
        ):
            raise DomainError("DEVIATION_ALREADY_ACCEPTED", "本项实际配置偏差已具名接受。")
    return build


def preview_view(s, ctx, command, product, payload):
    return {"operation": command.operation, **semantic(payload), "actor_id": str(ctx.requester_id)}


def apply_validated(s, ctx, command, product, payload, build):
    end = isinstance(payload, BuildEndPayload)
    row = BuildLifecycleDecision(
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=build.project_id,
        build_id=build.id,
        actual_configuration_id=None if end else payload.actual_configuration_id,
        status=payload.status if end else "accepted",
        actor_id=ctx.requester_id,
        reason=payload.reason,
    )
    s.add(row)
    if end:
        from pdos_next.domain.builds.operational_facts.models import (
            MaterialHold,
            OperationalAsset,
            ResourceOccupancy,
        )

        held = select(MaterialHold.asset_id).where(MaterialHold.build_id == build.id)
        used = select(ResourceOccupancy.asset_id).where(
            ResourceOccupancy.build_id == build.id, ResourceOccupancy.owner_kind == "build"
        )
        for asset in s.scalars(
            select(OperationalAsset)
            .where(OperationalAsset.id.in_(held.union(used)))
            .order_by(OperationalAsset.id)
            .with_for_update()
        ):
            asset.occupancy_epoch += 1
    return row, "build_lifecycle_decision", build.visibility
