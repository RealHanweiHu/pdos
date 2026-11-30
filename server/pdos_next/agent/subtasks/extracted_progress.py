"""Project a progress candidate from one settled extraction and the observed object version."""

import re
from uuid import UUID

from sqlalchemy import select

from pdos_next.agent.domain_bindings.deterministic_proofs import _historical_read
from pdos_next.agent.domain_bindings.execution import scope_for_run
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.domain.categories.preproject.schemas import ExtractionRowRef
from pdos_next.errors import DomainError

from .extracted_claim import settled_row

SUPPLY = "supply.commitment.record"
WAIT = "work.external_wait.record"
START = "work.task.start"
SUBMIT = "work.task.submit"
KINDS = {SUPPLY: "supplier_commitment", WAIT: "external_wait", START: "task_progress",
         SUBMIT: "task_progress"}
READS = {SUPPLY: "supply.commitment.read", WAIT: "work.external_wait.read",
         START: "work.task.read", SUBMIT: "work.task.read"}
# Only business decisions absent from the extraction contract can be supplied.
PROMISE = {"quantity", "unit", "promised_at", "original_timezone"}
SUPPLY_KEYS = {
    "create": PROMISE | {"build_id", "supplier_ref"}, "revise": PROMISE,
    "close": set(), "reopen": set(),
}
WAIT_KEYS = {
    "create": {"target", "closure_condition", "blocking", "next_check_at", "original_timezone"},
    "details": {"title", "closure_condition", "blocking", "next_check_at", "original_timezone"},
    "initiate": {"at", "original_timezone"}, "delivery": {"status", "at", "original_timezone"},
    "commitment": {"promised_at", "original_timezone"},
    "reply": {"status", "at", "original_timezone"},
    "close": set(), "reopen": set(), "transfer_request": {"to_id"},
    "transfer_accept": {"request_id"}, "transfer_cancel": {"request_id"},
}


def invalid(message):
    raise DomainError("VALIDATION_FAILED", message, 422,
                      detail={"reason_key": "intake_projection_invalid"})


def _matches(result, operation, args):
    target = args.get("target_id")
    if operation != SUPPLY:
        key = "wait_id" if operation == WAIT else "task_id"
        return [item for item in result["items"] if item[key] == target]

    found = []
    for block in result["builds"]:
        if args["action"] == "create":
            build = block["build"]
            if args.get("build_id", build["id"]) == build["id"] and any(
                line["material_id"] == target for line in block["lines"]
            ):
                if result.get("has_more_builds") and "build_id" not in args:
                    invalid("物料读取范围不完整，请指定已读取的 build_id。")
                found.append(build)
        else:
            found.extend(c for c in block["commitments"] if c["commitment_id"] == target)
    return found


def _observed_target(session, run, operation, args, before):
    """Never silently rebase onto a newer business revision while preparing a candidate."""
    from pdos_next.agent.domain_bindings.primitive_facades import (
        FACADE_TARGETS,
        facade_tools_for,
        resolve_call_target,
    )

    if operation == WAIT and args["action"] == "create":
        if "target_id" in args:
            invalid("新建等待不传 target_id。")
        return {}
    if not isinstance(args.get("target_id"), str):
        invalid("target_id 须取本次读取的目标编号。")
    expected_read = READS[operation]
    allowed_tools = (expected_read, *facade_tools_for((expected_read,)))
    calls = session.scalars(select(AgentToolCall).where(
        AgentToolCall.run_id == run.id, AgentToolCall.tenant_id == run.tenant_id,
        AgentToolCall.tool.in_(allowed_tools), AgentToolCall.state == "completed",
        AgentToolCall.error_code.is_(None), AgentToolCall.created_at <= before,
    ).order_by(AgentToolCall.created_at.desc(), AgentToolCall.id.desc()))
    for call in calls:
        if call.tool in FACADE_TARGETS:
            try:
                canon_tool, _ = resolve_call_target(session, call)
            except DomainError:
                continue
            if canon_tool != expected_read:
                continue
        result = call.result or {}
        if (result.get("project_id") != str(run.project_id)
                or result.get("product_id") != str(run.product_id)):
            continue
        matches = _matches(result, operation, args)
        if len(matches) > 1:
            invalid("该物料对应多个 Build，请指定已读取的 build_id。")
        if matches:
            _, _, binding, _ = _historical_read(
                session, scope_for_run(run), call.id, "ordinary/v1",
                deny=lambda _: invalid("目标读取凭据已失效，请重新读取。"),
            )
            if binding.isolation != "main":
                invalid("目标须来自本次主图读取。")
            target = matches[0]
            if operation == WAIT and args["action"] == "details":
                # The read projection omits the business calendar. A details command
                # replaces it, so copy it from the exact observed immutable version.
                from pdos_next.domain.projects.external_wait.models import ExternalWaitVersion

                version = session.get(ExternalWaitVersion, UUID(target["version_id"]))
                if (version is None or version.wait_id != UUID(args["target_id"])
                        or version.revision != target["revision"]
                        or version.tenant_id != run.tenant_id
                        or version.project_id != run.project_id
                        or version.product_id != run.product_id):
                    invalid("等待的已读版本无法核对。")
                return {**target, "calendar": version.body.get("calendar")}
            return target
    invalid("本次运行未读到该目标，请核对对象编号及分页读取范围。")


