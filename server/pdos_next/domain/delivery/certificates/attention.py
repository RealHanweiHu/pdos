"""Read-only 30-calendar-day renewal prompts, using the exact current certificate."""

from datetime import timedelta

from sqlalchemy import String, case, cast, func, literal, select

from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.work.followup import QUEUE, blocked, grant_join

from .models import CertificateCurrent, CertificateVersion

KIND = "certificate_expiry"


def due(ctx, *, project_ids=None):
    v, c = CertificateVersion, CertificateCurrent
    today = func.transaction_timestamp()
    phase = case((v.valid_until <= today, "overdue"), else_="due_soon")
    query = (
        select(
            *columns(
                key=literal(KIND + ":") + cast(v.record_id, String),
                kind=KIND,
                queue=QUEUE,
                tenant_id=v.tenant_id,
                source_id=v.record_id,
                version_id=v.id,
                revision=v.revision,
                category_id=v.category_id,
                product_id=v.product_id,
                project_id=v.project_id,
                owner_id=v.owner_id,
                visibility=v.visibility,
                recorded_at=v.valid_until,
                title=v.market + " · " + v.scheme + " · " + v.body["certificate_number"].astext,
                reason="证书已到期或将在 30 天内到期，请核对续证进展。",
                state=v.state,
                responsible_id=v.owner_id,
                responsibility="certificate_owner",
                target="project",
                due_at=v.valid_until,
                details=func.jsonb_build_object(
                    "view",
                    "review",
                    "rule",
                    KIND,
                    "rule_label",
                    "证书到期",
                    "due_prompt",
                    True,
                    "phase",
                    phase,
                    "model_calls",
                    False,
                ),
                **blocked(),
            )
        )
        .select_from(c)
        .join(v, c.version_id == v.id)
        .where(
            v.tenant_id == ctx.tenant_id,
            c.state.in_(("granted", "expired", "suspended")),
            v.valid_until <= today + timedelta(days=30),
        )
    )
    if project_ids is None:
        query = query.where(v.owner_id == ctx.requester_id)
    else:
        query = query.where(v.project_id.in_(project_ids))
    return grant_join(query, v, ctx)
