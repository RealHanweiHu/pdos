"""Server-side projection of research.fanout ledger rows into category.knowledge.add (P217).

Mirrors P208 (extracted_progress.py): when the model supplies ``research_ref``,
the server verifies the settled ``research.fanout`` tool call and registered
``PublicWebSnapshot`` rows inside the same Run and category, then assembles the
full ``KnowledgeAdd`` payload with verbatim quotes and verified snapshot references.
Full handwritten ``category.knowledge.add`` payloads remain untouched.
"""

from decimal import Decimal, InvalidOperation
from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from pdos_next.agent.domain_bindings.deterministic_proofs import _historical_read
from pdos_next.agent.domain_bindings.execution import scope_for_run
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentToolCall, PublicWebSnapshot
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

OPERATION = "category.knowledge.add"
SUPPORTED_KINDS = ("competitor", "voice", "regulation")
_NATURES = ("measured", "claimed", "inferred", "unknown")
_REQ_KINDS = ("statutory", "customer_channel", "voluntary_reference")

_SHORT_KEYS = frozenset(
    {
        "research_ref",
        "kind",
        "brand",
        "model",
        "nature",
        "regions",
        "observation",
        "comparison",
        "prices",
        "label",
        "source_platform",
        "instrument",
        "region",
        "applicability",
        "requirement_kind",
        "supersedes",
    }
)


class ResearchKnowledgeRef(StrictModel):
    job_id: UUID
    row_ids: list[UUID] = Field(default_factory=list, max_length=25)


def _invalid(message: str, **detail):
    raise DomainError(
        "VALIDATION_FAILED",
        message,
        422,
        detail={"reason_key": "research_projection_invalid", **detail},
    )


def _settled_fanout(session, run, job_id: UUID, model_call_id: UUID | None):
    model = session.get(AgentToolCall, model_call_id) if model_call_id else None
    query = (
        select(AgentToolCall)
        .where(
            AgentToolCall.tenant_id == run.tenant_id,
            AgentToolCall.run_id == run.id,
            AgentToolCall.tool == "research.fanout",
            AgentToolCall.state == "completed",
            AgentToolCall.error_code.is_(None),
        )
        .order_by(AgentToolCall.created_at.desc(), AgentToolCall.id.desc())
    )
    if model is not None:
        query = query.where(AgentToolCall.created_at <= model.created_at)
    for call in session.scalars(query):
        result = call.result if isinstance(call.result, dict) else {}
        if result.get("job_id") != str(job_id):
            continue
        _, _, binding, _ = _historical_read(
            session,
            scope_for_run(run),
            call.id,
            "ordinary/v1",
            deny=lambda _: _invalid("研究作业读取凭据已失效，请重新核对。"),
        )
        if binding.isolation != "main":
            _invalid("研究作业须来自本次主图调用。")
        return call, result
    _invalid("本次运行未找到该已结算的 research.fanout 作业。", job_id=str(job_id))


def _select_rows(ledger: list[dict], ref: ResearchKnowledgeRef, args: dict) -> list[dict]:
    if not isinstance(ledger, list) or not ledger:
        _invalid("该研究作业没有已核对台账行。")
    by_id = {
        str(row["row_id"]): row
        for row in ledger
        if isinstance(row, dict) and isinstance(row.get("row_id"), str)
    }
    if ref.row_ids:
        selected = []
        missing = []
        for rid in ref.row_ids:
            key = str(rid)
            row = by_id.get(key)
            if row is None:
                missing.append(key)
            elif row not in selected:
                selected.append(row)
        if missing:
            _invalid("部分 row_ids 不在该研究作业的已核对台账中。", missing_row_ids=missing)
        return selected

    brand_filter = (args.get("brand") or "").strip().casefold()
    model_filter = (args.get("model") or "").strip().casefold()
    selected = []
    for row in ledger:
        if not isinstance(row, dict) or row.get("status") not in {"ok", "partial"}:
            continue
        if brand_filter and (row.get("brand") or "").strip().casefold() != brand_filter:
            continue
        if model_filter and (row.get("model") or "").strip().casefold() != model_filter:
            continue
        selected.append(row)
    if not selected:
        _invalid("该研究作业中没有匹配条件的可用台账行，请显式指定 row_ids。")
    return selected


