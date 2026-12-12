"""A quality professional fixes the method, criterion and sample window for one CAPA."""

from types import SimpleNamespace
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field
from sqlalchemy import select

from pdos_next.core.contracts import Command, SourceRead
from pdos_next.core.models import Product, Receipt, RequestKey, now
from pdos_next.core.service import (
    append_receipt,
    digest,
    receipt_view,
    remember_key,
    require_access,
)
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.quality.execution import policy
from pdos_next.errors import DomainError

from . import anchor_owner, fact_commands, fact_service, fact_write
from .fact_owner import PublishedRuleMaterial, require
from .facts import IssuerRef

OPERATION = "quality.capa.rule.confirm"
_NAMED_ANCHOR = object()


class ConfirmRule(fact_commands.FactTarget):
    origin: fact_commands.VersionRef
    previous: fact_commands.FactRef | None = None
    method: fact_commands.ExactSource
    criterion: fact_commands.ExactSource
    sampling: fact_commands.ExactSamplingRequirement
    valid_until: AwareDatetime
    idempotency_key: str = Field(min_length=8, max_length=160)


class NamedRulePublisher:
    epoch = 1

    @staticmethod
    def issuer(category):
        return IssuerRef(key=f"pdos-capa:{category}", version="1", epoch=1, nature="real")

    def read(self, s, ctx, pid, payload):
        human(s, ctx)
        # FactWriteHost._anchor independently rereads the fixed origin, source bytes
        # and current issue on each prepare/refresh. Keep the captured proof bytes
        # (including its original check time) stable across that comparison.
        saved, minimum = s.info.get(_NAMED_ANCHOR, (None, 0))
        require(
            saved is not None
            and saved.origin.issue_id == payload.issue_id
            and saved.origin.scope.product_id == pid
            and saved.origin.scope.tenant_id == ctx.tenant_id
            and saved.origin.issue.capa.id == payload.capa_id
            and saved.origin.ref == payload.origin,
            "FACT_FIXED_ANCHOR_REQUIRED",
            409,
        )
        require(payload.sampling.minimum_records >= minimum, "FACT_RULE_MATERIAL_MISMATCH", 422)
        return PublishedRuleMaterial(
            saved,
            self.issuer(ctx.category_id),
            tuple(payload.sources),
            {
                "publisher": "named_quality_professional",
                "actor_id": str(ctx.actor_id),
                "minimum_records": minimum,
                "effectiveness": "indeterminate",
            },
            payload.valid_until,
        )

    def current(self, s, ctx, pid, rule):
        expected = self.issuer(ctx.category_id)
        require(
            rule.issuer == expected
            and rule.nature == "real"
            and rule.scope.product_id == pid
            and rule.scope.tenant_id == ctx.tenant_id,
            "FACT_ISSUER_REVOKED",
            409,
        )
        confirmation = s.scalar(
            select(Receipt).where(
                Receipt.tenant_id == ctx.tenant_id,
                Receipt.category_id == ctx.category_id,
                Receipt.product_id == pid,
                Receipt.operation == OPERATION,
                Receipt.subject_id == rule.ref.id,
                Receipt.subject_revision == rule.ref.revision,
                Receipt.actor_id == rule.provenance.actor_id,
                Receipt.requester_id == rule.provenance.requester_id,
            )
        )
        require(
            confirmation is not None
            and confirmation.result.get("publication_receipt_id")
            == str(rule.provenance.receipt_id),
            "FACT_ISSUER_REVOKED",
            409,
        )
        return expected


def confirm(s, ctx, pid, data):
    from pdos_next.bootstrap.capa_rule_import import publish_rule

    human(s, ctx)
    require(not ctx.agent_call_id, "NAMED_DECISION_REQUIRED", 403)
    require_access(s, ctx, pid, write=True, lock=True)
    product = s.scalar(
        select(Product)
        .where(Product.id == pid, Product.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    runtime = fact_service._runtime(s)
    publisher = runtime.host.owner.publisher
    require(type(publisher) is NamedRulePublisher, "FACT_ISSUER_OWNER_REQUIRED", 503)
    semantic = digest(
        [OPERATION, pid, ctx.actor_id, data.model_dump(mode="json", exclude={"idempotency_key"})]
    )
    prior = s.scalar(
        select(RequestKey).where(
            RequestKey.tenant_id == ctx.tenant_id,
            RequestKey.actor_id == ctx.actor_id,
            RequestKey.key == data.idempotency_key,
        )
    )
    if prior:
        if prior.digest != semantic:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号已用于其他验证规则。")
        return receipt_view(s.get(Receipt, prior.receipt_id))
    fixed = anchor_owner.read_anchor_from_actual_owner(s, ctx, pid, data.issue_id, data.origin)
    saved = fixed.anchor
    require(
        not fixed.needs_lineage_owner and saved.origin.nature == "real",
        "FACT_FIXED_ANCHOR_REQUIRED",
        409,
    )
    active = policy.assess(s, ctx, pid, saved.origin.scope.project_id, saved.origin.purpose)
    require(active["sources"], "FACT_POLICY_BINDING_MISMATCH", 409)
    clock = now()
    require(clock < data.valid_until, "RULE_NOT_CURRENT", 422)
    payload = fact_commands.RulePublicationInput(
        **data.model_dump(exclude={"idempotency_key"}),
        external_id=f"capa:{data.capa_id}",
        policy_ref=active["sources"][0],
        valid_from=clock,
        rule_material={
            "method": data.method.model_dump(mode="json"),
            "criterion": data.criterion.model_dump(mode="json"),
        },
        independence_material={"independent_verification": active["independent_verification"]},
    )
    command = Command(
        command_id=uuid4(),
        category_id=ctx.category_id,
        product_id=pid,
        operation=fact_commands.RULE_OPERATION,
        expected_revision=product.revision,
        idempotency_key=str(uuid4()),
        payload=payload.model_dump(mode="json"),
    )
    s.info[_NAMED_ANCHOR] = (saved, active.get("capa_minimum_records", 1))
    try:
        prepared = fact_write.prepare_fact(s, ctx, pid, payload, host=runtime.host, new_write=True)
        try:
            command.source_read_set = [
                SourceRead.model_validate(item.model_dump())
                for item in prepared.required_source_read_set
            ]
        finally:
            fact_service._discard(runtime, prepared)
        published = publish_rule(s, ctx, command, publisher=publisher)
    finally:
        s.info.pop(_NAMED_ANCHOR, None)
    subject = SimpleNamespace(
        id=UUID(published["subject_id"]),
        revision=published["subject_revision"],
        status="active",
        action_result={
            "tier": "T1",
            "reason": data.reason,
            "publication_receipt_id": published["id"],
        },
    )
    outer = command.model_copy(
        update={
            "operation": OPERATION,
            "command_id": uuid4(),
            "idempotency_key": data.idempotency_key,
        }
    )
    receipt = append_receipt(
        s,
        ctx,
        outer,
        "capa_verification_rule_confirmation",
        subject,
        semantic,
        semantic,
        payload.visibility,
    )
    remember_key(s, ctx, data.idempotency_key, semantic, receipt)
    return receipt_view(receipt)
