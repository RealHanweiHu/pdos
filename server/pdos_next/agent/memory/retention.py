"""Daily bounded collection; each batch is independently committed and retryable."""

from uuid import UUID

from sqlalchemy import text
from temporalio import activity

from pdos_next.core.database import tenant_session


class RetentionActivity:
    def __init__(self, dispatch_engine):
        self.engine = dispatch_engine

    @activity.defn(name="purge_memory_retention")
    def purge(self, reference: dict):
        tenant = UUID(reference["tenant_id"])
        counts = {"runs": 0, "vectors": 0}
        while True:
            with tenant_session(self.engine, tenant) as session:
                row = (
                    session.execute(
                        text("SELECT * FROM memory_purge_private_data(:t,100)"), {"t": tenant}
                    )
                    .mappings()
                    .one()
                )
            for key in counts:
                counts[key] += row[key]
            activity.heartbeat(counts)
            if max(row.values()) < 100:
                return counts