def _registered_snapshots(session, run, rows: list[dict]) -> dict[str, PublicWebSnapshot]:
    snapshot_ids = []
    for row in rows:
        sid = row.get("snapshot_id")
        if isinstance(sid, str) and sid not in snapshot_ids:
            snapshot_ids.append(sid)
    if not snapshot_ids:
        _invalid("选中台账行缺少 snapshot_id。")
    parsed = [UUID(sid) for sid in snapshot_ids]
    found = {
        str(snap.id): snap
        for snap in session.scalars(
            select(PublicWebSnapshot).where(
                PublicWebSnapshot.tenant_id == run.tenant_id,
                PublicWebSnapshot.category_id == run.category_id,
                PublicWebSnapshot.id.in_(parsed),
                PublicWebSnapshot.visibility == "category",
            )
        )
    }
    missing = [sid for sid in snapshot_ids if sid not in found]
    if missing:
        _invalid(
            "引用的公开网页快照尚未登记到当前品类，请先调用 research.snapshot.register。",
            unregistered_snapshot_ids=missing,
        )
    return found


def _snapshot_ref(row: dict, snapshots: dict[str, PublicWebSnapshot]) -> dict:
    snap = snapshots[str(row["snapshot_id"])]
    quote = str(row.get("quote") or "").strip()
    if not quote:
        _invalid("台账行缺少原文片段 quote。")
    return {
        "type": "snapshot",
        "id": str(snap.id),
        "version": 1,
        "quote": quote[:500],
    }


def _dedupe_refs(refs: list[dict]) -> list[dict]:
    seen, out = set(), []
    for ref in refs:
        key = (ref["type"], ref["id"], ref["version"], ref.get("quote"))
        if key not in seen:
            seen.add(key)
            out.append(ref)
    return out


def _coerce_metric_value(raw):
    if raw is None or isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return str(raw)
    if isinstance(raw, str):
        stripped = raw.strip()
        try:
            Decimal(stripped)
            return stripped
        except InvalidOperation:
            return stripped
    return str(raw)


def _project_competitor(args: dict, rows: list[dict], snapshots: dict[str, PublicWebSnapshot]):
    brands = {
        str(row["brand"]).strip()
        for row in rows
        if isinstance(row.get("brand"), str) and row["brand"].strip()
    }
    models = {
        str(row["model"]).strip()
        for row in rows
        if isinstance(row.get("model"), str) and row["model"].strip()
    }
    brand = (args.get("brand") or "").strip() if isinstance(args.get("brand"), str) else ""
    model = (args.get("model") or "").strip() if isinstance(args.get("model"), str) else ""
    if not brand:
        if len(brands) != 1:
            _invalid("所选台账行未唯一确定 brand，请在参数中显式指定或拆分 row_ids。")
        brand = next(iter(brands))
    elif brands and any(b.casefold() != brand.casefold() for b in brands):
        _invalid("指定的 brand 与选中台账行的品牌不一致。")
    if not model:
        if len(models) != 1:
            _invalid("所选台账行未唯一确定 model，请在参数中显式指定或拆分 row_ids。")
        model = next(iter(models))
    elif models and any(m.casefold() != model.casefold() for m in models):
        _invalid("指定的 model 与选中台账行的型号不一致。")

    nature = args.get("nature") or "claimed"
    if nature not in _NATURES:
        _invalid("nature 须为 measured、claimed、inferred 或 unknown。")

    metrics = []
    notes = []
    source_refs = []
    for row in rows:
        ref = _snapshot_ref(row, snapshots)
        source_refs.append(ref)
        if row.get("parameter_id") and row.get("parameter_version"):
            metric = {
                "parameter_id": str(row["parameter_id"]),
                "parameter_version": int(row["parameter_version"]),
                "value": _coerce_metric_value(row.get("value")),
                "unit": row.get("unit"),
                "condition_note": row.get("condition"),
                "nature": nature,
                "source_ref": ref,
            }
            metrics.append(metric)
        else:
            key = row.get("free_key") or "observation"
            val = row.get("value")
            unit = f" {row['unit']}" if row.get("unit") else ""
            cond = f" ({row['condition']})" if row.get("condition") else ""
            notes.append(f"{key}: {val}{unit}{cond}".strip())

    prices = []
    primary_ref = source_refs[0]
    for raw_price in args.get("prices") or ():
        if not isinstance(raw_price, dict):
            _invalid("prices 元素须为对象。")
        price = dict(raw_price)
        price.setdefault("source_ref", primary_ref)
        prices.append(price)

    content: dict = {
        "brand": brand,
        "model": model,
        "metrics": metrics,
        "features": [],
        "prices": prices,
    }
    observation = args.get("observation")
    if isinstance(observation, str) and observation.strip():
        content["observation"] = observation.strip()
    elif notes:
        content["observation"] = "; ".join(notes)[:1000]
    if isinstance(args.get("comparison"), str) and args["comparison"].strip():
        content["comparison"] = args["comparison"].strip()

    return content, _dedupe_refs(source_refs)


