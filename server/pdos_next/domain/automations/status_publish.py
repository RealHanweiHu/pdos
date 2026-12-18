"""P290 / D1010: publish the project's weekly report when its slot arrives (zero model).

Enabling the rule is the owner's authorization. The service session only finds the arrived
slot. The report itself is written and published in one transaction under the owner's own
identity, through the same command the page sends, so permissions, receipts and notifications
are the page's own. The publication row keeps the rule, its enabled version and the slot; the
database accepts it only for the current enabled version, the current owner and an active
project, and only once per rule and slot. Nothing runs here for a model-written report.
"""

from datetime import UTC, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text

from pdos_next.core.contracts import Command
from pdos_next.core.database import category_transaction
from pdos_next.core.models import Category, Product, now
from pdos_next.core.service import Context, execute
from pdos_next.domain.projects.work import owner, status_auto, status_draft
from pdos_next.domain.projects.work.constants import STATUS
from pdos_next.domain.projects.work.models import ProjectStatusPublication as Publication
from pdos_next.errors import DomainError

from .trigger_time import Schedule

TEMPLATE = status_auto.TEMPLATE
# Someone changed the product while the report was being written: the next wake tries again.
RETRY = frozenset({"VERSION_CONFLICT"})


def arrived(s, grant, spec, at):
    """The latest arrived slot this rule has not answered yet, or None."""
    schedule = Schedule.model_validate(spec.trigger_config)
    last = s.scalar(
        select(Publication.slot_at)
        .where(Publication.tenant_id == grant.tenant_id, Publication.rule_id == grant.rule_id)
        .order_by(Publication.slot_at.desc())
        .limit(1)
    )
    due = schedule.due(at, last_due=last)
    # A slot from before the rule was enabled was never authorized.
    return due if due is not None and due >= grant.created_at else None


def answered(s, grant):
    """How many slots this enabled version has answered; it has no Runs to count."""
    return s.scalar(
        select(func.count())
        .select_from(Publication)
        .where(
            Publication.tenant_id == grant.tenant_id,
            Publication.published_version_id == grant.published_version_id,
        )
    )


def _key(grant, slot_at):
    return f"status-publish:{grant.rule_id}:{slot_at.astimezone(UTC):%Y%m%dT%H%M%S%fZ}"


def _period_start(spec, slot_at):
    schedule = Schedule.model_validate(spec.trigger_config)
    before = slot_at - timedelta(microseconds=1)
    previous = schedule.due(before)
    return previous if previous is not None else slot_at - status_auto.FIRST_PERIOD


def _record(s, ctx, ref, grant, project, slot_at, state, reason, update_id=None):
    row = Publication(
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=project.product_id,
        project_id=project.id,
        owner_id=ctx.requester_id,
        visibility=project.visibility,
        rule_id=grant.rule_id,
        published_version_id=grant.published_version_id,
        service_grant_id=UUID(ref["grant_id"]),
        slot_at=slot_at,
        state=state,
        reason=reason,
        status_update_id=update_id,
    )
    s.add(row)
    s.flush([row])
    return row


def _current(s, ctx, ref):
    """Read the authorization again as its owner: still enabled, same version, same owner."""
    from .models import AutomationRuleCurrent as Current
    from .models import AutomationRuleVersion as Version
    from .schemas import AutomationSpec
    from .service_models import AutomationServiceGrant as Grant

    grant = s.get(Grant, UUID(ref["grant_id"]))
    pointer = s.scalar(
        select(Current)
        .where(
            Current.tenant_id == ctx.tenant_id,
            Current.rule_id == (grant.rule_id if grant else None),
        )
    )
    if (
        grant is None
        or grant.owner_id != ctx.requester_id
        or pointer is None
        or pointer.state != "active"
        or pointer.published_version_id != grant.published_version_id
        or (grant.expires_at is not None and now() >= grant.expires_at)
    ):
        return None, None
    version = s.get(Version, grant.published_version_id)
    spec = AutomationSpec.model_validate(version.spec)
    return (grant, spec) if spec.template == TEMPLATE else (None, None)


