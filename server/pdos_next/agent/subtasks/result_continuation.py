"""Bounded model views of durable reads. Handles never authorize source access."""

import json
import re
from uuid import UUID

from pydantic import Field

from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

HANDLE = re.compile(r"^result:([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}):([a-f0-9]{64})$")


class ResultReadInput(StrictModel):
    handle: str = Field(pattern=HANDLE.pattern)
    page: int = Field(default=1, strict=True, ge=1, le=1_000_000)


def serialized(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def handle_for(call_id, value):
    return f"result:{UUID(str(call_id))}:{digest(value)}"


def parse_handle(handle):
    match = HANDLE.fullmatch(handle) if isinstance(handle, str) else None
    if match is None:
        raise DomainError("VALIDATION_FAILED", "结果续读引用无效。")
    return UUID(match[1]), match[2]


def _chunks(text, cap):
    """Count the JSON-escaped fragment, including framing, before slicing.

    The fixed reserve covers IDs, counters and the next-page instruction. It is
    independent of fragment content (newlines/backslashes included).
    """
    budget = cap - 220
    if budget < 1:
        raise ValueError("Result envelope has no fragment budget")
    chunks, offset = [], 0
    while offset < len(text):
        low, high = 1, min(len(text) - offset, budget * 4)
        best = 0
        while low <= high:
            middle = (low + high) // 2
            fragment = serialized(text[offset:offset + middle])
            if estimate_tokens(fragment) <= budget:
                best, low = middle, middle + 1
            else:
                high = middle - 1
        if not best:
            raise ValueError("Result envelope cannot hold a JSON character")
        chunks.append(text[offset:offset + best])
        offset += best
    return chunks or [""]


def page_view(value, handle, page, cap=4_000):
    """Fragments reconstruct the exact JSON result; no summarizer/model is used."""
    text = serialized(value)
    chunks = _chunks(text, cap)
    if type(page) is not int or not 1 <= page <= len(chunks):
        raise DomainError("VALIDATION_FAILED", "结果页码超出可读取范围。")
    result = {
        "result_handle": handle,
        "truncated": True,
        "format": "json_fragment",
        "page": page,
        "total_pages": len(chunks),
        "total_characters": len(text),
        "total_estimated_tokens": estimate_tokens(text),
        "preview": chunks[page - 1],
        "read_more": {"tool": "result.read", "arguments": {"handle": handle, "page": page + 1}}
        if page < len(chunks) else None,
    }
    if isinstance(value, dict):
        for key in ("items", "rows", "results"):
            if isinstance(value.get(key), list):
                result["total_items"] = len(value[key])
                break
    if estimate_tokens(serialized(result)) > cap:
        raise DomainError(
            "CONTEXT_INCOMPLETE", "结果分页信封超过工具预算。",
            detail={"missing": [{"field": "tool_result", "reason": "result_envelope_budget"}]},
        )
    return result


def can_offload_skeleton(tool_name: str, value) -> bool:
    """Fail-closed check: only ordinary non-proof READ dicts may offload to a skeleton (D786①)."""
    from pdos_next.agent.session.context_cleanup import protected_result

    return isinstance(value, dict) and not protected_result(tool_name, value)


def _safe_scalar(val):
    if isinstance(val, (int, float, bool)) and not isinstance(val, bool):
        return val
    if isinstance(val, str):
        text = val.strip()
        return text[:64] + ("…" if len(text) > 64 else "") if text else None
    return None


def skeleton_summary(value, *, max_keys: int = 12, max_samples: int = 5) -> dict:
    """Deterministic structural outline of an ordinary oversized READ payload (zero LLM)."""
    if not isinstance(value, dict):
        return {"top_keys": []}
    top_keys = sorted(k for k in value if k != "execution_ref")[:max_keys]
    outline: dict = {"top_keys": top_keys}
    for field in ("items", "rows", "results"):
        seq = value.get(field)
        if isinstance(seq, list):
            outline["collection_field"] = field
            outline["total_items"] = len(seq)
            samples = []
            for row in seq[:max_samples]:
                if not isinstance(row, dict):
                    continue
                ref = {}
                for key in ("id", "key", "code", "title", "name", "status", "state"):
                    if key in row:
                        s = _safe_scalar(row[key])
                        if s is not None:
                            ref[key] = s
                if ref:
                    samples.append(ref)
            if samples:
                outline["sample_refs"] = samples
            break
    for meta in ("next_cursor", "has_more", "total", "count", "as_of"):
        if meta in value and isinstance(value[meta], (str, int, bool, type(None))):
            outline[meta] = value[meta]
    return outline


def skeleton_view(value, handle: str, *, cap: int = 4_000) -> dict:
    """D786①: Compact structured skeleton + ``result.read`` handle for oversized ordinary READs."""
    text = serialized(value)
    chunks = _chunks(text, cap)
    raw = (
        {k: v for k, v in value.items() if k != "execution_ref"}
        if isinstance(value, dict)
        else {}
    )
    skeleton = skeleton_summary(raw)
    result = {
        "result_handle": handle,
        "truncated": True,
        "offloaded": True,
        "format": "structured_skeleton",
        "page": 0,
        "total_pages": len(chunks),
        "total_characters": len(text),
        "total_estimated_tokens": estimate_tokens(text),
        "skeleton": skeleton,
        "read_more": {"tool": "result.read", "arguments": {"handle": handle, "page": 1}},
    }
    if "total_items" in skeleton:
        result["total_items"] = skeleton["total_items"]
    while estimate_tokens(serialized(result)) > min(cap, 450) and skeleton.get("sample_refs"):
        skeleton["sample_refs"].pop()
        if not skeleton["sample_refs"]:
            skeleton.pop("sample_refs", None)
    return result


def durable_read(store, scope, handle, registry):
    """Locate provenance only. The host must still execute the original read guard."""
    from pdos_next.agent.kernel.bindings import ReadSource
    from pdos_next.agent.session.models import AgentToolCall
    from pdos_next.agent.session.read_execution import ReadBinding

    call_id, fingerprint = parse_handle(handle)
    with store.transaction(scope) as (session, _):
        call = session.get(AgentToolCall, call_id)
        if (
            call is None or call.tenant_id != scope.tenant_id or call.run_id != scope.run_id
            or call.state != "completed" or call.error_code is not None
            or call.receipt_id is not None or not isinstance(call.result, dict)
            or call.tool in {"model", "result.read"} or digest(call.result) != fingerprint
        ):
            raise DomainError("FORBIDDEN_SCOPE", "结果续读引用不属于当前运行的可信读取。")
        try:
            binding = ReadBinding.model_validate(call.execution_binding)
        except ValueError:
            raise DomainError("FORBIDDEN_SCOPE", "结果续读缺少可信读取来源。") from None
        if (
            binding.isolation != scope.isolation or binding.tool != call.tool
            or binding.run_id != scope.run_id or binding.call_key != call.call_key
        ):
            raise DomainError("FORBIDDEN_SCOPE", "结果续读不能跨运行或隔离边界。")
        model = session.get(AgentToolCall, binding.model_call_id)
        calls = model.result.get("calls") if model and isinstance(model.result, dict) else None
        if not isinstance(calls, list) or binding.response_index >= len(calls):
            raise DomainError("SOURCE_UNAVAILABLE", "原读取的模型来源不完整。")
        request = calls[binding.response_index]
        if not isinstance(request, dict) or request.get("name") != call.tool:
            raise DomainError("SOURCE_UNAVAILABLE", "原读取的模型来源不一致。")
        arguments = request.get("arguments")
        loaded_skills = {}
        if registry.get(call.tool).requires_loaded_skill and model is not None:
            from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
            from pdos_next.agent.session.model_binding import ModelBinding

            model_binding = ModelBinding.model_validate(model.execution_binding)
            catalog = SkillCatalog()
            for skill_binding in model_binding.loaded_skills:
                skill = catalog.configuration(skill_binding.key)
                if (
                    skill is not None
                    and skill.version == skill_binding.version
                    and skill.digest == skill_binding.digest
                ):
                    loaded_skills[skill.key] = skill
        registry.authorize(scope, call.tool, arguments, loaded_skills, lambda *_: True)
        return registry.get(call.tool), arguments, call.call_key, ReadSource(
            model_call_id=binding.model_call_id, response_index=binding.response_index,
        ), fingerprint


def verify_historical_page(session, run, call, request, previous, *, parent_ids):
    """Prove a history page derives from a main read checked in the same batch.

    The caller still revalidates that original read through its registered local
    history reader. This function never repeats network/model work or grants an
    old Run new execution authority.
    """
    from pdos_next.agent.domain_bindings.tools import default_registry
    from pdos_next.agent.session.models import AgentToolCall
    from pdos_next.agent.session.read_execution import ReadBinding

    data = ResultReadInput.model_validate(request["arguments"])
    identity, fingerprint = parse_handle(data.handle)
    parent = session.get(AgentToolCall, identity)
    if (
        identity not in parent_ids or parent is None or parent.run_id != run.id
        or parent.state != "completed" or parent.error_code is not None
        or parent.receipt_id is not None or parent.tool in {"model", "result.read"}
        or digest(parent.result) != fingerprint or request.get("name") != "result.read"
    ):
        raise DomainError("FORBIDDEN_SCOPE", "历史续读的原结果已不可核对。")
    origin = ReadBinding.model_validate(parent.execution_binding)
    derived = ReadBinding.model_validate(call.execution_binding)
    if any(getattr(origin, key) != getattr(derived, key) for key in (
        "tenant_id", "category_id", "product_id", "proposal_id", "run_id", "session_id",
        "requester_id", "writer_id", "isolation", "cancel_epoch", "private_context",
        "data_categories", "customer_identities",
    )) or origin.isolation != "main" or derived.tool != "result.read":
        raise DomainError("FORBIDDEN_SCOPE", "历史续读不能跨运行、来源或隔离边界。")
    value = {**parent.result, "execution_ref": {
        "call_id": str(parent.id), "read_kind": origin.read_kind,
    }}
    spec = default_registry().get(parent.tool)
    expected = page_view(value, data.handle, data.page, min(spec.max_result_tokens, 4_000) - 64)
    if digest(expected) != digest(previous):
        raise DomainError("FORBIDDEN_SCOPE", "历史续读正文与原结果不一致。")
