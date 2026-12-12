"""Append a named invalidation to the immutable run and advance its CAS pointer."""

from uuid import uuid4

from sqlalchemy import select

from pdos_next.core.models import now
from pdos_next.core.service import digest
from pdos_next.domain.builds.operational_facts.models import OperationalAsset, ResourceOccupancy
from pdos_next.domain.builds.professional_authority.service import authority_time_current
from pdos_next.domain.builds.test_resources.models import SampleRunUsage, SampleUsageSentinel
from pdos_next.domain.manufacturing.supply_execution.service import _human
from pdos_next.errors import DomainError

from . import service as launch
from .models import VerificationRunVersion

category_lifecycle_fence = True


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def validate(s, ctx, command, product, payload):
    _human(s, ctx, product.id, write=True)
    pointer, row = launch._current(s, ctx, product.id, payload.run_id, lock=True)
    if row is None:
        raise DomainError("FORBIDDEN_SCOPE", "本运行不在可读范围。", 403)
    if (
        command.expected_revision != product.revision
        or row.revision != payload.expected_run_revision
    ):
        raise DomainError("VERSION_CONFLICT", "测试运行已变化，请重新查看。")
    if row.status not in {"planned", "running"}:
        raise DomainError("INVALID_STATE", "仅待开始或进行中的测试可作废。")
    run, _ = launch._snapshot(row)
    _, request = launch.front._current(s, ctx, product.id, row.request_id, lock=True)
    authority = launch.front._assess(
        s, ctx, product.id, row.project_id, "test.run.plan", request.purpose, write=True
    )
    if not (
        authority["authorized"]
        and authority["qualified"]
        and "quality" in authority["roles"]
        and authority["subject_id"] == str(ctx.requester_id)
        and authority_time_current(authority, now())
    ):
        raise DomainError("QUALIFICATION_REQUIRED", "作废需本用途的具名测试计划负责人。", 403)
    return pointer, row, run, authority


def preview_view(s, ctx, command, product, payload):
    return {
        **semantic(payload),
        "status": "voided",
        "result": "invalid",
        "actor_id": str(ctx.requester_id),
    }


def apply_validated(s, ctx, command, product, payload, checked):
    pointer, old, run, authority = checked
    snapshot = run.model_copy(
        update={"revision": old.revision + 1, "status": "voided", "result": "invalid"}
    ).model_dump(mode="json")
    row = VerificationRunVersion(
        **{
            key: getattr(old, key)
            for key in (
                "tenant_id",
                "category_id",
                "product_id",
                "project_id",
                "build_id",
                "build_revision",
                "request_id",
                "request_version_id",
                "request_revision",
                "run_id",
                "owner_id",
                "visibility",
                "execution_plan",
                "plan_sha256",
                "input_snapshot",
                "sources",
                "required_source_read_set",
                "source_basis",
            )
        },
        id=uuid4(),
        previous_run_version_id=old.id,
        previous_revision=old.revision,
        revision=old.revision + 1,
        status="voided",
        operation=command.operation,
        reason=payload.reason,
        writer_id=ctx.requester_id,
        run_snapshot=snapshot,
        snapshot_sha256=digest(snapshot),
        authority_snapshot=authority,
        intent_digest=digest({"actor": ctx.requester_id, **semantic(payload)}),
    )
    s.add(row)
    s.flush()
    pointer.run_version_id, pointer.run_revision = row.id, row.revision
    if old.status == "running":
        resources = select(ResourceOccupancy.asset_id).where(
            ResourceOccupancy.test_run_id == old.run_id,
            ResourceOccupancy.owner_kind == "test_run",
        )
        for asset in s.scalars(
            select(OperationalAsset)
            .where(OperationalAsset.id.in_(resources))
            .order_by(OperationalAsset.id)
            .with_for_update()
        ):
            asset.occupancy_epoch += 1
        reusable = select(SampleRunUsage.sample_id).where(
            SampleRunUsage.run_id == old.run_id, SampleRunUsage.destructive.is_(False)
        )
        for sentinel in s.scalars(
            select(SampleUsageSentinel)
            .where(
                SampleUsageSentinel.tenant_id == ctx.tenant_id,
                SampleUsageSentinel.sample_id.in_(reusable),
            )
            .order_by(SampleUsageSentinel.sample_id)
            .with_for_update()
        ):
            sentinel.epoch += 1
    return row, "test_run", row.visibility