def _decisions(operation, args):
    if operation in (START, SUBMIT):
        keys = {"actual_at", "original_timezone"}
        if operation == SUBMIT:
            keys.add("outcomes")
    else:
        actions = SUPPLY_KEYS if operation == SUPPLY else WAIT_KEYS
        action = args.get("action")
        if not isinstance(action, str) or action not in actions:
            invalid("请指定当前命令已登记的 action。")
        keys = actions[action] | {"action"}
    if args.keys() - keys - {"target_id", "extraction_ref"}:
        invalid("引用写法只接受目标和当前动作的决策键。")
    return {key: args[key] for key in keys if key in args}


def _payload(operation, project_id, args, decisions, row, target):
    fields, quote = row["fields"], row["quote"]
    source = {"id": row["artifact_id"], "revision": row["revision"], "position": row["locator"]}
    payload = {"sources": [source], "reason": fields["statement"]}
    if operation != SUPPLY:
        payload["project_id"] = str(project_id)
    if operation in (START, SUBMIT):
        if operation == SUBMIT:
            outcomes = decisions.pop("outcomes", None)
            if not isinstance(outcomes, dict) or not outcomes:
                invalid("提交须逐项指定 outcomes 的成果键与 present、partial 或 missing 状态。")
            payload["results"] = [
                {"key": key, "status": status, "text": quote, "sources": [source]}
                for key, status in outcomes.items()
            ]
        return {**payload, **decisions, "task": {"id": args["target_id"],
                                                  "revision": target["revision"]}}

    record = decisions.copy()
    action = record["action"]
    if operation == SUPPLY:
        if action == "create":
            record.update(build_id=target["id"], expected_build_revision=target["revision"],
                          material_id=args["target_id"])
            if "supplier_ref" not in record and fields.get("speaker"):
                record["supplier_ref"] = fields["speaker"]
        else:
            payload["commitment"] = {"id": args["target_id"], "revision": target["revision"]}
        if action in {"create", "revise"}:
            record["text"] = quote
            # A single literal amount with its unit is losslessly projectable.
            # Ranges, split deliveries and "unchanged" need a routing decision.
            amount = re.fullmatch(
                r"([0-9]+(?:\.[0-9]+)?)\s*([^\W\d_]+)", (fields.get("quantity_text") or "").strip()
            )
            if amount:
                if (("quantity" in record and str(record["quantity"]) != amount[1])
                        or ("unit" in record and record["unit"] != amount[2])):
                    invalid("单一数量与单位已由抽取行确定，省略 quantity 和 unit。")
                record.update(quantity=amount[1], unit=amount[2])
            # revise replaces the snapshot. Omitted values retain the observed promise.
            for key in ("promised_at", "quantity", "unit"):
                record.setdefault(key, target.get(key))
    else:
        if action != "create":
            payload["wait"] = {"id": args["target_id"], "revision": target["revision"]}
        if action in {"create", "details"}:
            record.setdefault("title", target.get("title") or fields["statement"][:200])
            record.setdefault("next_check_at", target.get("next_check_at"))
            if action == "create":
                record["request_content"] = quote
            else:
                record.setdefault("blocking", target["blocking"])
                record.setdefault("original_timezone", target["original_timezone"])
                record["calendar"] = target["calendar"]
        elif action in {"delivery", "initiate", "reply", "commitment"}:
            record["text"] = quote
            record.setdefault("promised_at" if action == "commitment" else "at", None)
    if action == "close":
        record["result"] = quote
    return {**payload, "record": record}


