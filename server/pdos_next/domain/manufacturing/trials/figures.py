"""试产首遍良率与最终合格率 (D981): one reading for the pilots page and 小Pai's `build.read`.

Each pilot's rates are those its current pointer's observation stored when it was recorded
(`pilot_result_rules.project`, kept as the observation's projection); nothing is recomputed
here. A pilot without an observation, or whose observation has no projection, reports none.
"""

from sqlalchemy import select

from .native_models import NativePilotCurrent, NativePilotObservation, NativePilotRun

RATES = ("first_pass_yield", "final_good_yield")


def pilot_figures(s, ctx, product_id, project_id, *, build_id=None, include_private=True):
    """One row per pilot of the project (or of one Build), oldest first."""
    observation = NativePilotObservation
    query = (
        select(NativePilotRun.id, NativePilotRun.build_id, NativePilotCurrent.revision,
               observation.id, observation.projection)
        .join(
            NativePilotCurrent,
            (NativePilotCurrent.tenant_id == NativePilotRun.tenant_id)
            & (NativePilotCurrent.product_id == NativePilotRun.product_id)
            & (NativePilotCurrent.pilot_id == NativePilotRun.id),
        )
        .outerjoin(
            observation,
            (observation.tenant_id == NativePilotCurrent.tenant_id)
            & (observation.product_id == NativePilotCurrent.product_id)
            & (observation.id == NativePilotCurrent.latest_observation_id),
        )
        .where(
            NativePilotRun.tenant_id == ctx.tenant_id,
            NativePilotRun.product_id == product_id,
            NativePilotRun.project_id == project_id,
        )
        .order_by(NativePilotRun.created_at, NativePilotRun.id)
    )
    if build_id is not None:
        query = query.where(NativePilotRun.build_id == build_id)
    if not include_private:
        query = query.where(NativePilotRun.visibility != "private")
    rows = []
    for pilot_id, pilot_build, revision, observation_id, projection in s.execute(query):
        metrics = (projection or {}).get("metrics") or {}
        rows.append({
            "pilot_id": str(pilot_id),
            "build_id": str(pilot_build),
            "revision": revision,
            "observation_id": str(observation_id) if observation_id else None,
            **{rate: metrics.get(rate) for rate in RATES},
        })
    return rows
