"""Visible current measurements, ordered by actual execution within each request."""

from sqlalchemy import Uuid, column, exists, select, table

current_pairs = table(
    "verification_current_pair_results",
    *(
        column(name, Uuid)
        for name in (
            "tenant_id",
            "category_id",
            "product_id",
            "build_id",
            "request_id",
            "run_id",
            "run_version_id",
            "sample_id",
            "measurement_id",
        )
    ),
    column("item_id"),
    column("result"),
)


def current_measurement(s, ctx, product_id, run_id, measurement_id):
    pair = current_pairs.c
    return s.scalar(
        select(
            exists().where(
                pair.tenant_id == ctx.tenant_id,
                pair.product_id == product_id,
                pair.run_id == run_id,
                pair.measurement_id == measurement_id,
            )
        )
    )


def list_current(s, ctx, product_id, build_id, run_id):
    pair = current_pairs.c
    query = select(current_pairs).where(
        pair.tenant_id == ctx.tenant_id, pair.product_id == product_id
    )
    if build_id is not None:
        query = query.where(pair.build_id == build_id)
    if run_id is not None:
        query = query.where(pair.run_id == run_id)
    return [
        dict(row)
        for row in s.execute(
            query.order_by(pair.request_id, pair.sample_id, pair.item_id)
        ).mappings()
    ]