def project_progress(session, run, operation, args, model_call_id: UUID):
    if operation not in KINDS:
        invalid("此操作不支持进展抽取引用。")
    decisions = _decisions(operation, args)
    ref = args["extraction_ref"]
    if not isinstance(ref, dict) or type(ref.get("row_index")) is not int:
        invalid("extraction_ref 须含 call_id 和从零开始的整数 row_index。")
    ref = tool_arguments(ExtractionRowRef, ref)
    call, row = settled_row(session, run, ref.call_id, ref.row_index)
    model = session.get(AgentToolCall, model_call_id)
    if (call.created_at > model.created_at
            or call.result.get("project_id") != str(run.project_id)
            or call.result.get("row_schema") != {"kind": "progress_fact", "version": "1"}
            or (row.get("fields") or {}).get("kind") != KINDS[operation]):
        invalid("引用须是本次项目已抽取的同类 progress_fact 行。")
    if not any(str(pin.get("artifact_id")) == row.get("artifact_id")
               and pin.get("expected_revision") == row.get("revision") for pin in run.read_sources):
        invalid("行的原件版本不在本次运行的绑定范围。")
    target = _observed_target(session, run, operation, args, model.created_at)
    return _payload(operation, run.project_id, args, decisions, row, target), {
        **row, "call_id": str(call.id), "row_index": ref.row_index,
    }


def _without_titles(value):
    # Field names and descriptions already identify the arguments. Repeated Pydantic
    # titles add no validation information to these large dual-shape tool definitions.
    if isinstance(value, list):
        return [_without_titles(item) for item in value]
    if isinstance(value, dict):
        return {key: _without_titles(item) for key, item in value.items()
                if key != "title" or not isinstance(item, str)}
    return value


def tool_schema(operation, full):
    """One static native tool definition, preserving the ordinary command shape."""
    if operation not in KINDS:
        return full
    full = _without_titles(full)
    hints = {
        SUPPLY: "target_id：revise 取 commitment_id，create 取 material_id，跨 Build 加 build_id。"
                "给时区及变更的 promised_at。修订省略沿用原值，未知给 null。单一数量单位取抽取行，"
                "speaker 不是供方名时给 supplier_ref。",
        WAIT: "create 给 target、closure_condition、blocking、original_timezone；已有等待给 "
              "target_id=wait_id。commitment 给 promised_at，initiate/delivery/reply 给 at、"
              "时区，delivery/reply 另给 status。送达未知不用 effective。",
        START: "本人受派、actual；target_id 取 task_id。",
        SUBMIT: "本人受派、actual；target_id 取 task_id，outcomes 按有依据的成果键给状态。",
    }
    ref = {"type": "object", "additionalProperties": False, "required": ["call_id", "row_index"],
           "properties": {"call_id": {"type": "string", "format": "uuid"},
                          "row_index": {"type": "integer", "minimum": 0}},
           "description": "progress_intake 本人确认候选。" + hints[operation]}
    props = {"extraction_ref": ref, "target_id": {"type": "string", "format": "uuid"}}
    keys = {SUPPLY: SUPPLY_KEYS, WAIT: WAIT_KEYS}.get(operation, {})
    if keys:
        props["action"] = {"enum": list(keys)}
    decisions = set.union(*keys.values()) if keys else {"actual_at", "original_timezone"}
    for key in sorted(decisions):
        if key == "blocking":
            props[key] = {"type": "boolean"}
        elif key == "quantity":
            props[key] = {"type": ["integer", "string", "null"]}
        elif key.endswith("_at") or key == "unit":
            props[key] = {"type": ["string", "null"]}
        else:
            props[key] = {"type": "string"}
    if operation == SUBMIT:
        props["outcomes"] = {"type": "object", "additionalProperties": {
            "enum": ["present", "partial", "missing"]}}
    required = ["extraction_ref", "action"] if keys else [
        "extraction_ref", "target_id", "actual_at", "original_timezone",
    ]
    if operation == SUBMIT:
        required.append("outcomes")
    if operation == SUPPLY:
        required.append("target_id")
    # Keep $refs at the root. Callers of the domain API still validate the full DTO alone.
    return {
        **full, "properties": {**props, **full["properties"]}, "required": [],
        "if": {"required": ["extraction_ref"]},
        "then": {"required": required, "propertyNames": {"enum": list(props)}},
        "else": {"required": full.get("required", []),
                 "propertyNames": {"enum": list(full["properties"])}},
    }