def _project_voice(args: dict, rows: list[dict], snapshots: dict[str, PublicWebSnapshot]):
    label = (args.get("label") or "").strip() if isinstance(args.get("label"), str) else ""
    if not label:
        keys = [str(r.get("free_key") or "").strip() for r in rows if r.get("free_key")]
        label = keys[0] if keys else ""
    if not label:
        _invalid("kind=voice 须提供 label。")
    platform = (
        args.get("source_platform").strip()
        if isinstance(args.get("source_platform"), str) and args["source_platform"].strip()
        else snapshots[str(rows[0]["snapshot_id"])].provider
    )
    refs = _dedupe_refs([_snapshot_ref(row, snapshots) for row in rows])
    return {
        "label": label,
        "representative_refs": refs,
        "source_platform": platform,
    }, refs


def _project_regulation(args: dict, rows: list[dict], snapshots: dict[str, PublicWebSnapshot]):
    instrument = (
        args.get("instrument").strip()
        if isinstance(args.get("instrument"), str) and args["instrument"].strip()
        else ""
    )
    region = (
        args.get("region").strip()
        if isinstance(args.get("region"), str) and args["region"].strip()
        else ""
    )
    if not instrument or not region:
        _invalid("kind=regulation 须提供 instrument 和 region。")
    req_kind = args.get("requirement_kind") or "statutory"
    if req_kind not in _REQ_KINDS:
        _invalid("requirement_kind 无效。")
    refs = _dedupe_refs([_snapshot_ref(row, snapshots) for row in rows])
    content = {
        "instrument": instrument,
        "region": region,
        "applicability": args.get("applicability"),
        "source_state": "recorded",
        "applicability_state": "to_verify",
        "compliance_state": "unknown",
        "requirement_kind": req_kind,
        "classification_state": "ai_draft",
        "material": {
            "ledger_rows": [
                {
                    "row_id": str(row.get("row_id")),
                    "key": row.get("free_key") or str(row.get("parameter_id") or ""),
                    "value": row.get("value"),
                    "quote": str(row.get("quote") or "")[:300],
                }
                for row in rows
            ]
        },
    }
    return content, refs