def _lock_scope(s, ctx, product_id):
    """Category, then Product: the order every command takes, before the Project is locked.

    Pausing the rule or publishing by hand waits here, so what is read next stays true.
    """
    for query in (
        select(Category.id).where(Category.id == ctx.category_id),
        select(Product.id).where(
            Product.id == product_id, Product.category_id == ctx.category_id
        ),
    ):
        if s.scalar(query.with_for_update()) is None:
            raise DomainError("FORBIDDEN_SCOPE", "规则的品类或型号当前不可用。", 403)


def publish(engine, ref, slot_at):
    """Answer one arrived slot once. Returns the recorded state, or None to try again later.

    Raises DomainError when the owner may no longer write here at all: nothing can be
    recorded in their name, so the caller stops the rule.
    """
    owner_id = UUID(ref["owner_id"])
    ctx = Context(
        UUID(ref["tenant_id"]), owner_id, owner_id, category_id=UUID(ref["category_id"])
    )

    def answer(s, refused=None):
        s.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"status-publish:{ref['grant_id']}"},
        )
        grant, spec = _current(s, ctx, ref)
        if grant is None:
            return None
        _lock_scope(s, ctx, spec.product_id)
        s.expire_all()
        grant, spec = _current(s, ctx, ref)
        if grant is None:
            return None
        saved = s.scalar(
            select(Publication.state).where(
                Publication.tenant_id == ctx.tenant_id,
                Publication.rule_id == grant.rule_id,
                Publication.slot_at == slot_at,
            )
        )
        if saved is not None:
            return saved
        if answered(s, grant) >= spec.max_runs:
            return None  # Another wake answered the last allowed slot; the next tick stops.
        project_id = UUID(str(spec.trigger_config["project_id"]))
        project = owner.project(s, ctx, spec.product_id, project_id, lock=True)
        if project.owner_id != ctx.requester_id or project.status != "active":
            return None
        if refused is not None:
            return _record(s, ctx, ref, grant, project, slot_at, "blocked", refused).state
        at = now()
        draft = status_draft.read(
            s, ctx, spec.product_id, project.id, spec.trigger_config["original_timezone"]
        )
        state, reason = status_auto.decide(
            slot_at=slot_at,
            at=at,
            already_published=status_auto.period_has_report(
                s, ctx, project.id, _period_start(spec, slot_at)
            ),
            draft=draft,
        )
        if state != "published":
            return _record(s, ctx, ref, grant, project, slot_at, state, reason).state
        zone = ZoneInfo(spec.trigger_config["original_timezone"])
        summary, steps = status_auto.texts(
            draft,
            reason,
            status_draft.TEXT_LIMIT,
            slot=f"{slot_at.astimezone(zone):%Y-%m-%d %H:%M}",
        )
        key = _key(grant, slot_at)
        receipt = execute(
            s,
            ctx,
            Command(
                command_id=uuid5(NAMESPACE_URL, key),
                idempotency_key=key,
                operation=STATUS,
                category_id=ctx.category_id,
                product_id=project.product_id,
                expected_revision=s.get(Product, project.product_id).revision,
                source_read_set=[],
                payload={
                    "project_id": str(project.id),
                    "fact_summary": summary,
                    "next_steps": steps,
                    "task_refs": draft["task_refs"],
                },
            ),
        )
        return _record(
            s, ctx, ref, grant, project, slot_at, state, reason, UUID(str(receipt["subject_id"]))
        ).state

    try:
        return category_transaction(engine, ctx, answer)
    except DomainError as error:
        if error.code in RETRY:
            return None
        # The page's own checks refused. Say so to the owner; never publish around them.
        try:
            return category_transaction(
                engine, ctx, lambda s: answer(s, refused=status_auto.REFUSED)
            )
        except DomainError as final:
            if final.code in RETRY:
                return None
            raise
