"""Exact product configuration pins shared by Build, release and stage evidence."""

from uuid import UUID

from sqlalchemy import select

from pdos_next.domain.builds.execution.models import ActualConfiguration
from pdos_next.errors import DomainError

from .models import (
    BomCurrent,
    EngineeringConfiguration,
    EngineeringCurrent,
    ProcessCurrent,
    ProcessRevision,
)


def ref(identity, revision):
    return {"id": str(identity), "revision": revision}


def pins(engineering, process):
    return {
        "bom": ref(engineering.bom_id, engineering.bom_revision),
        "engineering_configuration": ref(engineering.id, engineering.revision),
        "manufacturing_configuration": ref(process.id, process.revision),
    }


def configuration(s, ctx, pid, engineering_id, process_id):
    engineering = s.get(EngineeringConfiguration, UUID(str(engineering_id)))
    process = s.get(ProcessRevision, UUID(str(process_id)))
    if (
        not engineering
        or not process
        or (engineering.tenant_id, engineering.product_id) != (ctx.tenant_id, pid)
        or (process.tenant_id, process.product_id) != (ctx.tenant_id, pid)
        or (process.engineering_configuration_id, process.engineering_revision)
        != (engineering.id, engineering.revision)
    ):
        raise DomainError("RECHECK_REQUIRED", "无法核对工程与制造配置的固定版本。")
    return pins(engineering, process)


def require_current(s, ctx, pid, fixed):
    for key, model in (
        ("bom", BomCurrent),
        ("engineering_configuration", EngineeringCurrent),
        ("manufacturing_configuration", ProcessCurrent),
    ):
        selected = fixed[key]
        head = s.scalar(
            select(model).where(
                model.tenant_id == ctx.tenant_id,
                model.product_id == pid,
                model.version_id == UUID(selected["id"]),
                model.revision == selected["revision"],
            )
        )
        if head is None:
            raise DomainError(
                "RECHECK_REQUIRED",
                "BOM、工程或制造配置已换版，请重新核对。",
                detail={"configuration_recheck": True},
            )


def tested_configurations(s, ctx, pid, run):
    """Coverage is pinned to samples' as-built configurations, including physical deviations."""
    covered = {pair.sample_id for pair in run.coverage}
    versions = {sample.actual_configuration for sample in run.samples if sample.id in covered}
    if not versions or covered - {sample.id for sample in run.samples}:
        raise DomainError("RECHECK_REQUIRED", "测试缺少固定覆盖样品或实装配置。")
    rows = s.scalars(
        select(ActualConfiguration).where(
            ActualConfiguration.tenant_id == ctx.tenant_id,
            ActualConfiguration.product_id == pid,
            ActualConfiguration.project_id == run.scope.project_id,
            ActualConfiguration.build_id == run.build.id,
            ActualConfiguration.build_revision == run.build.revision,
            ActualConfiguration.id.in_([v.id for v in versions]),
        )
    )
    actual = {(row.id, row.revision): row for row in rows}
    if set(actual) != {(v.id, v.revision) for v in versions}:
        raise DomainError("RECHECK_REQUIRED", "无法核对测试覆盖样品的实装版本。")
    result = []
    for key in sorted(actual):
        row = actual[key]
        fixed = configuration(
            s,
            ctx,
            pid,
            row.actual_engineering_configuration_id,
            row.actual_manufacturing_configuration_id,
        )
        if (
            fixed["engineering_configuration"]["revision"] != row.actual_engineering_revision
            or fixed["manufacturing_configuration"]["revision"] != row.actual_manufacturing_revision
        ):
            raise DomainError("RECHECK_REQUIRED", "实装配置与固定修订不符。")
        if fixed not in result:
            result.append(fixed)
    return result
