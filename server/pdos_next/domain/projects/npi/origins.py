"""Keep model authorship separate from the human who adopts a fixed candidate."""

from copy import deepcopy

from sqlalchemy import select, text

from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core.models import Receipt
from pdos_next.core.service import digest
from pdos_next.domain.projects.schemas import PlanApplyPayload

from .origin_models import PlanAdoption


def normalized(command):
    from pdos_next.domain.projects.service import semantic

    value = command.model_dump(mode="json")
    value["payload"] = semantic(PlanApplyPayload.model_validate(command.payload))
    return value


def content(command):
    value = deepcopy(command)
    value["payload"].pop("confirmation_token", None)
    value["payload"].get("draft", {}).pop("execution_recipient_id", None)
    return value


def candidate(s, ctx, project, command):
    from pdos_next.core.contracts import Command

    if ctx.agent_run_id or ctx.run_id or ctx.actor_id != ctx.requester_id:
        return None
    actual = normalized(command)
    rows = s.scalars(
        select(AgentEvent).where(
            AgentEvent.tenant_id == ctx.tenant_id,
            AgentEvent.body["type"].astext == "npi_plan_candidate",
            AgentEvent.body["command"]["command_id"].astext == str(command.command_id),
        )
    )
    for event in rows:
        run = s.get(AgentRun, event.run_id)
        if (
            run is not None
            and run.requester_id == project.owner_id == ctx.requester_id
            and run.project_id == project.id
            and run.product_id == project.product_id
            and run.category_id == ctx.category_id
            and run.reverted_at is None
            and run.state != "cancelled"
            and event.body["fingerprint"] == digest(event.body["command"])
            and content(actual)
            == content(normalized(Command.model_validate(event.body["command"])))
        ):
            return event, run, actual
    return None


def metadata(adoption, writer_id, confirmed_by):
    return {
        "origin": "ai_draft",
        "adoption_id": str(adoption.id),
        "writer_id": str(writer_id),
        "confirmed_by": str(confirmed_by),
    }


def finalize(s, ctx, plan, receipt):
    origin = getattr(plan, "candidate_origin", None)
    if origin is None:
        return None
    event, run, command = origin
    adoption = PlanAdoption(
        id=plan.candidate_adoption_id,
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=plan.product_id,
        project_id=plan.project_id,
        plan_id=plan.id,
        run_id=run.id,
        event_id=event.id,
        receipt_id=receipt.id,
        command=command,
    )
    s.add(adoption)
    s.flush([adoption])
    return adoption


def attach(s, ctx, row):
    batch = s.info.get("npi_activation_definitions")
    adoption = batch.get("adoption") if batch else None
    if (
        adoption is None
        or batch["transaction"] is not s.get_transaction()
        or batch["scope"]
        != (ctx.tenant_id, ctx.actor_id, ctx.requester_id, row.product_id)
        or adoption.project_id != row.project_id
    ):
        return
    run = s.get(AgentRun, adoption.run_id)
    row.prepared_by_run_id = run.id
    row.action_result = {
        **getattr(row, "action_result", {}),
        **metadata(adoption, run.writer_id, ctx.requester_id),
    }


def receipt_is_candidate(s, ctx, receipt):
    return bool(s.scalar(
        text("SELECT npi_candidate_receipt(:tenant,:receipt,:writer)"),
        {"tenant": ctx.tenant_id, "receipt": receipt.id,
         "writer": receipt.result.get("writer_id")},
    ))


def task_is_candidate(s, ctx, row, writer_id):
    receipt = s.get(Receipt, row.receipt_id)
    return bool(
        receipt and receipt.result.get("writer_id") == str(writer_id)
        and receipt_is_candidate(s, ctx, receipt)
    )
