"""The scheduled executor confirms the lab and calibration for one accepted request."""

from types import SimpleNamespace
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, field_validator
from sqlalchemy import select

from pdos_next.core.clock import now
from pdos_next.core.contracts import Command, StrictModel
from pdos_next.core.models import Product, Receipt, RequestKey
from pdos_next.core.service import (
    append_receipt,
    digest,
    receipt_view,
    remember_key,
    require_access,
)
from pdos_next.domain.builds.operational_facts.schemas import DecisionProof
from pdos_next.domain.builds.professional_authority.schemas import DefinitionReference
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.projects.planning.engine.calendar import frozen_timezone
from pdos_next.domain.verification.handoff import service as handoff
from pdos_next.domain.verification.launch import service as launch
from pdos_next.domain.verification.preparation import service as front
from pdos_next.errors import DomainError
from pdos_next.schemas.resource_readiness.contracts import ExecutionWindow
from pdos_next.schemas.verification.contracts import Coverage

from . import service
from .schemas import TestResourceFactInput

OPERATION = "test.resources.confirm"
ISSUER = "pdos-named-test-executor"


class Confirmation(StrictModel):
    request_id: UUID
    expected_request_revision: int = Field(strict=True, ge=1)
    run_id: UUID
    coverage: tuple[Coverage, ...] | None = Field(
        default=None, min_length=1, exclude_if=lambda value: value is None
    )
    window: ExecutionWindow
    equipment_tag: str = Field(min_length=1, max_length=100)
    equipment: DefinitionReference
    calibration: DefinitionReference
    environment: str = Field(min_length=1, max_length=2000)
    conditions: str = Field(min_length=1, max_length=2000)
    decision: Literal["已核对设备验收、校准及维护，本人与设备在此时段可用"]
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=8, max_length=160)

    @field_validator("equipment_tag", "environment", "conditions", "reason")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请填写本次资源确认的实际依据")
        return value.strip()


def issuer(tenant_id, product_id, project_id):
    return service.IssuerContext(
        ISSUER, "1", tenant_id, product_id, project_id, "real", 1, verify_decision, service._TOKEN
    )


def verify_decision(s, ctx, binding, resource, decision, at):
    record = s.get(Receipt, decision.named_decision_id)
    if (
        record is None
        or record.operation != OPERATION
        or record.tenant_id != ctx.tenant_id
        or record.category_id != ctx.category_id
        or record.actor_id != record.requester_id
        or decision.actor_id != record.actor_id
        or record.result.get("binding_sha256") != digest(binding)
        or resource.id not in {UUID(v) for v in record.result["resources"]}
        or record.run_id is not None
        or record.agent_run_id is not None
    ):
        return None
    return DecisionProof(
        current=True,
        facts_revision=digest([record.id, record.intent_digest, resource.id, decision.kind]),
        valid_until=decision.valid_until,
    )


def _resources(binding, equipment_id, receipt_id, at):
    calendar = {
        "calendar_id": "named-window",
        "version": "1",
        "timezone": "UTC",
        "timezone_rules_sha256": frozen_timezone("UTC")[1],
        "weekly": [
            {"weekday": day, "intervals": [{"start_minute": 0, "end_minute": 1440}]}
            for day in range(7)
        ],
    }
    result = []
    for identity, kind, checks in (
        (equipment_id, "equipment", ("calibration", "acceptance")),
        (binding.executor_id, "person", ("qualification",)),
    ):
        result.append(
            {
                "resource": {"id": identity, "kind": kind, "revision": 1},
                "purposes": [binding.purpose],
                "operation_ids": ["test.run.start"],
                "lifecycle": "active",
                "capacity": "1",
                "maintenance": [],
                "calendar": calendar,
                "calendar_sources": [binding.equipment],
                "external_occupancies_complete": True,
                "sources": [binding.equipment, binding.calibration],
                "facts": [
                    {
                        "kind": check,
                        "status": "accepted",
                        "actor_id": binding.executor_id,
                        "operation_id": "test.run.start",
                        "purpose": binding.purpose,
                        "named_decision_id": receipt_id,
                        "valid_from": at,
                        "valid_until": binding.window.finish,
                        "sources": [binding.calibration],
                    }
                    for check in checks
                ],
            }
        )
    return result


