"""P279 / P283 / D974: the owner's named kit confirmation.

The pilot does not compute inventory. Before a trial starts, its owner (or the project's
current owner, since the trial owner never changes) confirms in person that the kit is
complete enough, listing what is still short and the supplier commitments relied on.
``build.start`` binds the current confirmation and reserves no material or resource.
"""

from sqlalchemy import select

from pdos_next.domain.builds.models import BuildKitConfirmation
from pdos_next.domain.builds.schemas import BuildKitConfirmPayload
from pdos_next.domain.manufacturing.supply_commitments.models import SupplyCommitmentVersion
from pdos_next.domain.manufacturing.supply_execution.service import _build, _human
from pdos_next.domain.projects.models import Project
from pdos_next.errors import DomainError

OPERATION = "build.kit.confirm"
category_lifecycle_fence = True


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def current(s, ctx, build_id, *, lock=False):
    """The trial's current confirmation: the highest revision, or None.

    Rows are append-only (no UPDATE grant, so no row lock): a concurrent confirmation of
    the same revision fails on UNIQUE(build_id, revision), and callers on the write path
    already hold the trial's lock. ``lock`` is kept for readability at call sites.
    """
    del lock
    return s.scalar(
        select(BuildKitConfirmation)
        .where(
            BuildKitConfirmation.tenant_id == ctx.tenant_id,
            BuildKitConfirmation.build_id == build_id,
        )
        .order_by(BuildKitConfirmation.revision.desc())
        .limit(1)
    )


def view(row):
    if row is None:
        return None
    return {
        "id": str(row.id),
        "revision": row.revision,
        "build_revision": row.build_revision,
        "actor_id": str(row.actor_id),
        "shortages": row.shortages,
        "commitments": row.commitments,
        "note": row.note,
        "confirmed_at": row.created_at.isoformat() if row.created_at else None,
    }


def owners(s, build):
    """The people whose confirmation counts: the trial's owner and the project's owner."""
    project = s.get(Project, build.project_id)
    return {build.owner_id} | ({project.owner_id} if project is not None else set())


def is_current(s, build, row):
    """Same rule as ``protect_build_start_binding()``: this revision, by a current owner.

    A confirmation by a project owner who has since handed the project over no longer
    counts; the new owner (or the trial's owner) confirms again.
    """
    return (
        row is not None
        and row.build_revision == build.revision
        and row.actor_id in owners(s, build)
    )


def may_confirm(s, ctx, build):
    project = s.get(Project, build.project_id)
    return (
        project is not None
        and project.status == "active"
        and ctx.requester_id in {build.owner_id, project.owner_id}
    )


def validate(s, ctx, command, product, payload: BuildKitConfirmPayload):
    from pdos_next.domain.builds.lifecycle import require_open
    from pdos_next.domain.builds.start import service as starts

    if ctx.run_id is not None or ctx.agent_run_id is not None:
        raise DomainError(
            "NAMED_DECISION_REQUIRED", "齐套由本轮负责人或在办项目的负责人本人确认。", 403
        )
    _human(s, ctx, product.id, write=True)
    # Read, not owner-write: the project's owner may confirm a trial someone else created;
    # ``may_confirm`` below (and the INSERT policy) decide who.
    build = _build(s, ctx, product.id, payload.build_id)
    require_open(build)
    if command.expected_revision != product.revision:
        raise DomainError("VERSION_CONFLICT", "型号版本已变化。")
    if payload.expected_build_revision != build.revision:
        raise DomainError("VERSION_CONFLICT", "试制计划版本已变化。")
    if starts._start(s, ctx, product.id, build.id) is not None:
        raise DomainError("BUILD_ALREADY_STARTED", "本轮已开工，齐套确认按开工时的版本保留。", 409)
    if not may_confirm(s, ctx, build):
        raise DomainError(
            "NAMED_DECISION_REQUIRED", "齐套由本轮负责人或在办项目的负责人本人确认。", 403
        )
    previous = current(s, ctx, build.id, lock=True)
    if (previous.id if previous else None) != payload.previous_confirmation_id or (
        previous.revision if previous else 0
    ) != payload.expected_previous_revision:
        raise DomainError("VERSION_CONFLICT", "齐套确认已有新版本，请重新读取。")
    for ref in payload.commitments:
        found = s.scalar(
            select(SupplyCommitmentVersion.id).where(
                SupplyCommitmentVersion.tenant_id == ctx.tenant_id,
                SupplyCommitmentVersion.product_id == product.id,
                SupplyCommitmentVersion.build_id == build.id,
                SupplyCommitmentVersion.commitment_id == ref.commitment_id,
                SupplyCommitmentVersion.revision == ref.revision,
            )
        )
        if found is None:
            raise DomainError("FORBIDDEN_SCOPE", "所列供方承诺不属于本轮或当前不可读。", 403)
    return build, previous


def preview_view(s, ctx, command, product, payload):
    build, previous = validate(s, ctx, command, product, payload)
    return {
        "operation": command.operation,
        **semantic(payload),
        "build_name": build.name,
        "revision": (previous.revision if previous else 0) + 1,
        "effect": (
            "具名确认本轮齐套（试点不在系统里核算库存）。"
            f"列出 {len(payload.shortages)} 项缺料、{len(payload.commitments)} 条供方承诺；"
            "开工时绑定这一版，不预占物料与设备资源。"
        ),
    }


def apply_validated(s, ctx, command, product, payload, validated):
    build, previous = validated
    row = BuildKitConfirmation(
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=build.project_id,
        build_id=build.id,
        build_revision=build.revision,
        revision=(previous.revision if previous else 0) + 1,
        previous_confirmation_id=previous.id if previous else None,
        actor_id=ctx.requester_id,
        visibility=build.visibility,
        shortages=[item.model_dump(mode="json") for item in payload.shortages],
        commitments=[item.model_dump(mode="json") for item in payload.commitments],
        note=payload.note,
    )
    s.add(row)
    return row, "build_kit_confirmation", build.visibility