def project_research_knowledge(
    session, run, arguments: dict, *, model_call_id: UUID | None = None
) -> dict:
    """Expand a ``research_ref`` short-form ``category.knowledge.add`` into a full payload."""
    if not isinstance(arguments, dict) or "research_ref" not in arguments:
        return arguments
    if run.category_id is None:
        _invalid("research_ref 沉淀品类知识须绑定当前品类。")
    if run.private_context:
        raise DomainError(
            "FORBIDDEN_SCOPE",
            "私有提案或含私有上下文的运行不能直接写品类知识。",
            403,
            detail={"reason_key": "private_context_category_write_forbidden"},
        )
    unknown_keys = set(arguments) - _SHORT_KEYS
    if unknown_keys:
        _invalid(
            "research_ref 短写法包含未登记字段。",
            unknown_fields=sorted(unknown_keys),
        )
    kind = arguments.get("kind")
    if kind not in SUPPORTED_KINDS:
        _invalid("research_ref 当前支持 kind 为 competitor、voice 或 regulation。")
    ref = tool_arguments(ResearchKnowledgeRef, arguments["research_ref"])
    _, fanout_result = _settled_fanout(session, run, ref.job_id, model_call_id)
    rows = _select_rows(fanout_result.get("ledger") or [], ref, arguments)
    snapshots = _registered_snapshots(session, run, rows)

    if kind == "competitor":
        content, source_refs = _project_competitor(arguments, rows, snapshots)
    elif kind == "voice":
        content, source_refs = _project_voice(arguments, rows, snapshots)
    else:
        content, source_refs = _project_regulation(arguments, rows, snapshots)

    regions = arguments.get("regions")
    if regions is None:
        regions = [arguments["region"]] if kind == "regulation" and arguments.get("region") else []
    elif not isinstance(regions, list) or any(not isinstance(item, str) for item in regions):
        _invalid("regions 须为字符串列表。")

    projected: dict = {
        "kind": kind,
        "content": content,
        "regions": regions,
        "source_refs": source_refs,
    }
    if arguments.get("supersedes") is not None:
        projected["supersedes"] = arguments["supersedes"]
    return projected


def _without_titles(value):
    if isinstance(value, list):
        return [_without_titles(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _without_titles(item)
            for key, item in value.items()
            if key != "title" or not isinstance(item, str)
        }
    return value


def tool_schema(operation: str, full: dict) -> dict:
    """Dual-shape schema for category.knowledge.add: full DTO or research_ref projection."""
    if operation != OPERATION:
        return full
    full = _without_titles(full)
    ref_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["job_id"],
        "properties": {
            "job_id": {"type": "string", "format": "uuid"},
            "row_ids": {
                "type": "array",
                "maxItems": 25,
                "items": {"type": "string", "format": "uuid"},
            },
        },
        "description": (
            "P217 服务器投影短写法：引用本 Run 已结算 research.fanout 的 job_id（及可选 row_ids），"
            "由服务器自动核对已登记快照、组装指标/引文并产出本人确认候选。"
        ),
    }
    short_props = {
        "research_ref": ref_schema,
        "kind": {"enum": list(SUPPORTED_KINDS)},
        "brand": {"type": "string"},
        "model": {"type": "string"},
        "nature": {"enum": list(_NATURES)},
        "regions": {"type": "array", "items": {"type": "string"}},
        "observation": {"type": "string"},
        "comparison": {"type": "string"},
        "prices": {
            "type": "array",
            "items": {"type": "object"},
            "description": "可选价格观察列表，省略 source_ref 时由服务器自动绑定已核快照。",
        },
        "label": {"type": "string"},
        "source_platform": {"type": "string"},
        "instrument": {"type": "string"},
        "region": {"type": "string"},
        "applicability": {"type": ["string", "null"]},
        "requirement_kind": {"enum": list(_REQ_KINDS)},
        "supersedes": full["properties"].get("supersedes", {"type": ["object", "null"]}),
    }
    return {
        **full,
        "properties": {**short_props, **full["properties"]},
        "required": [],
        "if": {"required": ["research_ref"]},
        "then": {
            "required": ["research_ref", "kind"],
            "propertyNames": {"enum": list(short_props)},
        },
        "else": {
            "required": full.get("required", []),
            "propertyNames": {"enum": list(full["properties"])},
        },
    }