def confirm(s, ctx, pid, data):
    human(s, ctx)
    if ctx.agent_call_id:
        raise DomainError("NAMED_DECISION_REQUIRED", "只有本次执行人可以确认测试资源。", 403)
    require_access(s, ctx, pid, write=True, lock=True)
    product = s.scalar(
        select(Product)
        .where(Product.tenant_id == ctx.tenant_id, Product.id == pid)
        .with_for_update()
    )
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
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号已用于其他确认。")
        return receipt_view(s.get(Receipt, prior.receipt_id))
    _, row = front._current(s, ctx, pid, data.request_id, lock=True)
    if row is None or row.revision != data.expected_request_revision:
        raise DomainError("VERSION_CONFLICT", "测试请求已变化。")
    request = front._snapshot(row)
    at = now()
    if (
        request.status not in {"accepted", "scheduled", "executing", "reported"}
        or data.window.start < at
    ):
        raise DomainError("INVALID_STATE", "须在有效窗口内为已接收的测试安排资源。")
    auth = front._assess(s, ctx, pid, row.project_id, "test.run.start", request.purpose, write=True)
    if not (auth.get("authorized") and auth.get("qualified") and auth.get("synthetic") is False):
        raise DomainError("QUALIFICATION_REQUIRED", "须由有本项目实际开测资格的执行人确认。", 403)
    coverage = data.coverage if data.coverage is not None else launch.accepted_coverage(request)
    launch._full_coverage(request, coverage)
    methods = {}
    for pair in coverage:
        _, method = handoff._method_pointer(s, ctx, pid, request.id, pair.sample_id, pair.item_id)
        if method is None:
            raise DomainError("ACTUAL_METHOD_UNKNOWN", "先固定已收样件的测试方法。")
        methods[pair.sample_id, pair.item_id] = method
    binding = launch._binding(
        row,
        request,
        data.run_id,
        SimpleNamespace(
            environment=data.environment,
            conditions=data.conditions,
            executor_id=ctx.actor_id,
            window=data.window,
            equipment=data.equipment,
            calibration=data.calibration,
        ),
        methods,
        coverage,
    )
    equipment_id = uuid5(ctx.tenant_id, "lab-equipment/" + data.equipment_tag.strip().casefold())
    receipt_id = uuid4()
    entries = _resources(binding, equipment_id, receipt_id, at)
    fact = TestResourceFactInput(
        binding=binding,
        external_id=str(binding.run_id),
        valid_from=at,
        valid_until=binding.window.finish,
        resources=entries,
        required_uses=[{"resource": entry["resource"], "units": "1"} for entry in entries],
        requirements_sources=[data.equipment],
        sources=[data.equipment, data.calibration],
        reason=data.reason,
    )
    view = service.trusted_import(s, ctx, pid, issuer(ctx.tenant_id, pid, row.project_id), fact)
    command = Command(
        command_id=uuid4(),
        idempotency_key=data.idempotency_key,
        operation=OPERATION,
        category_id=ctx.category_id,
        product_id=pid,
        expected_revision=product.revision,
        payload={},
    )
    subject = SimpleNamespace(
        id=UUID(view["id"]),
        revision=view["revision"],
        status=view["state"],
        prepared_receipt_id=receipt_id,
        action_result={
            "tier": "T1",
            "reason": data.reason,
            "equipment_tag": data.equipment_tag,
            "decision": data.decision,
            "binding_sha256": digest(binding.model_dump(mode="json")),
            "resources": [str(equipment_id), str(ctx.actor_id)],
        },
    )
    receipt = append_receipt(
        s, ctx, command, "test_resource_fact", subject, semantic, semantic, view["visibility"]
    )
    remember_key(s, ctx, data.idempotency_key, semantic, receipt)
    return receipt_view(receipt)
