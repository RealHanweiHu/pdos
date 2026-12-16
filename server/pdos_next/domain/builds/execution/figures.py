"""每个 Build 的批次数与样件数 (D981): one count for the build-execution page and `build.read`.

Every recorded output lot (`BuildLot`) and every identified sample (`SampleUnit`) the reader
may see counts once for its Build; nothing here judges whether a lot or sample is usable.
"""

from sqlalchemy import func, select

from .models import BuildLot, SampleUnit


def build_execution_figures(s, ctx, product_id, *, build_ids=None, include_private=True):
    """{build_id: {"lots": n, "samples": n}} for the given Builds (all the product's if None)."""
    found = {}
    for key, model in (("lots", BuildLot), ("samples", SampleUnit)):
        query = (
            select(model.build_id, func.count())
            .where(model.tenant_id == ctx.tenant_id, model.product_id == product_id)
            .group_by(model.build_id)
        )
        if build_ids is not None:
            query = query.where(model.build_id.in_(list(build_ids)))
        if not include_private:
            query = query.where(model.visibility != "private")
        for build_id, count in s.execute(query):
            found.setdefault(str(build_id), {"lots": 0, "samples": 0})[key] = count
    for build_id in build_ids or ():
        found.setdefault(str(build_id), {"lots": 0, "samples": 0})
    return found
