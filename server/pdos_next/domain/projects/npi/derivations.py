"""Derive only the exact cancellations named by the registered merge tool call."""

from contextlib import contextmanager
from uuid import UUID, uuid5

from pdos_next.core.service import command_digest
from pdos_next.errors import DomainError

from .derivation_models import WorkDerivation

KEY = "npi_merge_derivation"


def receipt_id(parent_command_id, task_id):
    return uuid5(parent_command_id, "merge-receipt:" + str(task_id))


def result(command, rows):
    return [{"id": str(receipt_id(command.command_id, row.task_id)),
             "operation": "work.task.revise", "task_id": str(row.task_id)}
            for row in sorted(rows, key=lambda value: str(value.task_id))]


@contextmanager
def child(s, ctx, parent, target, source, command):
    from pdos_next.agent.session.models import AgentToolCall

    call = s.get(AgentToolCall, ctx.agent_call_id)
    if (
        call is None or call.run_id != ctx.agent_run_id or call.tool != parent.operation
        or call.state != "started"
        or call.execution_binding.get("command_digest") != command_digest(parent)
        or target.operation != "work.task.revise" or parent.payload.get("action") != "merge"
        or not any(str(ref["id"]) == str(source.task_id) and ref["revision"] == source.revision
                   for ref in parent.payload["merge_from"])
    ):
        raise DomainError("FORBIDDEN_SCOPE", "派生取消须来自当前注册合并的精确来源。", 403)
    saved = s.info.get(KEY)
    proof = {
        "transaction": s.get_transaction(),
        "scope": (ctx.tenant_id, ctx.actor_id, ctx.requester_id, ctx.agent_run_id,
                  ctx.agent_call_id, target.product_id),
        "digest": command_digest(command),
        "receipt_id": receipt_id(parent.command_id, source.task_id),
        "parent_receipt_id": target.receipt_id,
        "project_id": target.project_id,
    }
    s.info[KEY] = proof
    try:
        yield proof
    finally:
        if saved is None:
            s.info.pop(KEY, None)
        else:
            s.info[KEY] = saved


def permitted(s, ctx, operation, actual_digest):
    proof = getattr(s, "info", {}).get(KEY)
    return bool(
        operation == "work.task.revise" and proof
        and proof["transaction"] is s.get_transaction()
        and proof["scope"][:5] == (ctx.tenant_id, ctx.actor_id, ctx.requester_id,
                                  ctx.agent_run_id, ctx.agent_call_id)
        and proof["digest"] == actual_digest
    )


def prepared_receipt(s, ctx, command):
    if not ctx.agent_run_id or not permitted(s, ctx, command.operation, command_digest(command)):
        return None
    return s.info[KEY]["receipt_id"]


def record(s, ctx, proof, receipt):
    if receipt["id"] != str(proof["receipt_id"]):
        raise DomainError("INTEGRITY_MISMATCH", "派生取消回执与注册合并不一致。")
    s.add(WorkDerivation(
        tenant_id=ctx.tenant_id, category_id=ctx.category_id,
        product_id=proof["scope"][-1], project_id=proof["project_id"],
        run_id=ctx.agent_run_id, call_id=ctx.agent_call_id,
        parent_receipt_id=proof["parent_receipt_id"], receipt_id=UUID(receipt["id"]),
    ))
