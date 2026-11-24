"""Trace fixed Run samples through SampleUnit.lot_id to the trial's confirmed output."""

from uuid import UUID

from sqlalchemy import Integer, String, Uuid, cast, column, func, select, true
from sqlalchemy.dialects.postgresql import array

from pdos_next.domain.builds.execution.models import BuildLot, SampleUnit
from pdos_next.domain.projects.work.rules import require

from .models import ToolTrialVersion


def _output_lots():
    return ToolTrialVersion.body["trial"]["output_lot_ids"]


def check_output_lots(s, ctx, build, lot_ids):
    if not lot_ids:
        return
    # A trial is readable wherever its Build is. Do not publish a narrower lot there.
    visible = s.scalars(
        select(BuildLot.id).where(
            BuildLot.tenant_id == ctx.tenant_id,
            BuildLot.product_id == build.product_id,
            BuildLot.build_id == build.id,
            BuildLot.id.in_(lot_ids),
            BuildLot.visibility == build.visibility,
        )
    ).all()
    require(
        set(visible) == set(lot_ids),
        "试模产出批次不在本 Build 的可见范围。",
        "FORBIDDEN_SCOPE",
        403,
    )
    require(len(visible) == len(lot_ids), "试模产出批次重复。", "VALIDATION_FAILED")
    # The host holds the product write lock when it confirms the trial.
    claimed = select(ToolTrialVersion.id).where(
        ToolTrialVersion.tenant_id == ctx.tenant_id,
        ToolTrialVersion.product_id == build.product_id,
        ToolTrialVersion.build_id == build.id,
        _output_lots().has_any(array([str(lot_id) for lot_id in lot_ids])),
    )
    require(not s.scalar(claimed.exists().select()), "产出批次已关联其他试模。", "VERSION_CONFLICT")


def contains_trial_samples(s, ctx, product_id, run):
    """P95 requires an outcome if any actual Run sample came from a trial."""
    matched = (
        select(SampleUnit.id)
        .join(ToolTrialVersion, ToolTrialVersion.build_id == SampleUnit.build_id)
        .where(
            SampleUnit.tenant_id == ctx.tenant_id,
            SampleUnit.product_id == product_id,
            SampleUnit.build_id == run.build.id,
            SampleUnit.id.in_([sample.id for sample in run.samples]),
            ToolTrialVersion.tenant_id == ctx.tenant_id,
            ToolTrialVersion.product_id == product_id,
            _output_lots().has_key(cast(SampleUnit.lot_id, String)),
        )
    )
    return s.scalar(matched.exists().select())


def latest_disposition(s, trial):
    """A whole-Run decision covers this trial only if every fixed sample traces to it."""
    from pdos_next.domain.verification.launch.models import VerificationRunVersion
    from pdos_next.domain.verification.results.models import TestResultActionFact

    lot_ids = [UUID(value) for value in trial.body["trial"].get("output_lot_ids", ())]
    if not lot_ids:
        return None
    run, action = VerificationRunVersion, TestResultActionFact
    samples = run.run_snapshot["samples"]
    tested = (
        func.jsonb_to_recordset(samples)
        .table_valued(column("id", Uuid), column("revision", Integer))
        .render_derived(with_types=True)
        .lateral("tested")
    )
    return s.scalar(
        select(action)
        .join(run, run.id == action.run_version_id)
        .join(tested, true())
        .join(SampleUnit, SampleUnit.id == tested.c.id)
        .where(
            action.tenant_id == trial.tenant_id,
            action.product_id == trial.product_id,
            action.build_id == trial.build_id,
            action.operation == "test.disposition.decide",
            SampleUnit.tenant_id == trial.tenant_id,
            SampleUnit.product_id == trial.product_id,
            SampleUnit.build_id == trial.build_id,
            SampleUnit.revision == tested.c.revision,
            SampleUnit.lot_id.in_(lot_ids),
        )
        .group_by(action.id, run.id)
        .having(func.count() == func.jsonb_array_length(samples))
        .order_by(action.created_at.desc(), action.id.desc())
        .limit(1)
    )
